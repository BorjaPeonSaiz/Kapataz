"""/api/pending-actions: consultar, confirmar o descartar una propuesta del agente (ADR-018).

Solo la interfaz confirma: el modelo no tiene ninguna herramienta para ello.
Toda ruta trabaja con la cuenta y el usuario de la sesión: una propuesta de
otra cuenta, de otro usuario o que no existe responde 404, sin decir cuál
(RN-10). Confirmar y descartar exigen la cabecera CSRF (middleware) y tienen un
límite de ritmo por usuario (``DecidingUser``, P10). Las reglas están en el
dominio y en los casos de uso.
"""

from uuid import UUID

import structlog
from fastapi import APIRouter

from kapataz.api.dependencies import CurrentUser, DecidingUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.pending_action_mapping import pending_action_out
from kapataz.api.schemas.pending_actions import PendingActionOut
from kapataz.application.services import AppServices
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.assistant.pending_action import MAX_DECISIONS_PER_MINUTE

router = APIRouter(prefix="/pending-actions", tags=["propuestas"])

_ERRORS = (
    "404 `/problemas/accion-pendiente-no-encontrada`: no existe, es de otra cuenta o de otro "
    "usuario. 409 `/problemas/accion-pendiente-caducada`: han pasado sus 30 minutos (queda "
    "caducada). 409 `/problemas/cambio-de-estado-de-accion-pendiente-no-permitido`: ya no "
    "admite ese cambio. 429 `/problemas/demasiadas-peticiones` con `Retry-After`: más de "
    f"{MAX_DECISIONS_PER_MINUTE} confirmaciones y descartes por minuto."
)


def _bind(use_case: str) -> None:
    structlog.contextvars.bind_contextvars(use_case=use_case)


async def _view(
    services: AppServices, user: AuthenticatedUser, action_id: PendingActionId
) -> PendingActionOut:
    view = await services.get_pending_action.execute(user, action_id)
    return pending_action_out(view.action, result_number=view.result_number)


@router.get(
    "/{pending_action_id}",
    response_model=PendingActionOut,
    summary="Estado de una propuesta del agente y lo que creó",
    description=(
        "Para la tarjeta del chat al recargar la página: estado, horas, el contenido firmado "
        "que enseña (`quote`) y `result` si se ejecutó. 404 "
        "`/problemas/accion-pendiente-no-encontrada`: no existe, es de otra cuenta o de otro "
        "usuario."
    ),
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_pending_action(
    pending_action_id: UUID, user: CurrentUser, services: Services
) -> PendingActionOut:
    _bind("get_pending_action")
    return await _view(services, user, PendingActionId(pending_action_id))


@router.post(
    "/{pending_action_id}/confirm",
    response_model=PendingActionOut,
    summary="Confirma una propuesta del agente: la ejecuta una sola vez",
    description=(
        "Comprueba la firma, la caducidad, la cuenta y el usuario, y ejecuta la operación en la "
        "misma transacción, si sigue al día. Un segundo Confirmar (o un doble clic) devuelve el "
        f"resultado del primero sin repetir nada. {_ERRORS} 409 "
        "`/problemas/accion-pendiente-rechazada`: la firma no cuadra. 409 "
        "`/problemas/propuesta-desactualizada`: algo ha cambiado desde que se preparó (el "
        "cliente o un precio) y no se guarda nada. 409 "
        "`/problemas/accion-pendiente-sin-ejecutor`: la herramienta aún no se puede ejecutar "
        "(todas menos `proponer_presupuesto`); sigue pendiente. 403 "
        "`/problemas/suscripcion-inactiva` sin suscripción activa (RN-12)."
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422, 429, 503),
)
async def confirm_pending_action(
    pending_action_id: UUID, user: DecidingUser, services: Services
) -> PendingActionOut:
    _bind("confirm_pending_action")
    action = await services.confirm_pending_action.execute(user, PendingActionId(pending_action_id))
    return await _view(services, user, action.id)


@router.post(
    "/{pending_action_id}/discard",
    response_model=PendingActionOut,
    summary="Descarta una propuesta del agente",
    description=(
        "No escribe nada más que el estado de la propuesta. Descartar dos veces devuelve lo "
        f"mismo. {_ERRORS}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422, 429),
)
async def discard_pending_action(
    pending_action_id: UUID, user: DecidingUser, services: Services
) -> PendingActionOut:
    _bind("discard_pending_action")
    action = await services.discard_pending_action.execute(user, PendingActionId(pending_action_id))
    return await _view(services, user, action.id)
