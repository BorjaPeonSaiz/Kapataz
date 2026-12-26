"""Las tres consultas de compras del agente, de la herramienta al resultado (ADR-036).

Con los casos de uso de verdad y la unidad de trabajo en memoria; el SQL se
prueba en ``tests/integration/documents/test_consultas_de_compras_sql.py``.
"""

import asyncio
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from kapataz.application.agent.events import ToolStepDone
from kapataz.application.agent.executors import ToolContext
from kapataz.application.agent.figures import CLOSE, OPEN, FigureBook, FigureGuard
from kapataz.application.agent.purchase_tools import (
    HIDDEN_CONCEPT,
    MAX_SHOWN_TEXT,
    NO_COST_PRICE,
    NO_SUPPLIERS,
    purchase_executors,
)
from kapataz.application.agent.query_tools import QUERY_TIMEOUT, TOO_MANY_DOCUMENTS
from kapataz.application.agent.references import DocumentType, EntityRef, RefKind, RefTable
from kapataz.application.agent.results import (
    ToolExecutionError,
    ToolOutput,
    UntrustedText,
    render_result,
)
from kapataz.application.agent.tool_messages import SUPPLIER_NOT_FOUND
from kapataz.application.agent.tool_specs import (
    CostPriceArgs,
    SearchSuppliersArgs,
    TotalPurchasedArgs,
)
from kapataz.application.ports.billing_queries import BillingQueryTimeoutError
from kapataz.application.use_cases.purchases import get_cost_price, total_purchased
from kapataz.domain.accounts.model import UserId
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.billing.money import Money
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.infrastructure.llm.fake_llm import FakeReply, FakeToolCall
from tests.agent_support import TENANT, ScriptedExecutor, agent, run_turn
from tests.billing_support import create_account
from tests.fakes.memory_uow import MemoryPurchaseQueries, MemoryUnitOfWorkFactory
from tests.fakes.recording import RecordingLlm
from tests.fakes.suspicious_sources import InMemorySuspiciousSources
from tests.purchases_support import CREDIT_NOTE, add_supplier, buy, priced_line
from tests.unit.domain.document_factories import ext_line

YEAR: dict[str, Any] = {"desde": date(2026, 1, 1), "hasta": date(2026, 12, 31)}
CABLE = "Cable H07V-K 2,5 mm"


class Account:
    """Una cuenta con dos proveedores y sus compras, y los ejecutores de sus consultas."""

    def __init__(self) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.tenant_id = asyncio.run(create_account(self.factory))
        self.perez, self.lopez = (
            add_supplier(self.factory, self.tenant_id, name)
            for name in ("Suministros Pérez", "Almacenes López")
        )
        self.suspicious = InMemorySuspiciousSources()
        self.executors = purchase_executors(self.factory, self.suspicious)

    def run(self, tool: ToolName, arguments, **resolved: UUID) -> ToolOutput:
        context = ToolContext(
            tenant_id=self.tenant_id,
            user_id=UserId(UUID(int=2)),
            conversation_id=ConversationId(UUID(int=4)),
            agent_run_id=AgentRunId(UUID(int=3)),
            now=datetime(2026, 12, 3, 9, 0, tzinfo=UTC),
            today=date(2026, 12, 3),
            resolved=resolved,
        )
        return asyncio.run(self.executors[tool].execute(context, arguments))

    def buy_cable(
        self, supplier, day, price, *, kind=DocumentKind.SUPPLIER_INVOICE, concept=CABLE, **line
    ):
        """Una compra con diez metros de cable a ese precio."""
        lines = priced_line(concept, price, **line)
        return buy(self.factory, supplier, f"N-{day.isoformat()}", day, kind=kind, lines=lines)


@pytest.fixture
def account() -> Account:
    return Account()


# --------------------------------------------------------------- buscar_proveedores


