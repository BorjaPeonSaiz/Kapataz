"""``proponer_presupuesto`` en el bucle del agente, con ``FakeLlm`` (D5, S6-06, S6-15, ADR-019).

El modelo solo prepara: lo que queda es una ``PendingAction`` firmada, y al
modelo no le llega ni su identificador ni un dato sin seudonimizar.
"""

import asyncio
from datetime import timedelta
from uuid import UUID

import pytest

from kapataz.application.agent.events import AgentEvent, ProposalCreated, ToolStepDone
from kapataz.application.agent.figures import CLOSE, OPEN
from kapataz.application.agent.orchestrator import (
    FAILED,
    PROPOSAL_LIMIT,
    UNKNOWN_REFERENCE,
    WRITE_AFTER_SUSPICIOUS,
)
from kapataz.application.agent.proposal_texts import AMOUNT_IN_TEXT, UNRESOLVED_ALIAS
from kapataz.application.agent.proposals import ProposalDesk
from kapataz.application.agent.quote_drafter import (
    INVALID_QUOTE,
    NOT_A_QUOTE,
    SIMILAR_CUSTOMER,
    QuoteProposalDrafter,
)
from kapataz.application.agent.references import EntityInfo, EntityRef, RefKind
from kapataz.application.agent.results import ToolOutput, ToolValue, UntrustedText
from kapataz.application.agent.tool_specs import ProposeQuoteArgs, strict_input_schema
from kapataz.application.ports.billing_queries import BillingQueryTimeoutError
from kapataz.application.use_cases.quotes.quote_proposal import read_proposal
from kapataz.domain.assistant.pending_action import PENDING_ACTION_TTL, PendingActionStatus
from kapataz.domain.assistant.policy import (
    MAX_LIVE_PROPOSALS_PER_CONVERSATION,
    MAX_PROPOSALS_PER_TURN,
)
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.billing.money import Money
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_llm import FakeReply, FakeToolCall
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from kapataz.infrastructure.privacy.rules import Span
from tests.agent_support import NOW, TENANT, USER, ScriptedExecutor, agent, run_turn
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.fakes.recording import RecordingLlm
from tests.interpretation_support import CUSTOMER_NAME, CUSTOMER_NIF
from tests.pending_action_support import SIGNER
from tests.proposal_support import TWELVE_PRICES, with_price_history
from tests.quote_support import add_named_customer

pytestmark = [pytest.mark.req("RN-04"), pytest.mark.req("RF-PR-02")]


class ProseOnlyPseudonymizer(FakePseudonymizer):
    """Reconoce los nombres en el mensaje pero no dentro de un JSON, como spaCy (S7-01)."""

    def _extra_spans(self, text: str) -> list[Span]:
        return [] if "{" in text else super()._extra_spans(text)


LINES = [{"concepto": "Punto de luz", "cantidad": "3", "unidad": "ud"}]
DONE = FakeReply(text="Te dejo la propuesta para que la revises.")


def _call(name: str, **arguments: object) -> FakeReply:
    return FakeReply(text="", tool_calls=(FakeToolCall(name, arguments),))


def _propose(**changes: object) -> FakeReply:
    values = {"cliente_id": "c1", "lineas": LINES, **changes}
    arguments = {key: value for key, value in values.items() if value is not None}
    return _call("proponer_presupuesto", **arguments)


SEARCH = _call("buscar_clientes", texto="[CLIENTE_1]")


class Scene:
    """Una cuenta con un cliente y doce facturas con el punto de luz a 45,00 € de mediana."""

    def __init__(self, *script: FakeReply, suspicious: bool = False, **options) -> None:
        self.factory = with_price_history(
            MemoryUnitOfWorkFactory(), *TWELVE_PRICES, today=NOW.date()
        )
        self.customer_id = asyncio.run(add_named_customer(self.factory, TENANT, CUSTOMER_NAME))
        found: dict[str, ToolValue] = {
            "cliente": EntityRef(
                RefKind.CUSTOMER, self.customer_id, EntityInfo(customer_name=CUSTOMER_NAME)
            ),
            "nombre": UntrustedText(CUSTOMER_NAME),
        }
        self.llm = RecordingLlm(script=list(script))
        self.clock = FrozenClock(NOW)
        self.setup = agent(
            self.llm,
            executors={
                ToolName.SEARCH_CUSTOMERS: ScriptedExecutor(
                    ToolOutput({"clientes": [found]}, row_count=1, suspicious=suspicious)
                )
            },
            uow_factory=self.factory,
            clock=self.clock,
            **options,
        )

    def turn(self, message: str = f"presupuesto para {CUSTOMER_NAME}", conversation_id=None):
        return run_turn(self.setup.orchestrator, message, conversation_id)

    @property
    def actions(self):
        return list(self.factory.state.pending_actions.values())

    def last_result(self):
        return self.llm.received[-1].steps[-1].results[-1]


