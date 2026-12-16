"""Lo común a confirmar y descartar una propuesta: errores propios y su carga."""

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.assistant.pending_action import PendingAction


class PendingActionNotFoundError(ApplicationError):
    """No hay propuesta con ese id del usuario de la sesión.

    La de otra cuenta, la de otro usuario de la misma cuenta y la que no
    existe dan el mismo error (RN-10, ADR-018): la respuesta no dice cuál.
    """

    slug = "accion-pendiente-no-encontrada"


class PendingActionNotExecutableError(ApplicationError):
    """La herramienta de la propuesta aún no tiene ejecutor: no se confirma nada.

    Desde el Bloque 7 lo tiene ``proponer_presupuesto``; las demás llegan con
    las facturas (``PendingActionExecutors``). La propuesta sigue pendiente.
    """

    slug = "accion-pendiente-sin-ejecutor"


class StaleProposalError(ApplicationError):
    """Algo ha cambiado desde que se preparó la propuesta: no se guarda nada (D5, S6-15).

    No dice qué: el motivo concreto no se enseña (``docs/07`` §8.2).
    """

    slug = "propuesta-desactualizada"


async def own_action_for_update(
    uow: UnitOfWork, user: AuthenticatedUser, action_id: PendingActionId
) -> PendingAction:
    """La propuesta del usuario, bloqueada hasta el final de la transacción.

    La cuenta la pone la unidad de trabajo (RLS). El usuario se comprueba
    aquí y otra vez en el dominio; su conversación es suya por la clave
    foránea compuesta ``(tenant_id, conversation_id, user_id)`` (0017).
    """
    action = await uow.pending_actions.get_for_update(action_id)
    if action is None or action.user_id != user.user_id:
        msg = "La propuesta no existe."
        raise PendingActionNotFoundError(msg)
    return action