@pytest.mark.req("RF-CM-03")
@pytest.mark.req("RF-CO-05")
def test_buscar_proveedores_da_su_referencia_y_su_nombre_marcado_como_dato(account):
    output = account.run(ToolName.SEARCH_SUPPLIERS, SearchSuppliersArgs(texto="pérez"))

    assert output.data == {
        "proveedores": [
            {
                "proveedor": EntityRef(RefKind.SUPPLIER, account.perez.id),
                "nombre": UntrustedText("Suministros Pérez"),
            }
        ]
    }
    assert output.row_count == 1


@pytest.mark.req("RF-CO-06")
def test_sin_proveedores_ni_compras_lo_dice(account):
    nobody = account.run(ToolName.SEARCH_SUPPLIERS, SearchSuppliersArgs(texto="Zoe"))
    nothing = account.run(ToolName.COST_PRICE, CostPriceArgs(concepto="cable"))
    total = account.run(ToolName.TOTAL_PURCHASED, TotalPurchasedArgs(**YEAR))

    assert nobody.data == {"resultado": NO_SUPPLIERS, "proveedores": []}
    assert nothing.data == {"resultado": NO_COST_PRICE, "precios": [], "hay_mas": False}
    assert total.data["comprado"]["documentos"] == 0
    assert [output.row_count for output in (nobody, nothing, total)] == [0, 0, 0]


# ------------------------------------------------------------------- total_comprado


@pytest.mark.req("RF-CM-03")
@pytest.mark.req("RN-16")
@pytest.mark.req("RN-02")
def test_total_comprado_solo_suma_facturas_con_los_abonos_restando(account):
    invoice = buy(account.factory, account.perez, "F-1", date(2026, 3, 1))
    credit = buy(account.factory, account.perez, "AB-1", date(2026, 3, 9), **CREDIT_NOTE)
    for kind in (DocumentKind.SUPPLIER_DELIVERY_NOTE, DocumentKind.SUPPLIER_OFFER):
        buy(account.factory, account.perez, "X", date(2026, 3, 2), kind=kind)
    buy(account.factory, account.lopez, "L-1", date(2026, 3, 1))
    buy(account.factory, account.perez, "F-0", date(2025, 12, 31))

    output = account.run(
        ToolName.TOTAL_PURCHASED,
        TotalPurchasedArgs(proveedor_id="v1", **YEAR),
        proveedor_id=account.perez.id,
    )

    assert output.data["comprado"] == {
        "base_imponible": Money.of("900.00"),
        "iva": Money.of("194.50"),
        "total": Money.of("1094.50"),
        "documentos": 2,
    }
    assert output.data["proveedor"] == EntityRef(RefKind.SUPPLIER, account.perez.id)
    cited = output.data["documentos"]
    assert [(d["ref"].id, d["clase"], d["abono"]) for d in cited] == [
        (credit.source_document_id, "factura_de_compra", True),
        (invoice.source_document_id, "factura_de_compra", False),
    ]
    assert {d["ref"].kind for d in cited} == {RefKind.PURCHASE}
    assert cited[1]["numero"] == UntrustedText("F-1")
    assert "desglose" not in output.data


@pytest.mark.req("RF-CM-03")
def test_total_comprado_se_desglosa_por_proveedor_y_por_periodo(account):
    buy(account.factory, account.lopez, "L-1", date(2026, 5, 1))
    buy(account.factory, account.perez, "F-1", date(2026, 2, 1))
    buy(account.factory, account.perez, "F-2", date(2026, 3, 1))

    def groups(by):
        output = account.run(ToolName.TOTAL_PURCHASED, TotalPurchasedArgs(agrupar_por=by, **YEAR))
        return output.data["desglose"]

    by_supplier = groups("proveedor")
    assert [(g["nombre"].text, g["comprado"]["base_imponible"]) for g in by_supplier] == [
        ("Suministros Pérez", Money.of("2000.00")),
        ("Almacenes López", Money.of("1000.00")),
    ]
    assert [g["periodo"]["desde"] for g in groups("mes")] == [
        date(2026, 2, 1),
        date(2026, 3, 1),
        date(2026, 5, 1),
    ]
    assert [g["comprado"]["documentos"] for g in groups("trimestre")] == [2, 1]
    [year] = groups("anio")
    assert year["periodo"] == YEAR