def _proposals(events: tuple[AgentEvent, ...]) -> list[ProposalCreated]:
    return [event for event in events if isinstance(event, ProposalCreated)]


@pytest.mark.req("RF-PR-03")
@pytest.mark.owasp("LLM06")
def test_la_herramienta_de_escritura_deja_una_propuesta_firmada_y_ningun_presupuesto():
    scene = Scene(SEARCH, _propose(asunto="Luz del salón"), DONE)

    turn = scene.turn()

    assert turn.error is None
    [event] = _proposals(turn.events)
    [action] = scene.actions
    assert event.action == action
    assert (action.status, action.tool) == (PendingActionStatus.PENDING, ToolName.PROPOSE_QUOTE)
    assert (action.user_id, action.conversation_id) == (USER.user_id, turn.conversation_id)
    assert action.agent_run_id == scene.setup.store.only_run().record.id
    proposal = read_proposal(action.arguments)
    assert proposal is not None
    assert proposal.customer_id == scene.customer_id
    assert proposal.lines[0].line.unit_price == Money.of("45.00")
    assert scene.factory.state.quotes == {}
    # La tarjeta sustituye al paso de consulta: no hay un «he consultado…» de la propuesta.
    steps = [e.tool for e in turn.events if isinstance(e, ToolStepDone)]
    assert steps == [ToolName.SEARCH_CUSTOMERS]
    assert turn.tools == [ToolName.SEARCH_CUSTOMERS, ToolName.PROPOSE_QUOTE]


@pytest.mark.req("RN-11")
@pytest.mark.req("RN-02")
@pytest.mark.owasp("LLM02")
def test_al_modelo_le_llega_lo_propuesto_seudonimizado_con_marcadores_y_sin_ids():
    scene = Scene(SEARCH, _propose(), DONE)

    scene.turn()

    result = scene.last_result()
    [action] = scene.actions
    text = result.content.text
    assert not result.is_error
    assert "sin guardar" in text
    assert "base_imponible⟧ (135,00 €)" in text
    assert "mediana_del_historico" in text
    assert CUSTOMER_NAME not in text
    for identifier in (action.id, scene.customer_id, action.signature):
        assert str(identifier) not in text


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM02")
def test_los_seudonimos_se_restituyen_segun_su_campo_en_lo_que_se_firma():
    scene = Scene(
        _propose(
            cliente_id=None,
            cliente_nuevo="[PERSONA_1]",
            asunto="Obra de [PERSONA_1]",
            lineas=[{"concepto": "Punto de luz para [PERSONA_1]", "cantidad": "2,5"}],
        ),
        DONE,
        pseudonymizer=ProseOnlyPseudonymizer(extra_names=("Bernardo Quintana",)),
    )

    turn = scene.turn("presupuesto para Bernardo Quintana")

    assert len(_proposals(turn.events)) == 1
    proposal = read_proposal(scene.actions[0].arguments)
    assert proposal is not None
    assert (proposal.customer_id, proposal.customer_name) == (None, "Bernardo Quintana")
    assert proposal.subject == "Obra de Bernardo Quintana"
    assert proposal.lines[0].line.description == "Punto de luz para Bernardo Quintana"
    assert str(proposal.lines[0].line.quantity) == "2.5"
    result = scene.last_result().content.text
    assert "Bernardo" not in result
    assert '"cliente":"[PERSONA_1]"' in result
    assert '"concepto":"Punto de luz para [PERSONA_1]"' in result


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize(
    "changes",
    [
        # Uno inventado y un NIF en el nombre: ninguno se restituye en ese campo.
        {"cliente_id": None, "cliente_nuevo": "[PERSONA_9]"},
        {"cliente_id": None, "cliente_nuevo": "[NIF_1]"},
        {"asunto": "Aviso al [TELEFONO_1]"},
        {"lineas": [{"concepto": "Punto de luz [CLIENTE_9]", "cantidad": "1"}]},
    ],
)
def test_un_seudonimo_sin_restituir_no_llega_a_una_propuesta(changes):
    scene = Scene(SEARCH, _propose(**changes), DONE)

    turn = scene.turn(f"presupuesto para {CUSTOMER_NAME}, NIF {CUSTOMER_NIF}")

    assert _proposals(turn.events) == []
    assert scene.actions == []
    assert scene.last_result().is_error
    assert UNRESOLVED_ALIAS in scene.last_result().content.text


