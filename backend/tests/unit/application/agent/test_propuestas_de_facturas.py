"""Facturas, rectificativas y cobros propuestos por el agente (ADR-018, D5, ``docs/08`` §12.1).

Del preparador (lo que firma la tarjeta) al ejecutor (lo que hace Confirmar),
con la unidad de trabajo en memoria:

- confirmar una factura o una rectificativa crea solo el borrador; nada emite
  (CA-FA-51);
- un anticipo, un cobro o un precio corregido solo valen si el usuario ha
  escrito la cifra (CA-FA-52);
- si el borrador creado se borra después, la propuesta lo sabe (CA-FA-53);
- si algo ha cambiado desde que se preparó, no queda nada hecho (S6-15);
- todo lo firmado que acaba en el borrador sale en la tarjeta (S7-02, S8-01).
"""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest

from kapataz.api.schemas.pending_action_mapping import pending_action_out
from kapataz.api.schemas.pending_actions import ProposedInvoiceDraftOut
from kapataz.application.agent.executors import ToolContext
from kapataz.application.agent.figures import CLOSE, OPEN
from kapataz.application.agent.invoice_drafters import (
    AMOUNT_NOT_SAID,
    CORRECTION_DATA,
    INVOICE_NOT_ISSUED,
    LINE_NOT_MATCHED,
    PAYMENT_EXCEEDS,
    PENDING_DRAFT,
    UNPRICED_LINE,
    CorrectionProposalDrafter,
    InvoiceProposalDrafter,
    PaymentProposalDrafter,
)
from kapataz.application.agent.proposal_texts import AMOUNT_IN_TEXT
from kapataz.application.agent.proposals import ProposalDraft
from kapataz.application.agent.results import ToolExecutionError
from kapataz.application.agent.tool_specs import (
    ProposeCorrectionArgs,
    ProposeInvoiceArgs,
    ProposePaymentArgs,
    ToolArguments,
)
from kapataz.application.use_cases.invoices.create_invoice_drafts import (
    InvoiceQuote,
    PhaseRequest,
)
from kapataz.application.use_cases.invoices.delete_invoice_draft import DeleteInvoiceDraft
from kapataz.application.use_cases.invoices.movements import MovementInput, RegisterMovement
from kapataz.application.use_cases.pending_actions.common import StaleProposalError
from kapataz.application.use_cases.pending_actions.confirm_pending_action import (
    ConfirmPendingAction,
)
from kapataz.application.use_cases.pending_actions.get_pending_action import (
    GetPendingAction,
    PendingActionView,
)
from kapataz.bootstrap import build_action_executors
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId
from kapataz.domain.assistant.ids import AgentRunId, ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import (
    ExecutionResultKind,
    PendingAction,
    PendingActionStatus,
)
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.audit.model import AuditActor, AuditEventType
from kapataz.domain.billing.codes import BillingPhase
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.payment import PaymentKind, PaymentMethod
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import Quote
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import DirectIssue, account_user, add_customer, create_account
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.pending_action_support import SIGNER, store, stored
from tests.proposal_support import LIGHT_POINT, TWELVE_PRICES, with_price_history
from tests.quote_support import add_quote, draft_version, quote_line

pytestmark = [pytest.mark.req("RN-04"), pytest.mark.req("RF-FA-01")]

NOW = datetime(2026, 12, 16, 10, tzinfo=UTC)
SENT = datetime(2026, 12, 1, 10, tzinfo=UTC)
CUSTOMER = "Cliente Ejemplo"


def _json(payload: Any) -> Any:
    """La carga firmada, para leerla en las comprobaciones sin estrechar cada valor JSON."""
    return payload