@pytest.mark.req("RN-02")
@pytest.mark.owasp("LLM10")
def test_con_demasiadas_compras_pide_acotar_y_cita_como_mucho_el_tope(account, monkeypatch):
    for day in (1, 2, 3):
        buy(account.factory, account.perez, f"F-{day}", date(2026, 3, day))
    monkeypatch.setattr(total_purchased, "MAX_CITED_PURCHASES", 2)

    output = account.run(ToolName.TOTAL_PURCHASED, TotalPurchasedArgs(**YEAR))
    assert output.data["comprado"]["documentos"] == 3
    assert (len(output.data["documentos"]), output.sources_truncated) == (2, True)

    monkeypatch.setattr(total_purchased, "MAX_SUMMED_DOCUMENTS", 2)
    with pytest.raises(ToolExecutionError, match="demasiados documentos") as raised:
        account.run(ToolName.TOTAL_PURCHASED, TotalPurchasedArgs(**YEAR))
    assert raised.value.public_message == TOO_MANY_DOCUMENTS


# ------------------------------------------------------------------ precio_de_coste


@pytest.mark.req("RF-CM-04")
def test_el_precio_de_coste_es_el_ultimo_de_cada_proveedor_con_su_fecha_y_su_clase(account):
    account.buy_cable(account.perez, date(2026, 1, 10), "0.5000")
    latest = account.buy_cable(account.perez, date(2026, 6, 1), "0.1235", discount="50")
    offer = account.buy_cable(
        account.lopez, date(2026, 7, 1), "0.4000", kind=DocumentKind.SUPPLIER_OFFER
    )

    output = account.run(ToolName.COST_PRICE, CostPriceArgs(concepto="cable 2,5"))

    assert [
        (p["ref"].id, p["precio_unitario_sin_iva"], p["tipo"], p["clase"], p["fecha"])
        for p in output.data["precios"]
    ] == [
        (
            offer.source_document_id,
            UnitPrice.of("0.4000"),
            "oferta",
            "presupuesto_o_tarifa",
            date(2026, 7, 1),
        ),
        # Con el descuento de la línea: 0,06175, y la mitad hacia fuera del cero.
        (
            latest.source_document_id,
            UnitPrice.of("0.0618"),
            "pagado",
            "factura_de_compra",
            date(2026, 6, 1),
        ),
    ]
    first = output.data["precios"][0]
    assert (first["unidad"], first["concepto"]) == (UntrustedText("m"), UntrustedText(CABLE))
    assert first["ref"].info.document_type is DocumentType.OFFER
    assert output.data["hay_mas"] is False


@pytest.mark.req("RF-CM-04")
def test_la_referencia_del_articulo_manda_sobre_las_palabras(account):
    by_reference = account.buy_cable(account.perez, date(2026, 1, 10), "0.5000", reference="CAB25")
    account.buy_cable(
        account.lopez,
        date(2026, 6, 1),
        "0.9000",
        kind=DocumentKind.SUPPLIER_OFFER,
        concept="Repuesto de CAB25",
    )

    output = account.run(ToolName.COST_PRICE, CostPriceArgs(concepto="cab25"))

    [price] = output.data["precios"]
    assert price["ref"].id == by_reference.source_document_id
    assert price["referencia_articulo"] == UntrustedText("CAB25")


