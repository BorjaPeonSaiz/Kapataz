"""Descartar una propuesta del agente: el botón Descartar (ADR-018).

No escribe nada más que el estado de la propuesta, así que no necesita la
firma ni la suscripción activa. Con la fila bloqueada:

- de otro usuario, de otra cuenta o inexistente: no existe (404);
- ya descartada (doble clic): se devuelve tal cual, sin error;
- caducada: se guarda como caducada (si aún no lo estaba) y se responde que
  ha caducado;
- confirmada o ejecutada: no se puede descartar (409).
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.pending_actions.common import own_action_for_update
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.errors import PendingActionExpiredError
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.assistant.pending_action import PendingAction, PendingActionStatus
from kapataz.domain.clock import Clock


class DiscardPendingAction:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, user: AuthenticatedUser, action_id: PendingActionId) -> PendingAction:
        async with self._uow_factory() as uow:
            await uow.set_tenant(user.tenant_id)
            action = await own_action_for_update(uow, user, action_id)
            if action.status is PendingActionStatus.DISCARDED:
                return action
            if action.status is PendingActionStatus.EXPIRED:
                msg = "La propuesta ha caducado."
                raise PendingActionExpiredError(msg)
            try:
                discarded = action.discard(
                    tenant_id=user.tenant_id, user_id=user.user_id, clock=self._clock
                )
            except PendingActionExpiredError:
                await uow.pending_actions.save(action.expire(clock=self._clock))
                await uow.commit()
                raise
            await uow.pending_actions.save(discarded)
            await uow.commit()
        return discarded