class Scene:
    """Una cuenta con un cliente y un presupuesto aceptado: alicatado y tres puntos de luz."""

    def __init__(self, *, history: bool = False) -> None:
        factory = MemoryUnitOfWorkFactory()
        if history:
            factory = with_price_history(factory, *TWELVE_PRICES, today=NOW.date())
        self.factory = factory
        self.clock = FrozenClock(NOW)
        self.tenant = asyncio.run(create_account(self.factory))
        user_id = asyncio.run(account_user(self.factory, self.tenant))
        self.user = AuthenticatedUser(
            user_id=user_id,
            tenant_id=self.tenant,
            email="ana@example.com",
            session_id=SessionId(uuid4()),
        )
        self.customer = asyncio.run(add_customer(self.factory, self.tenant))
        self.quote = self._accepted_quote()

    def _accepted_quote(self) -> Quote:
        version = draft_version(
            1,
            quote_line(),
            quote_line("45.00", description=LIGHT_POINT, quantity=Quantity(Decimal(3)), unit="ud"),
            subject="Reforma de baño",
        )
        quote = asyncio.run(
            add_quote(self.factory, self.tenant, self.customer, sent_at=SENT, version=version)
        )
        accepted = quote.accept()
        self.factory.state.quotes[quote.id] = accepted
        return accepted

    # ------------------------------------------------------------ preparar

    cost_prices: frozenset[Decimal] = frozenset()
    """Los precios de coste que han salido en el turno."""

    def context(self, *amounts: str, **resolved: UUID) -> ToolContext:
        return ToolContext(
            tenant_id=self.tenant,
            user_id=self.user.user_id,
            conversation_id=ConversationId(uuid4()),
            agent_run_id=AgentRunId(uuid4()),
            now=NOW,
            today=NOW.date(),
            resolved=resolved,
            user_amounts=frozenset(Decimal(amount) for amount in amounts),
            cost_prices=self.cost_prices,
        )

    def draft(self, drafter: Any, arguments: ToolArguments, context: ToolContext) -> ProposalDraft:
        async def run() -> ProposalDraft:
            async with self.factory() as uow:
                await uow.set_tenant(self.tenant)
                draft: ProposalDraft = await drafter.draft(uow, context, arguments)
                return draft

        return asyncio.run(run())

    def invoice_proposal(self, *amounts: str, **arguments: Any) -> ProposalDraft:
        args = ProposeInvoiceArgs.model_validate(arguments)
        resolved: dict[str, UUID] = {}
        if args.presupuesto_id is not None:
            resolved["presupuesto_id"] = self.quote.id
        if args.cliente_id is not None:
            resolved["cliente_id"] = self.customer
        return self.draft(InvoiceProposalDrafter(), args, self.context(*amounts, **resolved))

    def correction_proposal(
        self, invoice_id: InvoiceId, *amounts: str, **arguments: Any
    ) -> ProposalDraft:
        args = ProposeCorrectionArgs.model_validate({"factura_id": "f1", **arguments})
        context = self.context(*amounts, factura_id=invoice_id)
        return self.draft(CorrectionProposalDrafter(), args, context)

    def payment_proposal(
        self, invoice_id: InvoiceId, *amounts: str, **arguments: Any
    ) -> ProposalDraft:
        args = ProposePaymentArgs.model_validate({"factura_id": "f1", **arguments})
        context = self.context(*amounts, factura_id=invoice_id)
        return self.draft(PaymentProposalDrafter(), args, context)

    # ------------------------------------------------------------ confirmar

    def pending(self, tool: ToolName, draft: ProposalDraft) -> PendingAction:
        action = PendingAction.propose(
            id=PendingActionId(uuid4()),
            tenant_id=self.tenant,
            user_id=self.user.user_id,
            conversation_id=ConversationId(uuid4()),
            agent_run_id=None,
            tool=tool,
            arguments=draft.payload,
            clock=self.clock,
            signer=SIGNER,
        )
        return asyncio.run(store(self.factory, action))

    def confirm(self, action: PendingAction) -> PendingAction:
        use_case = ConfirmPendingAction(
            self.factory,
            self.clock,
            SIGNER,
            build_action_executors(self.clock),
            FakeSubscriptions(),
        )
        return asyncio.run(use_case.execute(self.user, action.id))

    def view(self, action: PendingAction) -> PendingActionView:
        return asyncio.run(GetPendingAction(self.factory).execute(self.user, action.id))

    # ------------------------------------------------------------ la cuenta

    def invoices(self) -> list[Invoice]:
        return list(self.factory.state.invoices.values())

    def issued_full_invoice(self) -> Invoice:
        """La factura completa del presupuesto, ya emitida."""
        return self.issued(PhaseRequest(phase=BillingPhase.FULL))

    def issued(self, request: PhaseRequest) -> Invoice:
        """La factura de esa fase del presupuesto, ya emitida."""
        use_case = InvoiceQuote(self.factory, self.clock, FakeSubscriptions())
        [view] = asyncio.run(
            use_case.execute(self.tenant, self.user.user_id, self.quote.id, request)
        )
        asyncio.run(DirectIssue(self.factory, self.clock).execute(self.tenant, view.invoice.id))
        return self.factory.state.invoices[view.invoice.id]

    def agent_events(self) -> list[tuple[AuditEventType, dict[str, Any]]]:
        return [
            (event.event_type, dict(event.details))
            for event in self.factory.state.audit_events.values()
            if event.actor is AuditActor.AGENT_CONFIRMED
        ]