@pytest.mark.req("RF-CM-04")
@pytest.mark.owasp("LLM10")
def test_el_precio_de_coste_de_un_proveedor_y_el_aviso_de_que_hay_mas(account, monkeypatch):
    mine = account.buy_cable(account.perez, date(2026, 1, 10), "0.5000")
    account.buy_cable(account.lopez, date(2026, 6, 1), "0.9000")
    args = CostPriceArgs(concepto="cable", proveedor_id="v1")

    output = account.run(ToolName.COST_PRICE, args, proveedor_id=account.perez.id)
    assert [p["ref"].id for p in output.data["precios"]] == [mine.source_document_id]

    # Con más líneas de las que se miran, o más precios de los que se enseñan, lo avisa.
    for limit in ("MAX_COST_LINES", "MAX_COST_PRICES"):
        with monkeypatch.context() as patch:
            patch.setattr(get_cost_price, limit, 1)
            output = account.run(ToolName.COST_PRICE, CostPriceArgs(concepto="cable"))
        assert len(output.data["precios"]) == 1
        assert (output.data["hay_mas"], output.sources_truncated) == (True, True)


@pytest.mark.req("RF-CM-04")
def test_avisa_si_ese_proveedor_tiene_otro_articulo_con_esas_palabras(account):
    account.buy_cable(account.perez, date(2026, 1, 10), "0.3000", concept="Cable H07V-K 1,5 mm")
    account.buy_cable(account.perez, date(2026, 6, 1), "0.5000")
    account.buy_cable(account.lopez, date(2026, 5, 1), "0.6000", concept="CABLE  coaxial")
    account.buy_cable(account.lopez, date(2026, 4, 1), "0.7000", concept="Cable coaxial")

    output = account.run(ToolName.COST_PRICE, CostPriceArgs(concepto="cable"))

    assert [(p["concepto"].text, p["hay_otros_articulos"]) for p in output.data["precios"]] == [
        (CABLE, True),
        # El mismo artículo, escrito de otra forma.
        ("CABLE  coaxial", False),
    ]


@pytest.mark.req("RF-CM-04")
def test_los_albaranes_sin_valorar_no_tapan_el_ultimo_precio(account, monkeypatch):
    paid = account.buy_cable(account.perez, date(2026, 1, 10), "0.5000")
    for day in (1, 2, 3):
        lines = (ext_line(CABLE, "10", None, None, unit="m"),)
        buy(
            account.factory,
            account.perez,
            f"A-{day}",
            date(2026, 6, day),
            kind=DocumentKind.SUPPLIER_DELIVERY_NOTE,
            lines=lines,
        )
    monkeypatch.setattr(get_cost_price, "MAX_COST_LINES", 2)

    output = account.run(ToolName.COST_PRICE, CostPriceArgs(concepto="cable"))

    assert [p["ref"].id for p in output.data["precios"]] == [paid.source_document_id]
    assert output.data["hay_mas"] is False


@pytest.mark.req("RF-CO-06")
@pytest.mark.parametrize("concept", ["[TELEFONO_1]", "referencia [NIF_2]"])
def test_un_concepto_con_un_dato_oculto_no_da_un_no_hay_falso(account, concept):
    with pytest.raises(ToolExecutionError) as raised:
        account.run(ToolName.COST_PRICE, CostPriceArgs(concepto=concept))

    assert raised.value.public_message == HIDDEN_CONCEPT


@pytest.mark.owasp("LLM10")
@pytest.mark.req("RF-CM-03")
def test_el_desglose_por_proveedor_y_los_textos_del_proveedor_van_acotados(account, monkeypatch):
    account.buy_cable(account.lopez, date(2026, 5, 1), "0.5000", concept="Cable " + "x" * 400)
    buy(account.factory, account.perez, "F-1", date(2026, 5, 1))
    by_supplier = TotalPurchasedArgs(agrupar_por="proveedor", **YEAR)
    whole = account.run(ToolName.TOTAL_PURCHASED, by_supplier).data
    monkeypatch.setattr(total_purchased, "MAX_SUPPLIER_GROUPS", 1)

    data = account.run(ToolName.TOTAL_PURCHASED, by_supplier).data
    [price] = account.run(ToolName.COST_PRICE, CostPriceArgs(concepto="cable")).data["precios"]

    assert (len(whole["desglose"]), whole["hay_mas_grupos"]) == (2, False)
    assert (len(data["desglose"]), data["hay_mas_grupos"]) == (1, True)
    assert data["comprado"] == whole["comprado"]
    assert len(price["concepto"].text) == MAX_SHOWN_TEXT