def test_con_un_cliente_parecido_el_modelo_tiene_que_preguntar():
    scene = Scene(_propose(cliente_id=None, cliente_nuevo="[CLIENTE_1]"), DONE)

    turn = scene.turn()

    assert _proposals(turn.events) == []
    assert scene.actions == []
    assert SIMILAR_CUSTOMER in scene.last_result().content.text


@pytest.mark.req("RN-05")
@pytest.mark.owasp("LLM06")
def test_una_referencia_que_no_dio_ninguna_herramienta_no_vale():
    scene = Scene(_propose(), DONE)

    scene.turn()

    assert scene.actions == []
    assert UNKNOWN_REFERENCE.format(field="cliente_id") in scene.last_result().content.text


def test_un_documento_que_no_es_un_presupuesto_no_se_repite():
    scene = Scene(
        _call("listar_presupuestos"),
        SEARCH,
        _propose(presupuesto_parecido="d1"),
        DONE,
    )
    listing = ToolOutput({"presupuestos": [{"ref": EntityRef(RefKind.DOCUMENT, UUID(int=9))}]})
    scene.setup = agent(
        scene.llm,
        executors={
            ToolName.LIST_QUOTES: ScriptedExecutor(listing),
            ToolName.SEARCH_CUSTOMERS: ScriptedExecutor(
                ToolOutput({"cliente": EntityRef(RefKind.CUSTOMER, scene.customer_id)})
            ),
        },
        uow_factory=scene.factory,
    )

    scene.turn()

    assert scene.actions == []
    assert NOT_A_QUOTE in scene.last_result().content.text


@pytest.mark.parametrize("quantity", ["0", "0,000"])
def test_una_cantidad_que_el_dominio_no_admite_vuelve_al_modelo_sin_el_valor(quantity):
    scene = Scene(SEARCH, _propose(lineas=[{"concepto": "Enchufe", "cantidad": quantity}]), DONE)

    scene.turn()

    assert scene.actions == []
    assert INVALID_QUOTE in scene.last_result().content.text


# ------------------------------------------------- S9b-36: ningún importe en los textos

COST = _call("precio_de_coste", concepto="cable")
BOUGHT = ToolOutput({"precios": [{"precio_unitario_sin_iva": UnitPrice.of("0.1234")}]})


def _with_cost(proposal: FakeReply) -> Scene:
    """El turno ha dado antes un precio de coste de 0,1234 €."""
    scene = Scene(SEARCH, COST, proposal, DONE)
    scene.setup = agent(
        scene.llm,
        executors={
            ToolName.SEARCH_CUSTOMERS: ScriptedExecutor(
                ToolOutput({"cliente": EntityRef(RefKind.CUSTOMER, scene.customer_id)})
            ),
            ToolName.COST_PRICE: ScriptedExecutor(BOUGHT),
        },
        uow_factory=scene.factory,
    )
    return scene


@pytest.mark.req("RN-15")
@pytest.mark.owasp("LLM06")
@pytest.mark.parametrize(
    "changes",
    [
        {"asunto": "Instalación, con el cable a 0,1234 €/m"},
        {"asunto": "Cable a 0,1234"},
        {"lineas": [{"concepto": "Cable (coste 0,1234 €)", "cantidad": "3"}]},
        {"lineas": [{"concepto": "Cable a 12 euros", "cantidad": "3"}]},
        {"lineas": [{"concepto": "Cable", "cantidad": "3", "unidad": "m a 0,1234"}]},
        {
            "lineas": [
                {
                    "concepto": f"Cable {OPEN}r2.precios.1.precio_unitario_sin_iva{CLOSE}",
                    "cantidad": "3",
                }
            ]
        },
    ],
)
def test_un_precio_de_coste_no_entra_en_los_textos_de_un_presupuesto(changes):
    scene = _with_cost(_propose(**changes))

    scene.turn()

    assert scene.actions == []
    assert AMOUNT_IN_TEXT in scene.last_result().content.text


@pytest.mark.req("RN-15")
def test_una_medida_o_un_importe_que_dijo_el_autonomo_si_entran():
    lines = [{"concepto": "Cable de 2,5 mm, tramo de 0,60", "cantidad": "3"}]
    scene = _with_cost(_propose(asunto="Obra de 300 €", lineas=lines))

    scene.turn(f"presupuesto para {CUSTOMER_NAME}: obra de 300 €")

    assert len(scene.actions) == 1


