"""Una propuesta del agente del usuario de la sesión: estado, contenido y resultado (ADR-018).

La tarjeta del chat la vuelve a pedir al recargar la página. La de otra
cuenta o de otro usuario no existe (404, RN-10). Solo lee: no la bloquea.

Si ya se ejecutó, añade el número del presupuesto que creó: la propuesta solo
guarda su id (ADR-035).
"""

from dataclasses import dataclass

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.use_cases.pending_actions.common import PendingActionNotFoundError
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.assistant.pending_action import ExecutionResultKind, PendingAction
from kapataz.domain.billing.ids import QuoteId


@dataclass(frozen=True, slots=True)
class PendingActionView:
    """``result_number`` es el número de lo que creó, para enseñarlo (``P-2026-0015``)."""

    action: PendingAction
    result_number: str | None = None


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
            return PendingActionView(action, await _result_number(uow, action))


async def _result_number(uow: UnitOfWork, action: PendingAction) -> str | None:
    if action.result is None or action.result.kind is not ExecutionResultKind.QUOTE:
        return None
    quote_id = QuoteId(action.result.id)
    number = (await uow.quotes.numbers_of({quote_id})).get(quote_id)
    return None if number is None else str(number)