# ------------------------------------------------------------- lo que ve el modelo


@pytest.mark.req("RN-02")
@pytest.mark.req("RF-CO-03")
def test_el_precio_de_cuatro_decimales_va_con_su_marcador_y_el_servidor_lo_escribe(account):
    account.buy_cable(account.perez, date(2026, 6, 1), "0.1234")
    output = account.run(ToolName.COST_PRICE, CostPriceArgs(concepto="cable"))
    refs, figures = RefTable(), FigureBook()

    text = render_result("precio_de_coste", "r1", output, refs=refs, figures=figures)

    marker = f"{OPEN}r1.precios.1.precio_unitario_sin_iva{CLOSE}"
    assert f"{marker} (0,1234 €)" in text
    assert '"ref":"m1"' in text
    assert '"proveedor":"v1"' in text
    assert str(account.perez.id) not in text
    guard = FigureGuard(figures)
    shown = guard.feed(f"Lo pagas a {marker} el metro, no a 0,1235 €.") + guard.flush()
    assert shown == "Lo pagas a 0,1234 € el metro, no a (cifra no verificada)."
    # Las fuentes llevan el número, la fecha y el proveedor, sin otra consulta.
    purchase = next(e for e in refs.entities() if e.kind is RefKind.PURCHASE)
    assert purchase.info is not None
    assert (purchase.info.number, purchase.info.supplier_name) == (
        "N-2026-06-01",
        "Suministros Pérez",
    )


@pytest.mark.req("RN-14")
@pytest.mark.req("RN-15")
@pytest.mark.owasp("LLM06")
def test_una_compra_no_puede_ser_el_origen_de_los_precios_de_un_presupuesto():
    bought = ToolOutput({"documentos": [{"ref": EntityRef(RefKind.PURCHASE, uuid4())}]})
    lines = [{"concepto": "Cable", "cantidad": "3"}]

    def propose(reference):
        arguments = {
            "cliente_nuevo": "Ana",
            "lineas": lines,
            "presupuesto_parecido": reference,
        }
        return FakeReply(text="", tool_calls=(FakeToolCall("proponer_presupuesto", arguments),))

    search = FakeToolCall("total_comprado", {"desde": "2026-01-01", "hasta": "2026-12-31"})
    # Con su referencia no pasa el esquema; con la de un documento, no es del turno.
    llm = RecordingLlm(
        script=[
            FakeReply(text="", tool_calls=(search,)),
            propose("m1"),
            propose("d1"),
            FakeReply(text="No puedo."),
        ]
    )
    factory = MemoryUnitOfWorkFactory()
    setup = agent(
        llm, executors={ToolName.TOTAL_PURCHASED: ScriptedExecutor(bought)}, uow_factory=factory
    )

    turn = run_turn(setup.orchestrator, "hazle un presupuesto a Ana con lo que pagué")

    assert turn.error is None
    assert not factory.state.pending_actions
    assert [(s.tool, s.valid) for s in setup.store.steps] == [
        (ToolName.TOTAL_PURCHASED, True),
        (ToolName.PROPOSE_QUOTE, False),
        (ToolName.PROPOSE_QUOTE, False),
    ]


@pytest.mark.req("RN-14")
def test_una_referencia_de_cliente_no_vale_como_proveedor():
    TotalPurchasedArgs(proveedor_id="v1", **YEAR)
    for reference in ("c1", "m1", "V1", str(uuid4())):
        with pytest.raises(ValidationError):
            TotalPurchasedArgs(proveedor_id=reference, **YEAR)


