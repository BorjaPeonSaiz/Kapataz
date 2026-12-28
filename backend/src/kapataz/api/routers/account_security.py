"""Seguridad de la cuenta: sesiones abiertas y segundo factor (RF-AC-02, RF-AC-04, ADR-025)."""

from uuid import UUID

from fastapi import APIRouter, Request, Response, status

from kapataz.api.dependencies import ClientIp, Cookies, CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.account_security import (
    OpenSessionOut,
    OpenSessionsOut,
    RecoveryCodesOut,
    SecondFactorConfirmRequest,
    SecondFactorOut,
    SecondFactorSetupOut,
)
from kapataz.application.use_cases.second_factor import Confirmation

router = APIRouter(prefix="/auth", tags=["cuentas"])

_CONFIRMED = (
    "Pide la contraseña (422 `/problemas/contrasena-actual-incorrecta`) y un código (422 "
    "`/problemas/segundo-factor-incorrecto`). 409 `/problemas/segundo-factor-cambiado` si la "
    "pestaña va por detrás."
)


@router.get(
    "/sessions",
    response_model=OpenSessionsOut,
    summary="Sesiones abiertas",
    description=(
        "La de esta petición, primero. De cada una se guardan el navegador y el sistema, sin la "
        "IP ni el lugar."
    ),
    responses=problem_openapi_responses(401),
)
async def open_sessions(user: CurrentUser, services: Services) -> OpenSessionsOut:
    sessions = await services.list_open_sessions.execute(user)
    return OpenSessionsOut(
        items=[
            OpenSessionOut(
                id=session.id,
                browser=session.device.browser,
                system=session.device.system,
                last_seen_at=session.last_seen_at,
                current=session.id == user.session_id,
            )
            for session in sessions
        ]
    )


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Cierra una sesión abierta",
    description="404 `/problemas/sesion-no-encontrada` si ya está cerrada o es de otra persona.",
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def close_session(session_id: UUID, user: CurrentUser, services: Services) -> Response:
    await services.close_session.execute(user, session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/sessions/close-others",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Cierra todas las sesiones menos esta",
    responses=problem_openapi_responses(401, 403, 409),
)
async def close_other_sessions(user: CurrentUser, services: Services) -> Response:
    await services.close_other_sessions.execute(user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/second-factor",
    response_model=SecondFactorOut,
    summary="Si se pide un código al entrar",
    responses=problem_openapi_responses(401),
)
async def second_factor(user: CurrentUser, services: Services) -> SecondFactorOut:
    current = await services.get_second_factor_status.execute(user)
    return SecondFactorOut(active=current.active, recovery_codes_left=current.recovery_codes_left)


@router.post(
    "/second-factor/setup",
    response_model=SecondFactorSetupOut,
    summary="Prepara el segundo factor",
    description=(
        "Da una clave nueva para la app de códigos. No cambia nada al entrar hasta que se activa, "
        "y prepararlo otra vez anula la clave anterior. 409 "
        "`/problemas/segundo-factor-cambiado` si ya está activado."
    ),
    responses=problem_openapi_responses(401, 403, 409),
)
async def prepare_second_factor(user: CurrentUser, services: Services) -> SecondFactorSetupOut:
    setup = await services.prepare_second_factor.execute(user)
    return SecondFactorSetupOut(secret=setup.secret, app_uri=setup.app_uri, qr=list(setup.qr))


@router.post(
    "/second-factor/activate",
    response_model=RecoveryCodesOut,
    summary="Activa el segundo factor",
    description=f"{_CONFIRMED} Aquí, solo uno de la app. Da los códigos de recuperación.",
    responses=problem_openapi_responses(401, 403, 409, 422, 429),
)
async def activate_second_factor(
    body: SecondFactorConfirmRequest,
    request: Request,
    ip: ClientIp,
    user: CurrentUser,
    services: Services,
    cookies: Cookies,
) -> RecoveryCodesOut:
    codes = await services.change_second_factor.activate(
        user, Confirmation(body.password, body.code, ip, cookies.device_token(request.cookies))
    )
    return RecoveryCodesOut(recovery_codes=list(codes))


@router.post(
    "/second-factor/recovery-codes",
    response_model=RecoveryCodesOut,
    summary="Da otros códigos de recuperación",
    description=f"{_CONFIRMED} Los anteriores dejan de valer.",
    responses=problem_openapi_responses(401, 403, 409, 422, 429),
)
async def renew_recovery_codes(
    body: SecondFactorConfirmRequest,
    request: Request,
    ip: ClientIp,
    user: CurrentUser,
    services: Services,
    cookies: Cookies,
) -> RecoveryCodesOut:
    codes = await services.change_second_factor.renew_recovery_codes(
        user, Confirmation(body.password, body.code, ip, cookies.device_token(request.cookies))
    )
    return RecoveryCodesOut(recovery_codes=list(codes))


@router.post(
    "/second-factor/disable",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Quita el segundo factor",
    description=f"{_CONFIRMED} Avisa por email.",
    responses=problem_openapi_responses(401, 403, 409, 422, 429),
)
async def disable_second_factor(
    body: SecondFactorConfirmRequest,
    request: Request,
    ip: ClientIp,
    user: CurrentUser,
    services: Services,
    cookies: Cookies,
) -> Response:
    await services.change_second_factor.disable(
        user, Confirmation(body.password, body.code, ip, cookies.device_token(request.cookies))
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