def _shown(draft: ProposedInvoiceDraftOut) -> dict[str, Any]:
    """Lo que enseña la tarjeta de un borrador."""
    return {
        "phase": draft.phase,
        "description": draft.description,
        "lines": [
            (line.description, line.quantity, line.unit, line.unit_price, line.discount)
            for line in draft.lines
        ],
        "totals": (draft.base, draft.tax, draft.total),
    }


def _created(invoice: Invoice) -> dict[str, Any]:
    """Lo mismo, leído del borrador que creó Confirmar."""
    totals = invoice.totals
    return {
        "phase": None if invoice.phase_type is None else invoice.phase_type.value,
        "description": invoice.description,
        "lines": [
            (
                line.description,
                str(line.quantity),
                line.unit,
                str(line.unit_price.amount),
                None if line.discount is None else str(line.discount.value),
            )
            for line in invoice.lines
        ],
        "totals": (
            str(totals.base.amount),
            str(totals.tax.amount),
            str(totals.total_amount.amount),
        ),
    }


def _rejected(call: Any) -> str:
    with pytest.raises(ToolExecutionError) as error:
        call()
    return error.value.public_message


# ------------------------------------------------------------------ facturas


@pytest.mark.req("RF-FA-10")
def test_confirmar_la_factura_de_un_presupuesto_crea_solo_el_borrador():
    scene = Scene()
    draft = scene.invoice_proposal(presupuesto_id="p1", fase="completa")
    payload = _json(draft.payload)
    assert payload["title"] == f"Preparar la factura para {CUSTOMER}"
    assert draft.output.data["resultado"] == PENDING_DRAFT
    # Preparar no escribe nada.
    assert scene.invoices() == []

    executed = scene.confirm(scene.pending(ToolName.PROPOSE_INVOICE, draft))

    assert executed.status is PendingActionStatus.EXECUTED
    assert executed.result is not None
    assert executed.result.kind is ExecutionResultKind.INVOICE
    [created] = scene.invoices()
    assert created.id == executed.result.id
    # Solo el borrador: ni número ni fecha de emisión (CA-FA-51).
    assert not created.is_issued
    assert created.number is None
    assert created.phase_type is BillingPhase.FULL
    [signed] = payload["drafts"]
    assert signed["total"] == str(created.totals.total_amount.amount)
    assert scene.agent_events() == [
        (
            AuditEventType.INVOICE_DRAFT_CREATED,
            {"source_quote_id": scene.quote.id, "pending_action_id": executed.id},
        )
    ]