# ------------------------------------------------------------ errores y sospechosos


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        (ToolName.TOTAL_PURCHASED, TotalPurchasedArgs(proveedor_id="v1", **YEAR)),
        (ToolName.COST_PRICE, CostPriceArgs(concepto="cable", proveedor_id="v1")),
    ],
)
def test_un_proveedor_de_otra_cuenta_no_existe(account, tool, arguments):
    other = asyncio.run(create_account(account.factory))
    foreign = add_supplier(account.factory, other, "Suministros Pérez")

    with pytest.raises(ToolExecutionError) as raised:
        account.run(tool, arguments, proveedor_id=foreign.id)

    assert raised.value.public_message == SUPPLIER_NOT_FOUND


@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("LLM10")
def test_una_consulta_sin_tiempo_vuelve_al_modelo_con_lo_que_puede_hacer(account, monkeypatch):
    async def slow(self, *args, **kwargs):
        raise BillingQueryTimeoutError("La consulta no ha terminado a tiempo.")

    monkeypatch.setattr(MemoryPurchaseQueries, "counted_purchases", slow)

    with pytest.raises(ToolExecutionError) as raised:
        account.run(ToolName.TOTAL_PURCHASED, TotalPurchasedArgs(**YEAR))

    assert raised.value.public_message == QUERY_TIMEOUT


@pytest.mark.req("RN-05")
@pytest.mark.owasp("LLM01")
def test_un_resultado_que_cita_una_compra_o_un_proveedor_sospechoso_se_marca(account):
    purchase = account.buy_cable(account.perez, date(2026, 6, 1), "0.1234")

    def flags():
        return [
            account.run(tool, arguments).suspicious
            for tool, arguments in (
                (ToolName.SEARCH_SUPPLIERS, SearchSuppliersArgs(texto="Pérez")),
                (ToolName.TOTAL_PURCHASED, TotalPurchasedArgs(**YEAR)),
                (ToolName.COST_PRICE, CostPriceArgs(concepto="cable")),
            )
        ]

    assert flags() == [False, False, False]
    account.suspicious.mark_document(account.tenant_id, purchase.source_document_id)
    assert flags() == [False, True, True]
    account.suspicious.documents.clear()
    account.suspicious.mark_supplier(account.tenant_id, account.perez.id)
    assert flags() == [True, True, True]
    _, documents, customers, suppliers = account.suspicious.queries[-1]
    assert (documents, customers, suppliers) == (
        {purchase.source_document_id},
        frozenset(),
        {account.perez.id},
    )


@pytest.mark.req("RF-CO-07")
@pytest.mark.req("RF-CM-03")
def test_el_paso_lleva_el_proveedor_por_su_nombre_y_la_traza_solo_su_id(account):
    llm = RecordingLlm(
        script=[
            FakeReply(
                text="", tool_calls=(FakeToolCall("buscar_proveedores", {"texto": "Pérez"}),)
            ),
            FakeReply(
                text="",
                tool_calls=(
                    FakeToolCall("precio_de_coste", {"concepto": "cable", "proveedor_id": "v1"}),
                ),
            ),
            FakeReply(text="Aún no se lo has comprado."),
        ]
    )
    supplier = add_supplier(account.factory, TENANT, "Suministros Pérez")
    setup = agent(
        llm,
        executors=purchase_executors(account.factory, account.suspicious),
        uow_factory=account.factory,
    )

    turn = run_turn(setup.orchestrator, "¿A cuánto me deja Pérez el cable?")

    assert turn.error is None
    step = [event for event in turn.events if isinstance(event, ToolStepDone)][-1]
    entity = step.arguments["proveedor_id"]
    assert isinstance(entity, EntityRef)
    assert entity.info is not None
    assert (entity.kind, entity.info.supplier_name) == (RefKind.SUPPLIER, "Suministros Pérez")
    traced = setup.store.steps[-1]
    assert traced.parameters == {"proveedor_id": str(supplier.id)}
