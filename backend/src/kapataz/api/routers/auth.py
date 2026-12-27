"""Cuentas: CSRF, registro, verificación, inicio y cierre de sesión (RF-AC-01, ADR-025)."""

from fastapi import APIRouter, Request, Response, status

from kapataz.api.dependencies import (
    SPACE_HEADER,
    Cookies,
    Csrf,
    CurrentUser,
    Services,
    SwitchingUser,
    session_user,
)
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.auth import (
    AiNoticeOut,
    AiNoticeRequest,
    LoginRequest,
    MeResponse,
    RegisterRequest,
    SpaceRequest,
    VerifyEmailRequest,
)
from kapataz.application.services import AppServices
from kapataz.domain.accounts.ai_notice import AI_NOTICE_VERSION
from kapataz.domain.accounts.model import AccountSpace, AuthenticatedUser

router = APIRouter(prefix="/auth", tags=["cuentas"])


@router.get(
    "/csrf",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Entrega la cookie CSRF",
    description=(
        "Fija la cookie `__Host-kapataz_csrf` (`kapataz_csrf` en local por http, con "
        "`COOKIE_SECURE=false`), legible por JavaScript. Toda petición con método no "
        "seguro bajo /api debe enviar su valor en la cabecera `X-CSRF-Token`. El token "
        "va ligado a la sesión: el inicio y el cierre de sesión entregan otro."
    ),
)
async def csrf(request: Request, tokens: Csrf, cookies: Cookies) -> Response:
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    session = cookies.session_token(request.cookies)
    current = cookies.csrf_token(request.cookies)
    # Se reutiliza el token vigente para que varias pestañas no se pisen.
    token = (
        current
        if current is not None and tokens.is_valid(current, session)
        else tokens.issue(session)
    )
    cookies.set_csrf(response, token)
    return response


@router.post(
    "/register",
    status_code=status.HTTP_202_ACCEPTED,
    response_class=Response,
    summary="Registro con verificación de email",
    description=(
        "Responde 202 tanto si el email es nuevo como si ya existe, para no revelar "
        "qué emails tienen cuenta. Con el registro cerrado (RN-13) solo admite los "
        "emails habilitados."
    ),
    responses=problem_openapi_responses(403, 422, 429),
)
async def register(body: RegisterRequest, services: Services) -> Response:
    await services.register_account.execute(body.email, body.password)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post(
    "/verify-email",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Verifica el email con el token del enlace",
    responses=problem_openapi_responses(400, 403, 422),
)
async def verify_email(body: VerifyEmailRequest, services: Services) -> Response:
    await services.verify_email.execute(body.token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/login",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Inicia sesión y fija la cookie de sesión",
    description=(
        "Fija la cookie de sesión `HttpOnly` (`__Host-kapataz_session`, o "
        "`kapataz_session` con `COOKIE_SECURE=false`) y otra cookie CSRF ligada a ella."
    ),
    responses=problem_openapi_responses(401, 403, 422, 429),
)
async def login(
    body: LoginRequest, request: Request, services: Services, tokens: Csrf, cookies: Cookies
) -> Response:
    issued = await services.log_in.execute(
        body.email,
        body.password,
        previous_session_token=cookies.session_token(request.cookies),
    )
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    cookies.set_session(
        response, issued.token, expires_at=issued.expires_at, now=services.clock.now()
    )
    cookies.set_csrf(response, tokens.issue(issued.token))
    return response


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Cierra la sesión y la revoca en el servidor",
    description="Borra la cookie de sesión y entrega otra cookie CSRF, ya sin sesión.",
    responses=problem_openapi_responses(403),
)
async def logout(request: Request, services: Services, tokens: Csrf, cookies: Cookies) -> Response:
    await services.log_out.execute(cookies.session_token(request.cookies))
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    cookies.clear_session(response)
    cookies.set_csrf(response, tokens.issue(None))
    return response


@router.get(
    "/me",
    response_model=MeResponse,
    summary="Usuario de la sesión",
    responses=problem_openapi_responses(401),
)
async def me(user: CurrentUser, services: Services) -> MeResponse:
    return await _me(user, services)


@router.put(
    "/space",
    response_model=MeResponse,
    summary="Entra en la demostración o vuelve a la cuenta propia",
    description=(
        "Cambia toda la sesión, también en las demás pestañas. Cada escritura posterior manda "
        f"en `{SPACE_HEADER}` el espacio que la pestaña cree tener (`own`, el valor si falta, o "
        "`demo`); si no es el de la sesión, 409 `/problemas/espacio-cambiado`. 404 "
        "`/problemas/demostracion-no-disponible` si no hay datos de ejemplo. Cada inicio de "
        "sesión empieza en la cuenta propia."
    ),
    responses=problem_openapi_responses(401, 403, 404, 422),
)
async def switch_space(
    body: SpaceRequest, request: Request, user: SwitchingUser, services: Services
) -> MeResponse:
    await services.switch_account_space.execute(user, AccountSpace(body.space))
    return await _me(await session_user(request, services, recheck=True), services)


@router.put(
    "/ai-notice",
    response_model=MeResponse,
    summary="Acepta el aviso de cómo se usa la IA",
    description=(
        "Guarda la versión y la fecha, por usuario (RNF-01). 409 "
        "`/problemas/aviso-de-ia-cambiado` si la versión no es la vigente: la pestaña enseña "
        "un texto viejo y tiene que recargarse."
    ),
    responses=problem_openapi_responses(401, 403, 409, 422),
)
async def accept_ai_notice(
    body: AiNoticeRequest, request: Request, user: CurrentUser, services: Services
) -> MeResponse:
    await services.accept_ai_notice.execute(user, body.version)
    return await _me(await session_user(request, services, recheck=True), services)


async def _me(user: AuthenticatedUser, services: AppServices) -> MeResponse:
    space = await services.get_space_status.execute(user)
    return MeResponse(
        user_id=user.user_id,
        email=user.email,
        tenant_id=user.tenant_id,
        space=user.space.value,
        demo_available=space.demo_available,
        can_issue=space.can_issue,
        ai_notice=_ai_notice_out(user),
    )


def _ai_notice_out(user: AuthenticatedUser) -> AiNoticeOut:
    accepted = user.ai_notice
    return AiNoticeOut(
        version=AI_NOTICE_VERSION,
        pending=user.ai_notice_pending,
        accepted_version=None if accepted is None else accepted.version,
        accepted_at=None if accepted is None else accepted.accepted_at,
    )
