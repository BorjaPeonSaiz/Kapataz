"""Una propuesta del agente del usuario de la sesión: estado y resultado (ADR-018, ADR-035).

La tarjeta del chat la vuelve a pedir al recargar la página. La de otra
cuenta o de otro usuario no existe (404, RN-10). Solo lee: no la bloquea.
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.pending_actions.common import PendingActionNotFoundError
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.assistant.pending_action import PendingAction


class GetPendingAction:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, user: AuthenticatedUser, action_id: PendingActionId) -> PendingAction:
        async with self._uow_factory() as uow:
            await uow.set_tenant(user.tenant_id)
            action = await uow.pending_actions.get(action_id)
        if action is None or action.user_id != user.user_id:
            raise PendingActionNotFoundError("La propuesta no existe.")
        return action