# ------------------------------------------------------ S6-06: contenido sospechoso


@pytest.mark.req("RN-05")
@pytest.mark.owasp("LLM01")
def test_tras_un_resultado_sospechoso_no_se_propone_nada_y_queda_en_la_traza():
    scene = Scene(SEARCH, _propose(), DONE, suspicious=True)

    turn = scene.turn()

    assert _proposals(turn.events) == []
    assert scene.actions == []
    assert WRITE_AFTER_SUSPICIOUS in scene.last_result().content.text
    _, refused = scene.setup.store.steps
    assert (refused.tool, refused.allowed) == (ToolName.PROPOSE_QUOTE, False)


@pytest.mark.req("RN-05")
@pytest.mark.owasp("LLM01")
def test_el_turno_siguiente_de_la_conversacion_tampoco_propone():
    scene = Scene(SEARCH, DONE, SEARCH, _propose(), DONE, suspicious=True)
    first = scene.turn("¿quién es?")

    second = scene.turn("hazle un presupuesto", first.conversation_id)

    assert second.error is None
    assert scene.actions == []


# ------------------------------------------------------ P10: topes


@pytest.mark.owasp("LLM10")
def test_como_mucho_una_propuesta_por_turno():
    scene = Scene(SEARCH, _propose(), _propose(), DONE)

    turn = scene.turn()

    assert len(_proposals(turn.events)) == len(scene.actions) == 1
    limit = PROPOSAL_LIMIT.format(
        per_turn=MAX_PROPOSALS_PER_TURN, live=MAX_LIVE_PROPOSALS_PER_CONVERSATION
    )
    assert limit in scene.last_result().content.text


@pytest.mark.owasp("LLM10")
def test_como_mucho_tres_vivas_por_conversacion_y_una_caducada_deja_sitio():
    script = [reply for _ in range(5) for reply in (SEARCH, _propose(), DONE)]
    scene = Scene(*script)
    conversation_id = scene.turn().conversation_id
    for _ in range(3):
        scene.turn(conversation_id=conversation_id)
    assert len(scene.actions) == MAX_LIVE_PROPOSALS_PER_CONVERSATION

    scene.clock.advance(PENDING_ACTION_TTL + timedelta(seconds=1))
    scene.turn(conversation_id=conversation_id)

    assert len(scene.actions) == MAX_LIVE_PROPOSALS_PER_CONVERSATION + 1


# ------------------------------------------------------ fallos


class _BrokenDrafter:
    async def draft(self, uow, context, arguments):
        msg = f"fallo con {CUSTOMER_NIF}"
        raise RuntimeError(msg)


@pytest.mark.owasp("A10")
def test_si_la_preparacion_falla_no_queda_propuesta_ni_sale_el_detalle(caplog):
    scene = Scene(SEARCH, _propose(), DONE, drafters={ToolName.PROPOSE_QUOTE: _BrokenDrafter()})

    turn = scene.turn()

    assert turn.error is None
    assert scene.actions == []
    assert FAILED in scene.last_result().content.text
    assert CUSTOMER_NIF not in caplog.text


@pytest.mark.owasp("LLM06")
def test_solo_se_registran_preparadores_de_escrituras():
    with pytest.raises(ValueError, match="solo lee"):
        ProposalDesk(
            {ToolName.SEARCH_CUSTOMERS: QuoteProposalDrafter()},
            MemoryUnitOfWorkFactory(),
            SIGNER,
            FrozenClock(NOW),
        )


@pytest.mark.req("RN-02")
@pytest.mark.owasp("LLM06")
def test_el_esquema_que_ve_claude_no_admite_precios_y_va_cerrado_y_sin_referencias():
    schema = strict_input_schema(ProposeQuoteArgs)
    line = schema["properties"]["lineas"]["items"]

    assert set(line["properties"]) == {"concepto", "cantidad", "unidad"}
    assert schema["additionalProperties"] is line["additionalProperties"] is False
    assert "$ref" not in str(schema)
    assert "minItems" not in str(schema)


def test_si_la_consulta_de_precios_no_termina_no_se_le_pide_corregir_las_lineas(monkeypatch):
    scene = Scene(SEARCH, _propose(), DONE)

    async def too_slow(*_args: object, **_kwargs: object) -> None:
        raise BillingQueryTimeoutError("La consulta no ha terminado a tiempo.")

    monkeypatch.setattr(type(scene.factory.billing_queries), "price_samples", too_slow)
    scene.turn()

    assert scene.actions == []
    assert FAILED in scene.last_result().content.text
