"""Cuentas: CSRF, registro, verificación, contraseña y sesión (RF-AC-01 a RF-AC-04, ADR-025)."""

from fastapi import APIRouter, Request, Response, status

from kapataz.api.cookies import AuthCookies
from kapataz.api.csrf import CsrfTokens
from kapataz.api.dependencies import (
    SPACE_HEADER,
    ClientDevice,
    ClientIp,
    Cookies,
    Csrf,
    CurrentUser,
    DemoLoadingUser,
    Services,
    SwitchingUser,
    session_user,
)
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.account_security import SecondFactorCodeRequest, SecondFactorLoginOut
from kapataz.api.schemas.auth import (
    AiNoticeOut,
    AiNoticeRequest,
    ChangePasswordRequest,
    DemoLoadRequest,
    LoginRequest,
    MeResponse,
    PasswordResetRequest,
    RegisterRequest,
    RegistrationOut,
    ResetPasswordRequest,
    SpaceRequest,
    SupportOut,
    VerifyEmailRequest,
)
from kapataz.application.services import AppServices
from kapataz.application.use_cases.demo_space import MAX_DEMO_LOADS_PER_MINUTE, DemoTrade
from kapataz.application.use_cases.log_in import PendingLogin
from kapataz.application.use_cases.session_opening import IssuedSession, LoggedIn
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


@router.get(
    "/registration",
    response_model=RegistrationOut,
    summary="Si el registro está abierto",
    description="Lo que dice la página de registro. Es igual para todos.",
)
async def registration(services: Services) -> RegistrationOut:
    return RegistrationOut(open=await services.register_account.is_open())


@router.get(
    "/support",
    response_model=SupportOut,
    summary="La dirección de soporte",
    description="Sin sesión: la necesita quien no puede entrar (RF-SA-08). Es igual para todos.",
)
async def support(services: Services) -> SupportOut:
    return SupportOut(email=await services.support_contact.email())


@router.post(
    "/register",
    status_code=status.HTTP_202_ACCEPTED,
    response_class=Response,
    summary="Registro con verificación de email",
    description=(
        "Responde 202 tanto si el email es nuevo como si ya tiene cuenta y, con el registro "
        "cerrado (RN-13), tanto si está habilitado como si no: no revela ninguna de las dos "
        "cosas. La cuenta se crea al verificar el email. 429 `/problemas/demasiados-intentos` "
        "si llegan muchas peticiones de la misma IP."
    ),
    responses=problem_openapi_responses(403, 422, 429),
)
async def register(body: RegisterRequest, ip: ClientIp, services: Services) -> Response:
    await services.register_account.execute(body.email, body.password, ip=ip)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post(
    "/verify-email",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Verifica el email con el token del enlace y la contraseña del registro",
    description=(
        "Crea la cuenta. Pide la contraseña de ese registro (422 "
        "`/problemas/contrasena-del-registro-incorrecta`): abrir por error el enlace de otro "
        "no activa nada."
    ),
    responses=problem_openapi_responses(400, 403, 422, 429),
)
async def verify_email(body: VerifyEmailRequest, ip: ClientIp, services: Services) -> Response:
    await services.verify_email.execute(body.token, body.password, ip=ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/request-password-reset",
    status_code=status.HTTP_202_ACCEPTED,
    response_class=Response,
    summary="Pide un enlace para elegir otra contraseña",
    description=(
        "Responde 202 tenga o no cuenta ese email. El enlace dura una hora y sirve una vez; "
        "pedir otro no anula el anterior."
    ),
    responses=problem_openapi_responses(403, 422, 429),
)
async def request_password_reset(
    body: PasswordResetRequest, ip: ClientIp, services: Services
) -> Response:
    await services.request_password_reset.execute(body.email, ip=ip)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post(
    "/reset-password",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Cambia la contraseña con el token del enlace",
    description="Cierra todas las sesiones y no abre ninguna. Anula los demás enlaces.",
    responses=problem_openapi_responses(400, 403, 422, 429),
)
async def reset_password(body: ResetPasswordRequest, services: Services) -> Response:
    await services.reset_password.execute(body.token, body.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/login",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Inicia sesión y fija la cookie de sesión",
    description=(
        "Fija la cookie de sesión `HttpOnly` (`__Host-kapataz_session`, o "
        "`kapataz_session` con `COOKIE_SECURE=false`) y otra cookie CSRF ligada a ella. Si la "
        "cuenta tiene segundo factor, 202 y ninguna sesión: falta el código, en "
        "`/api/auth/login/second-factor`, antes de 5 minutos."
    ),
    responses={
        202: {"description": "Falta el código del segundo factor."},
        **problem_openapi_responses(401, 403, 422, 429),
    },
)
async def login(
    body: LoginRequest,
    request: Request,
    ip: ClientIp,
    device: ClientDevice,
    services: Services,
    tokens: Csrf,
    cookies: Cookies,
) -> Response:
    result = await services.log_in.execute(
        body.email,
        body.password,
        ip=ip,
        device=device,
        device_token=cookies.device_token(request.cookies),
        previous_session_token=cookies.session_token(request.cookies),
    )
    if isinstance(result, PendingLogin):
        response = Response(status_code=status.HTTP_202_ACCEPTED)
        cookies.set_login(response, result.token, lasts=result.expires_at - services.clock.now())
        return response
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _enter(response, result, services, tokens, cookies)
    return response