@pytest.mark.req("RF-FA-10")
def test_un_anticipo_solo_lleva_un_importe_que_ha_escrito_el_usuario():
    scene = Scene()
    proposal = {"presupuesto_id": "p1", "fase": "anticipo", "importe_anticipo": "500"}

    # «Cóbrale la mitad»: la cifra no está en ningún mensaje del usuario (CA-FA-52).
    assert _rejected(lambda: scene.invoice_proposal("250", **proposal)) == AMOUNT_NOT_SAID

    draft = scene.invoice_proposal("500", **proposal)
    request = _json(draft.payload)["request"]
    assert isinstance(request, dict)
    assert request["gross_amount"] == "500.00"
    [advance] = _json(draft.payload)["drafts"]
    assert advance["phase"] == "advance"
    assert advance["total"] == "500.00"


@pytest.mark.req("RF-FA-10")
def test_la_certificacion_usa_la_linea_que_se_llama_asi_y_no_adivina():
    scene = Scene()
    draft = scene.invoice_proposal(
        presupuesto_id="p1",
        fase="certificacion",
        lineas=[{"concepto": "punto de luz", "cantidad": "2"}],
    )
    [progress] = _json(draft.payload)["drafts"]
    [line] = progress["lines"]
    assert (line["description"], line["quantity"]) == (LIGHT_POINT, "2")

    unknown = [{"concepto": "Cuadro eléctrico", "cantidad": "1"}]
    rejected = _rejected(
        lambda: scene.invoice_proposal(presupuesto_id="p1", fase="certificacion", lineas=unknown)
    )
    assert rejected == LINE_NOT_MATCHED


def test_si_la_obra_ya_tiene_ese_borrador_al_confirmar_no_se_crea_otro():
    scene = Scene()
    action = scene.pending(
        ToolName.PROPOSE_INVOICE, scene.invoice_proposal(presupuesto_id="p1", fase="completa")
    )
    # Entretanto, el usuario la prepara desde la pantalla «Facturar».
    use_case = InvoiceQuote(scene.factory, scene.clock, FakeSubscriptions())
    asyncio.run(
        use_case.execute(
            scene.tenant, scene.user.user_id, scene.quote.id, PhaseRequest(phase=BillingPhase.FULL)
        )
    )

    with pytest.raises(StaleProposalError):
        scene.confirm(action)

    assert len(scene.invoices()) == 1
    assert asyncio.run(stored(scene.factory, action)).status is PendingActionStatus.PENDING


@pytest.mark.req("RF-PR-02")
def test_una_factura_suelta_lleva_los_precios_de_la_regla_y_ninguno_inventado():
    scene = Scene(history=True)
    lines = [{"concepto": LIGHT_POINT, "cantidad": "3", "unidad": "ud"}]
    draft = scene.invoice_proposal(cliente_id="c1", descripcion="Luces del salón", lineas=lines)
    [standalone] = _json(draft.payload)["drafts"]
    [line] = standalone["lines"]
    assert (line["unit_price"], line["price_source"]) == ("45.00", "history_median")

    executed = scene.confirm(scene.pending(ToolName.PROPOSE_INVOICE, draft))

    [created] = scene.invoices()
    assert executed.result is not None
    assert created.id == executed.result.id
    assert not created.is_issued
    assert created.quote_version_id is None
    assert [str(item.unit_price.amount) for item in created.lines] == ["45.00"]

    # Sin precio en el catálogo ni en lo facturado, la factura no se propone.
    bare = Scene()
    rejected = _rejected(lambda: bare.invoice_proposal(cliente_id="c1", lineas=lines))
    assert rejected == UNPRICED_LINE


