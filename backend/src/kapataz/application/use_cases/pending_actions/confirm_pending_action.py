"""Confirmar una propuesta del agente: el botón Confirmar de la interfaz (ADR-018, RN-04).

En una sola transacción, con la fila de la propuesta bloqueada:

1. La propuesta tiene que ser del usuario de la sesión, en su cuenta; si no,
   no existe (404).
2. El dominio comprueba la firma (fallo cerrado), el estado y la caducidad,
   con el ``Clock``. Si ha caducado, se guarda como caducada y se responde que
   ha caducado.
3. **Idempotente:** si ya estaba confirmada o ejecutada (un segundo Confirmar,
   un doble clic que esperó al bloqueo), devuelve la propuesta como quedó la
   primera vez, sin repetir nada.
4. Sin ejecutor para su herramienta (todo el Bloque 6), error tipado y la
   propuesta sigue pendiente.
5. Con ejecutor: confirmada, ejecutada en la misma transacción y marcada
   ejecutada con lo que creó (``result``). Si el ejecutor falla, no queda
   nada hecho.

Confirmar lleva a una escritura: hace falta la suscripción activa (RN-12).

Registro en ``audit_events`` (ADR-035): lo escribe cada ejecutor, con actor
``agent_confirmed`` y el id de la propuesta, en esta misma transacción.
"""

import logging

from kapataz.application.agent.action_executors import PendingActionExecutors
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.pending_actions.common import (
    PendingActionNotExecutableError,
    own_action_for_update,
)
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.errors import (
    PendingActionAlreadyConfirmedError,
    PendingActionExpiredError,
    PendingActionRejectedError,
)
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.assistant.pending_action import (
    PendingAction,
    PendingActionSigner,
    PendingActionStatus,
)
from kapataz.domain.clock import Clock

_log = logging.getLogger(__name__)


class ConfirmPendingAction:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        signer: PendingActionSigner,
        executors: PendingActionExecutors,
        subscriptions: SubscriptionPort,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._signer = signer
        self._executors = executors
        self._subscriptions = subscriptions

    async def execute(self, user: AuthenticatedUser, action_id: PendingActionId) -> PendingAction:
        await require_active_subscription(self._subscriptions, user.tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(user.tenant_id)
            action = await own_action_for_update(uow, user, action_id)
            if action.status is PendingActionStatus.EXPIRED:
                msg = "La propuesta ha caducado."
                raise PendingActionExpiredError(msg)
            try:
                confirmed = action.confirm(
                    tenant_id=user.tenant_id,
                    user_id=user.user_id,
                    clock=self._clock,
                    signer=self._signer,
                )
            except PendingActionAlreadyConfirmedError:
                # La primera confirmación ya hizo todo: se devuelve su resultado.
                return action
            except PendingActionExpiredError:
                await uow.pending_actions.save(action.expire(clock=self._clock))
                await uow.commit()
                raise
            except PendingActionRejectedError:
                # El usuario ya se comprobó: solo puede fallar la firma. Es un
                # aviso de seguridad (fila alterada o secreto cambiado); solo ids.
                _log.warning(
                    "accion_pendiente_firma_no_valida pending_action_id=%s herramienta=%s",
                    action.id,
                    action.tool.value,
                )
                raise
            executor = self._executors.get(action.tool)
            if executor is None:
                msg = "La herramienta de la propuesta aún no se puede ejecutar."
                raise PendingActionNotExecutableError(msg)
            await uow.pending_actions.save(confirmed)
            result = await executor.execute(uow, confirmed)
            executed = confirmed.mark_executed(clock=self._clock, result=result)
            await uow.pending_actions.save(executed)
            await uow.commit()
        _log.info(
            "accion_pendiente_ejecutada pending_action_id=%s herramienta=%s",
            executed.id,
            executed.tool.value,
        )
        return executed