@router.post(
    "/login/second-factor",
    response_model=SecondFactorLoginOut,
    summary="Termina de entrar con el código del segundo factor",
    description=(
        "Vale un código de la app o uno de recuperación. 422 "
        "`/problemas/segundo-factor-incorrecto` si no vale. 401 "
        "`/problemas/segundo-factor-caducado` a los 5 minutos o a los 5 fallos: hay que volver a "
        "escribir la contraseña."
    ),
    responses=problem_openapi_responses(401, 403, 422, 429),
)
async def login_second_factor(
    body: SecondFactorCodeRequest,
    request: Request,
    response: Response,
    ip: ClientIp,
    device: ClientDevice,
    services: Services,
    tokens: Csrf,
    cookies: Cookies,
) -> SecondFactorLoginOut:
    result = await services.complete_login.execute(
        cookies.login_token(request.cookies),
        body.code,
        ip=ip,
        device=device,
        previous_session_token=cookies.session_token(request.cookies),
    )
    _enter(response, result, services, tokens, cookies)
    cookies.clear_login(response)
    return SecondFactorLoginOut(recovery_codes_left=result.recovery_codes_left)


@router.put(
    "/password",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Cambia la contraseña con la sesión abierta",
    description=(
        "Pide la actual (422 `/problemas/contrasena-actual-incorrecta`). Cierra las demás "
        "sesiones y renueva la de este dispositivo: entrega otra cookie de sesión y otra CSRF."
    ),
    responses=problem_openapi_responses(401, 403, 409, 422, 429),
)
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    ip: ClientIp,
    device: ClientDevice,
    user: CurrentUser,
    services: Services,
    tokens: Csrf,
    cookies: Cookies,
) -> Response:
    result = await services.change_password.execute(
        user,
        body.current_password,
        body.new_password,
        ip=ip,
        device=device,
        device_token=cookies.device_token(request.cookies),
    )
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _enter(response, result, services, tokens, cookies)
    return response


def _enter(
    response: Response,
    result: LoggedIn,
    services: AppServices,
    tokens: CsrfTokens,
    cookies: AuthCookies,
) -> None:
    """Con la contraseña demostrada: además de la sesión, este navegador pasa a ser conocido."""
    _set_session(response, result.session, services, tokens, cookies)
    cookies.set_device(response, result.device_token)


def _set_session(
    response: Response,
    issued: IssuedSession,
    services: AppServices,
    tokens: CsrfTokens,
    cookies: AuthCookies,
) -> None:
    cookies.set_session(response, issued.token, lasts=issued.expires_at - services.clock.now())
    cookies.set_csrf(response, tokens.issue(issued.token))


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


@router.post(
    "/space",
    response_model=MeResponse,
    summary="Carga los datos de ejemplo en la demostración",
    description=(
        "Crea la demostración de la cuenta con un profesional inventado: clientes, catálogo, "
        "presupuestos, facturas, cobros, compras y ofertas de proveedor (RF-CF-04). Tarda unos "
        "segundos y no entra en ella: eso lo hace `PUT`. Si algo falla, no queda nada y se puede "
        "repetir: 503 `/problemas/demostracion-no-cargada`. 409 "
        "`/problemas/espacio-de-demostracion-ya-existe` si ya la hay, "
        "`/problemas/demostracion-cargandose` si se está cargando, "
        "`/problemas/demostracion-vaciandose` si aún se borran los ficheros de la anterior y "
        "`/problemas/demostracion-en-uso` si no se puede vaciar una que se quedó a medias. "
        "La búsqueda encuentra los documentos un poco después, cuando se indexan. 429 "
        "`/problemas/demasiadas-peticiones` con `Retry-After`: más de "
        f"{MAX_DEMO_LOADS_PER_MINUTE} cargas por minuto."
    ),
    responses=problem_openapi_responses(401, 403, 409, 422, 429, 503),
)
async def set_up_demo_space(
    body: DemoLoadRequest, request: Request, user: DemoLoadingUser, services: Services
) -> MeResponse:
    await services.set_up_demo_space.execute(user, DemoTrade(body.trade))
    return await _me(await session_user(request, services, recheck=True), services)


@router.delete(
    "/space",
    response_model=MeResponse,
    summary="Vacía la demostración y vuelve a la cuenta propia",
    description=(
        "Borra todos los datos de ejemplo, también las facturas emitidas en la demostración, y "
        "saca de ella a todas las sesiones de la cuenta (RF-CF-04). Los datos propios no se "
        "tocan, y el uso de IA de la demostración sigue contando en el límite del mes. No se "
        "puede deshacer. 404 `/problemas/demostracion-no-disponible` si no hay datos de ejemplo; "
        "409 `/problemas/demostracion-en-uso` si se cruza varias veces con otra escritura en ellos."
    ),
    responses=problem_openapi_responses(401, 403, 404, 409),
)
async def empty_demo_space(request: Request, user: SwitchingUser, services: Services) -> MeResponse:
    await services.empty_demo_space.execute(user)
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