@pytest.mark.req("RN-15")
@pytest.mark.owasp("LLM06")
@pytest.mark.parametrize(
    "texts",
    [
        {"descripcion": "Luces, con el cable a 0,1234 €/m"},
        {"descripcion": "Luces, con el cable a 0,1234"},
        {"concepto": f"{LIGHT_POINT} (coste 0,1234)"},
        {"unidad": "ud a 12 €"},
        {"descripcion": f"Luces {OPEN}r1.precios.1.precio_unitario_sin_iva{CLOSE}"},
    ],
)
def test_un_precio_de_coste_no_entra_en_los_textos_de_una_factura(texts: dict[str, str]):
    scene = Scene(history=True)
    scene.cost_prices = frozenset({Decimal("0.1234")})
    line = {"concepto": LIGHT_POINT, "cantidad": "3", "unidad": "ud"}
    line |= {key: value for key, value in texts.items() if key in line}

    rejected = _rejected(
        lambda: scene.invoice_proposal(
            cliente_id="c1", descripcion=texts.get("descripcion", "Luces"), lineas=[line]
        )
    )

    assert rejected == AMOUNT_IN_TEXT


@pytest.mark.req("RN-15")
def test_un_importe_que_dijo_el_autonomo_si_entra_en_la_descripcion():
    scene = Scene(history=True)
    lines = [{"concepto": LIGHT_POINT, "cantidad": "3", "unidad": "ud"}]

    draft = scene.invoice_proposal(
        "300", cliente_id="c1", descripcion="Luces, cable de 2,5 mm, de 300 €", lineas=lines
    )

    [standalone] = _json(draft.payload)["drafts"]
    assert standalone["description"] == "Luces, cable de 2,5 mm, de 300 €"


# Cada dato firmado para volver a preparar la factura y dónde lo ve el usuario
# en la tarjeta. Si se firma uno nuevo, tiene que salir en ella (S8-01).
_INVOICE_REQUEST_ON_CARD = {
    "customer_id": "customer",
    "description": "drafts[].description",
    "quote_id": "quote",
    "phase": "phase",
    "gross_amount": "drafts[] (la línea del anticipo)",
    "lines": "drafts[].lines",
}


@pytest.mark.req("RF-FA-10")
@pytest.mark.parametrize(
    ("amounts", "arguments"),
    [
        pytest.param(
            (),
            {
                "cliente_id": "c1",
                "descripcion": "Luces del salón",
                "lineas": [{"concepto": LIGHT_POINT, "cantidad": "3", "unidad": "ud"}],
            },
            id="suelta",
        ),
        pytest.param((), {"presupuesto_id": "p1", "fase": "completa"}, id="completa"),
        pytest.param(
            ("500",),
            {"presupuesto_id": "p1", "fase": "anticipo", "importe_anticipo": "500"},
            id="anticipo",
        ),
        pytest.param(
            (),
            {
                "presupuesto_id": "p1",
                "fase": "certificacion",
                "lineas": [{"concepto": "punto de luz", "cantidad": "2"}],
            },
            id="certificacion",
        ),
    ],
)
def test_todo_lo_que_la_propuesta_pone_en_el_borrador_sale_en_la_tarjeta(
    amounts: tuple[str, ...], arguments: dict[str, Any]
):
    scene = Scene(history=True)
    draft = scene.invoice_proposal(*amounts, **arguments)
    assert set(_json(draft.payload)["request"]) == set(_INVOICE_REQUEST_ON_CARD)
    action = scene.pending(ToolName.PROPOSE_INVOICE, draft)
    card = pending_action_out(scene.view(action)).invoice
    assert card is not None

    scene.confirm(action)

    created = sorted(scene.invoices(), key=lambda invoice: len(invoice.lines))
    assert [_created(invoice) for invoice in created] == sorted(
        (_shown(item) for item in card.drafts), key=lambda shown: len(shown["lines"])
    )
    assert {invoice.customer_id for invoice in created} == {card.customer.id}
    if card.quote is None:
        # La descripción la escribió el modelo: el usuario la ve antes de confirmar.
        assert [item.description for item in card.drafts] == ["Luces del salón"]
    else:
        assert card.quote.id == scene.quote.id
        assert {item.description for item in card.drafts} == {"Reforma de baño"}


# ------------------------------------------------------------- rectificativas


