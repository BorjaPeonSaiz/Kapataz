"""Ejecutores de las propuestas de facturas, rectificativas y cobros (ADR-018, D5).

Corren dentro de la transacción de Confirmar y usan lo mismo que la pantalla:
``invoice_quote_in`` y el alta del borrador suelto, ``create_correction_in`` y
``register_movement_in``, con el actor ``agent_confirmed`` (ADR-035).

- **Facturas y rectificativas: solo el borrador.** Ninguno emite, ni llama a
  ``IssueInvoice``: emitir es siempre un paso aparte, en la pantalla de la
  factura (RF-FA-01, S6-15).
- **El cobro queda apuntado**, con RN-F-10; se puede anular desde la ficha.
- **Volver a validar** (S6-15): lo que sale al confirmar se compara con lo
  firmado, que es lo que vio el usuario. Si ha cambiado el presupuesto, la
  factura, sus cobros, un precio o la fase ya no se puede preparar,
  ``StaleProposalError`` y no queda nada hecho: la transacción se deshace
  entera, también lo ya añadido.
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.use_cases.documents.common import CustomerNotFoundError
from kapataz.application.use_cases.invoices.common import settlement_of
from kapataz.application.use_cases.invoices.correction_proposal import read_request
from kapataz.application.use_cases.invoices.corrections import create_correction_in
from kapataz.application.use_cases.invoices.create_invoice_drafts import (
    add_draft,
    invoice_quote_in,
)
from kapataz.application.use_cases.invoices.invoice_proposal import (
    QuoteLineNotMatchedError,
    RequestedInvoice,
    UnpricedLineError,
    drafts_payload,
    phase_request,
    request_of,
    standalone_draft,
    standalone_lines,
)
from kapataz.application.use_cases.invoices.movements import register_movement_in
from kapataz.application.use_cases.invoices.payment_proposal import read_payment
from kapataz.application.use_cases.pending_actions.common import StaleProposalError
from kapataz.application.use_cases.quotes.common import QuoteLineNotFoundError
from kapataz.domain.assistant.pending_action import (
    ExecutionResult,
    ExecutionResultKind,
    JsonValue,
    PendingAction,
)
from kapataz.domain.billing.errors import (
    CorrectionNotAvailableError,
    InvalidInvoiceError,
    InvalidPaymentError,
    InvoiceNotFoundError,
    InvoiceNotIssuedError,
    InvoiceSubstitutedError,
    PaymentExceedsPendingError,
    PhaseNotAvailableError,
    QuoteNotFoundError,
)
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date

_STALE = "La propuesta ya no está al día."

# Lo que dice que el estado ya no es el de la tarjeta: no es un fallo nuestro.
_INVOICE_CHANGED = (
    PhaseNotAvailableError,
    QuoteNotFoundError,
    QuoteLineNotFoundError,
    QuoteLineNotMatchedError,
    UnpricedLineError,
    CustomerNotFoundError,
)
_CORRECTION_CHANGED = (
    CorrectionNotAvailableError,
    InvoiceNotFoundError,
    InvoiceNotIssuedError,
    InvoiceSubstitutedError,
    InvalidInvoiceError,
)
_PAYMENT_CHANGED = (
    InvoiceNotFoundError,
    InvoiceNotIssuedError,
    InvoiceSubstitutedError,
    PaymentExceedsPendingError,
    InvalidPaymentError,
)


class CreateInvoiceFromProposal:
    """``PendingActionExecutor`` de ``proponer_factura``: crea el borrador, nunca emite."""

    def __init__(self, clock: Clock, new_id: Callable[[], UUID] = uuid4) -> None:
        self._clock = clock
        self._new_id = new_id

    async def execute(self, uow: UnitOfWork, action: PendingAction) -> ExecutionResult:
        requested = request_of(action.arguments)
        if requested is None:
            raise StaleProposalError(_STALE)
        try:
            if requested.quote_id is None:
                drafts = await self._standalone(uow, action, requested)
            else:
                drafts = await self._from_quote(uow, action, requested)
        except _INVOICE_CHANGED as error:
            raise StaleProposalError(_STALE) from error
        return ExecutionResult(ExecutionResultKind.INVOICE, drafts[0].id)

    async def _standalone(
        self, uow: UnitOfWork, action: PendingAction, requested: RequestedInvoice
    ) -> tuple[Invoice, ...]:
        customer_id = requested.customer_id
        customer = None if customer_id is None else await uow.customers.get(customer_id)
        signed = action.arguments.get("customer")
        if customer is None or not isinstance(signed, dict) or customer.name != signed.get("name"):
            raise StaleProposalError(_STALE)
        now = self._clock.now()
        priced = await standalone_lines(uow, requested.lines, today=spain_date(now))
        draft = standalone_draft(
            tenant_id=action.tenant_id,
            customer_id=customer.id,
            description=requested.description,
            lines=tuple(line for line, _ in priced),
            new_id=InvoiceId(self._new_id()),
            now=now,
        )
        _require_signed(action, drafts_payload((draft,), sources=[s for _, s in priced]))
        await add_draft(uow, draft, action.user_id, None, self._clock, self._new_id, action.id)
        return (draft,)

    async def _from_quote(
        self, uow: UnitOfWork, action: PendingAction, requested: RequestedInvoice
    ) -> tuple[Invoice, ...]:
        quote_id = requested.quote_id
        quote = None if quote_id is None else await uow.quotes.get_for_update(quote_id)
        if quote is None:
            raise StaleProposalError(_STALE)
        drafts = await invoice_quote_in(
            uow,
            user_id=action.user_id,
            quote_id=quote.id,
            request=phase_request(quote, requested),
            clock=self._clock,
            new_id=self._new_id,
            pending_action_id=action.id,
        )
        _require_signed(action, drafts_payload(drafts))
        return drafts


class CreateCorrectionFromProposal:
    """``PendingActionExecutor`` de ``proponer_rectificativa``: crea el borrador, nunca emite."""

    def __init__(self, clock: Clock, new_id: Callable[[], UUID] = uuid4) -> None:
        self._clock = clock
        self._new_id = new_id

    async def execute(self, uow: UnitOfWork, action: PendingAction) -> ExecutionResult:
        parsed = read_request(action.arguments)
        if parsed is None:
            raise StaleProposalError(_STALE)
        invoice_id, request = parsed
        try:
            draft = await create_correction_in(
                uow,
                user_id=action.user_id,
                invoice_id=invoice_id,
                request=request,
                clock=self._clock,
                new_id=self._new_id,
                pending_action_id=action.id,
            )
        except _CORRECTION_CHANGED as error:
            raise StaleProposalError(_STALE) from error
        if drafts_payload((draft,))[0] != action.arguments.get("draft"):
            raise StaleProposalError(_STALE)
        return ExecutionResult(ExecutionResultKind.INVOICE, draft.id)


class RegisterPaymentFromProposal:
    """``PendingActionExecutor`` de ``proponer_cobro``: el cobro queda apuntado."""

    def __init__(self, clock: Clock, new_id: Callable[[], UUID] = uuid4) -> None:
        self._clock = clock
        self._new_id = new_id

    async def execute(self, uow: UnitOfWork, action: PendingAction) -> ExecutionResult:
        parsed = read_payment(action.arguments)
        if parsed is None:
            raise StaleProposalError(_STALE)
        invoice_id, data = parsed
        try:
            movement = await register_movement_in(
                uow,
                tenant_id=action.tenant_id,
                user_id=action.user_id,
                invoice_id=invoice_id,
                data=data,
                clock=self._clock,
                new_id=self._new_id,
                pending_action_id=action.id,
            )
        except _PAYMENT_CHANGED as error:
            raise StaleProposalError(_STALE) from error
        # Lo que quedará pendiente era parte de la tarjeta: si otro cobro ha
        # entrado entretanto, ya no es lo que vio el usuario.
        invoice = await uow.invoices.get(invoice_id)
        if invoice is None:  # pragma: no cover - se acaba de cobrar
            raise StaleProposalError(_STALE)
        settlement = await settlement_of(uow, invoice, today=spain_date(movement.created_at))
        if str(settlement.balance.pending.amount) != action.arguments.get("pending_after"):
            raise StaleProposalError(_STALE)
        return ExecutionResult(ExecutionResultKind.PAYMENT, movement.id)


def _require_signed(action: PendingAction, drafts: list[JsonValue]) -> None:
    if drafts != action.arguments.get("drafts"):
        raise StaleProposalError(_STALE)
