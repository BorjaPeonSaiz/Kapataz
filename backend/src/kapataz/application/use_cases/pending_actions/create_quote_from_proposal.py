"""Crear el presupuesto de una propuesta confirmada: ejecutor de ``proponer_presupuesto`` (D5).

Corre dentro de la transacción de Confirmar y usa el mismo alta que el
formulario (``create_quote_in``, ADR-018): número, borrador y evento
``quote_created`` con el actor ``agent_confirmed`` (ADR-035).

Antes de guardar nada comprueba que la propuesta firmada sigue al día (S6-15).
Si algo ha cambiado, ``StaleProposalError`` y no queda nada hecho:

- el cliente existe y se llama como decía la tarjeta; si era nuevo, sigue sin
  haber ninguno parecido (P5);
- cada precio y su origen, calculados otra vez con la misma regla, son los que
  vio el usuario. El precio que se guarda es siempre el que calcula el
  servidor al confirmar, y es igual al firmado.
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.use_cases.pending_actions.common import StaleProposalError
from kapataz.application.use_cases.prices.propose_quote_lines import SimilarQuoteNotFoundError
from kapataz.application.use_cases.quotes.common import QuoteDraftInput, QuoteLineInput
from kapataz.application.use_cases.quotes.create_quote_draft import create_quote_in
from kapataz.application.use_cases.quotes.quote_proposal import (
    QuoteProposal,
    has_similar_customer,
    read_proposal,
)
from kapataz.domain.assistant.pending_action import (
    ExecutionResult,
    ExecutionResultKind,
    PendingAction,
)
from kapataz.domain.billing.quote import QuoteLine
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import Customer, CustomerId

_STALE = "La propuesta ya no está al día."


class CreateQuoteFromProposal:
    """``PendingActionExecutor`` de ``proponer_presupuesto``."""

    def __init__(self, clock: Clock, new_id: Callable[[], UUID] = uuid4) -> None:
        self._clock = clock
        self._new_id = new_id

    async def execute(self, uow: UnitOfWork, action: PendingAction) -> ExecutionResult:
        proposal = read_proposal(action.arguments)
        if proposal is None:
            raise StaleProposalError(_STALE)
        customer_id = await self._customer(uow, action, proposal)
        try:
            quote = await create_quote_in(
                uow,
                tenant_id=action.tenant_id,
                user_id=action.user_id,
                customer_id=customer_id,
                data=_draft(proposal),
                clock=self._clock,
                new_id=self._new_id,
                pending_action_id=action.id,
            )
        except SimilarQuoteNotFoundError as error:
            raise StaleProposalError(_STALE) from error
        signed = [_priced(item.line) for item in proposal.lines]
        if [_priced(line) for line in quote.current_version.lines] != signed:
            raise StaleProposalError(_STALE)
        return ExecutionResult(ExecutionResultKind.QUOTE, quote.id)

    async def _customer(
        self, uow: UnitOfWork, action: PendingAction, proposal: QuoteProposal
    ) -> CustomerId:
        if proposal.customer_id is not None:
            customer = await uow.customers.get(proposal.customer_id)
            if customer is None or customer.name != proposal.customer_name:
                raise StaleProposalError(_STALE)
            return customer.id
        if await has_similar_customer(uow, proposal.customer_name):
            raise StaleProposalError(_STALE)
        created = Customer(
            id=CustomerId(self._new_id()),
            tenant_id=action.tenant_id,
            name=proposal.customer_name,
            tax_id=None,
            address=None,
            created_at=self._clock.now(),
        )
        await uow.customers.add(created)
        return created.id


def _draft(proposal: QuoteProposal) -> QuoteDraftInput:
    return QuoteDraftInput(
        subject=proposal.subject,
        lines=tuple(
            QuoteLineInput(
                id=None,
                description=item.line.description,
                quantity=item.line.quantity,
                unit=item.line.unit,
                unit_price=None,
                is_material=item.line.is_material,
                use_proposal=True,
                similar_quote=item.similar_quote,
            )
            for item in proposal.lines
        ),
    )


def _priced(line: QuoteLine) -> tuple[object, object]:
    return line.unit_price, line.price_source