@pytest.mark.req("RF-FA-04")
def test_confirmar_una_rectificativa_crea_solo_su_borrador():
    scene = Scene()
    issued = scene.issued_full_invoice()
    draft = scene.correction_proposal(issued.id, motivo="no_correspondia")
    payload = _json(draft.payload)
    assert payload["title"] == f"Corregir la factura {issued.number}"
    assert payload["cause"] == "not_due"
    assert payload["changes"] == []

    executed = scene.confirm(scene.pending(ToolName.PROPOSE_CORRECTIVE_INVOICE, draft))

    assert executed.result is not None
    corrective = scene.factory.state.invoices[InvoiceId(executed.result.id)]
    assert isinstance(corrective, CorrectiveInvoice)
    assert not corrective.is_issued
    assert [item.invoice_id for item in corrective.rectified] == [issued.id]
    [event] = scene.agent_events()
    assert event == (AuditEventType.INVOICE_DRAFT_CREATED, {"pending_action_id": executed.id})


@pytest.mark.req("RF-FA-04")
def test_un_precio_corregido_solo_vale_si_lo_ha_escrito_el_usuario():
    scene = Scene()
    issued = scene.issued_full_invoice()
    wrong_price = {
        "motivo": "cantidad_o_precio",
        "lineas": [{"concepto": LIGHT_POINT, "precio": "40"}],
    }

    rejected = _rejected(lambda: scene.correction_proposal(issued.id, "45", **wrong_price))
    assert rejected == AMOUNT_NOT_SAID

    draft = scene.correction_proposal(issued.id, "40", **wrong_price)
    [change] = _json(draft.payload)["changes"]
    assert change == {
        "description": LIGHT_POINT,
        "quantity_before": "3",
        "unit_price_before": "45.00",
        "quantity_after": "3",
        "unit_price_after": "40.00",
    }
    # Sin las líneas, con ese motivo no hay corrección que preparar.
    missing = _rejected(lambda: scene.correction_proposal(issued.id, motivo="trabajo_cambiado"))
    assert missing == CORRECTION_DATA


@pytest.mark.req("RF-FA-04")
def test_la_rectificativa_de_un_anticipo_ensena_lo_facturado_y_lo_cobrado_de_verdad():
    scene = Scene()
    issued = scene.issued(PhaseRequest(phase=BillingPhase.ADVANCE, gross_amount=Money.of("500")))
    draft = scene.correction_proposal(
        issued.id, "400", motivo="cantidad_o_precio", importe_cobrado="400"
    )
    payload = _json(draft.payload)
    # No cambia ninguna línea, pero sí el importe: la tarjeta no puede decir que no cambia (S8-02).
    assert payload["changes"] == []
    assert payload["advance"] == {"invoiced": "500.00", "collected": "400.00"}
    assert set(payload["request"]) == {"invoice_id", "cause", "gross_amount", "lines"}
    action = scene.pending(ToolName.PROPOSE_CORRECTIVE_INVOICE, draft)
    card = pending_action_out(scene.view(action)).correction
    assert card is not None
    assert card.advance is not None
    assert (card.advance.invoiced, card.advance.collected) == ("500.00", "400.00")

    executed = scene.confirm(action)

    assert executed.result is not None
    corrective = scene.factory.state.invoices[InvoiceId(executed.result.id)]
    assert _created(corrective) == _shown(card.draft)
    # Se cobraron 100 € menos de lo facturado: la rectificativa los resta.
    assert card.draft.total == "-100.00"


@pytest.mark.req("RF-FA-04")
def test_un_borrador_no_se_rectifica():
    scene = Scene()
    use_case = InvoiceQuote(scene.factory, scene.clock, FakeSubscriptions())
    [view] = asyncio.run(
        use_case.execute(
            scene.tenant, scene.user.user_id, scene.quote.id, PhaseRequest(phase=BillingPhase.FULL)
        )
    )
    rejected = _rejected(lambda: scene.correction_proposal(view.invoice.id, motivo="datos"))
    assert rejected == INVOICE_NOT_ISSUED


