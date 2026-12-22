"""Una propuesta del agente del usuario de la sesión: estado, contenido y resultado (ADR-018).

La tarjeta del chat la vuelve a pedir al recargar la página. La de otra
cuenta o de otro usuario no existe (404, RN-10). Solo lee: no la bloquea.

Si ya se ejecutó, añade el número del presupuesto que creó: la propuesta solo
guarda su id (ADR-035).
"""

from dataclasses import dataclass

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.use_cases.invoices.payment_proposal import read_payment
from kapataz.application.use_cases.pending_actions.common import PendingActionNotFoundError
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.assistant.pending_action import ExecutionResultKind, PendingAction
from kapataz.domain.billing.ids import InvoiceId, QuoteId


@dataclass(frozen=True, slots=True)
class PendingActionView:
    """La propuesta y lo que se sabe hoy de lo que creó.

    ``result_number`` es su número, para enseñarlo (``P-2026-0015``; un borrador
    de factura no tiene). ``result_exists`` es False si ya no existe: un
    borrador se puede borrar después (CA-FA-53). ``result_invoice_id`` es la
    factura a la que lleva la tarjeta: la creada, o la del cobro.
    """

    action: PendingAction
    result_number: str | None = None
    result_exists: bool = True
    result_invoice_id: InvoiceId | None = None


class GetPendingAction:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self, user: AuthenticatedUser, action_id: PendingActionId
    ) -> PendingActionView:
        async with self._uow_factory() as uow:
            await uow.set_tenant(user.tenant_id)
            action = await uow.pending_actions.get(action_id)
            if action is None or action.user_id != user.user_id:
                raise PendingActionNotFoundError("La propuesta no existe.")
            return await _view(uow, action)


async def _view(uow: UnitOfWork, action: PendingAction) -> PendingActionView:
    result = action.result
    if result is None:
        return PendingActionView(action)
    match result.kind:
        case ExecutionResultKind.QUOTE:
            quote_id = QuoteId(result.id)
            number = (await uow.quotes.numbers_of({quote_id})).get(quote_id)
            return PendingActionView(
                action,
                result_number=None if number is None else str(number),
                result_exists=number is not None,
            )
        case ExecutionResultKind.INVOICE:
            invoice = await uow.invoices.get(InvoiceId(result.id))
            if invoice is None:
                return PendingActionView(action, result_exists=False)
            return PendingActionView(
                action,
                result_number=None if invoice.number is None else str(invoice.number),
                result_invoice_id=invoice.id,
            )
        case ExecutionResultKind.PAYMENT:
            # Un cobro no se borra (se anula); su factura está en lo firmado.
            parsed = read_payment(action.arguments)
            return PendingActionView(
                action, result_invoice_id=None if parsed is None else parsed[0]
            )