# ------------------------------------------------------------------- cobros


@pytest.mark.req("RF-FA-06")
@pytest.mark.req("RN-F-10")
def test_un_cobro_sin_importe_es_lo_que_queda_y_al_confirmar_queda_apuntado():
    scene = Scene()
    issued = scene.issued_full_invoice()
    draft = scene.payment_proposal(issued.id, forma="transferencia")
    payload = _json(draft.payload)
    total = issued.totals.collectible
    assert payload["amount"] == str(total.amount)
    assert payload["pending_after"] == "0.00"
    assert payload["method"] == "transfer"

    executed = scene.confirm(scene.pending(ToolName.PROPOSE_PAYMENT, draft))

    assert executed.result is not None
    assert executed.result.kind is ExecutionResultKind.PAYMENT
    [payment] = scene.factory.state.payments.values()
    assert (payment.id, payment.amount, payment.method) == (
        executed.result.id,
        total,
        PaymentMethod.TRANSFER,
    )
    [event] = scene.agent_events()
    assert event[0] is AuditEventType.PAYMENT_REGISTERED
    assert event[1]["pending_action_id"] == executed.id
    # La tarjeta lleva a la factura del cobro.
    assert scene.view(executed).result_invoice_id == issued.id


@pytest.mark.req("RN-F-10")
def test_un_cobro_que_ya_no_deja_lo_mismo_pendiente_no_se_apunta():
    scene = Scene()
    issued = scene.issued_full_invoice()
    action = scene.pending(
        ToolName.PROPOSE_PAYMENT,
        scene.payment_proposal(issued.id, "100", importe="100", forma="bizum"),
    )
    # Entretanto, otro cobro desde la ficha.
    register = RegisterMovement(scene.factory, scene.clock, FakeSubscriptions())
    movement = MovementInput(
        kind=PaymentKind.PAYMENT,
        amount=Money.of("50.00"),
        paid_at=NOW.date(),
        method=PaymentMethod.CASH,
    )
    asyncio.run(register.execute(scene.tenant, scene.user.user_id, issued.id, movement))

    with pytest.raises(StaleProposalError):
        scene.confirm(action)

    assert len(scene.factory.state.payments) == 1


@pytest.mark.req("RN-F-10")
def test_un_cobro_superior_a_lo_pendiente_no_se_propone():
    scene = Scene()
    issued = scene.issued_full_invoice()
    rejected = _rejected(
        lambda: scene.payment_proposal(issued.id, "99999", importe="99999", forma="tarjeta")
    )
    assert rejected == PAYMENT_EXCEEDS


def test_la_fecha_de_un_cobro_no_puede_ser_futura():
    scene = Scene()
    issued = scene.issued_full_invoice()
    tomorrow = (NOW + timedelta(days=1)).date().isoformat()
    rejected = _rejected(
        lambda: scene.payment_proposal(issued.id, fecha=tomorrow, forma="efectivo")
    )
    assert "futura" in rejected


# ------------------------------------------------------------- el resultado


def test_si_el_borrador_se_borra_la_propuesta_sabe_que_ya_no_existe():
    scene = Scene()
    draft = scene.invoice_proposal(presupuesto_id="p1", fase="completa")
    executed = scene.confirm(scene.pending(ToolName.PROPOSE_INVOICE, draft))
    assert executed.result is not None
    before = scene.view(executed)
    assert (before.result_exists, before.result_invoice_id, before.result_number) == (
        True,
        executed.result.id,
        None,
    )
    created = scene.factory.state.invoices[InvoiceId(executed.result.id)]

    delete = DeleteInvoiceDraft(scene.factory, scene.clock, FakeSubscriptions())
    asyncio.run(delete.execute(scene.tenant, scene.user.user_id, created.id, created.lock_version))

    after = scene.view(executed)
    # CA-FA-53: la tarjeta dice que ya no existe y no enlaza.
    assert (after.result_exists, after.result_invoice_id) == (False, None)
