"""Dependencias de FastAPI: casos de uso, configuración y usuario autenticado."""

from typing import TYPE_CHECKING, Annotated

import structlog
from fastapi import Depends, Request

from kapataz.api.cookies import AuthCookies
from kapataz.api.csrf import SAFE_METHODS, CsrfTokens
from kapataz.application.services import AppServices
from kapataz.domain.accounts.device import Device
from kapataz.domain.accounts.errors import SpaceChangedError
from kapataz.domain.accounts.model import AccountSpace, AuthenticatedUser
from kapataz.infrastructure.settings import Settings

if TYPE_CHECKING:
    from kapataz.api.rate_limit import UserRateLimit


def get_services(request: Request) -> AppServices:
    services: AppServices = request.app.state.services
    return services


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_csrf_tokens(request: Request) -> CsrfTokens:
    tokens: CsrfTokens = request.app.state.csrf_tokens
    return tokens


def get_auth_cookies(request: Request) -> AuthCookies:
    cookies: AuthCookies = request.app.state.auth_cookies
    return cookies


def get_client_ip(request: Request) -> str:
    """La dirección de quien llama, para el límite de intentos. No se guarda ni se registra.

    Detrás del proxy es la de ``X-Forwarded-For``, que uvicorn solo acepta de
    ``FORWARDED_ALLOW_IPS``: el código no lee esa cabecera.
    """
    return "" if request.client is None else request.client.host


def get_client_device(request: Request) -> Device:
    """El navegador y el sistema, de una lista cerrada: la cabecera entera no se guarda (K7)."""
    return Device.from_user_agent(request.headers.get("user-agent", ""))


Services = Annotated[AppServices, Depends(get_services)]
ClientIp = Annotated[str, Depends(get_client_ip)]
ClientDevice = Annotated[Device, Depends(get_client_device)]
CurrentSettings = Annotated[Settings, Depends(get_settings)]
Csrf = Annotated[CsrfTokens, Depends(get_csrf_tokens)]
Cookies = Annotated[AuthCookies, Depends(get_auth_cookies)]


_USER_STATE = "authenticated_user"
# El espacio que la pestaña cree tener (docs/08 §6.2). Sin cabecera, el propio.
SPACE_HEADER = "X-Kapataz-Space"


async def authenticate_request(
    request: Request, services: AppServices, *, recheck: bool = False
) -> AuthenticatedUser:
    """Quién hace la petición, por su cookie de sesión, o ``NotAuthenticatedError``.

    Lo usan ``CurrentUser`` y, antes de leer el cuerpo de una subida,
    ``UploadSlotsMiddleware`` (S4-13). El usuario queda en el estado de la
    petición: la segunda vez no se vuelve a la base de datos, salvo con
    ``recheck``, que vuelve a validar la sesión aunque ya se conozca (S4-19).

    En una escritura compara además el espacio de la sesión con el que la
    pestaña cree tener: si otra pestaña lo ha cambiado, ``SpaceChangedError``.
    Se compara siempre, también con el usuario ya conocido.
    """
    user = await session_user(request, services, recheck=recheck)
    if request.method not in SAFE_METHODS:
        _ensure_same_space(request, user)
    return user


def _ensure_same_space(request: Request, user: AuthenticatedUser) -> None:
    """Solo compara: la cabecera nunca elige en qué cuenta se escribe (E1)."""
    if request.headers.get(SPACE_HEADER, AccountSpace.OWN.value) != user.space.value:
        raise SpaceChangedError("La sesión trabaja en otro espacio que esta pestaña.")


async def session_user(
    request: Request, services: AppServices, *, recheck: bool = False
) -> AuthenticatedUser:
    """El usuario de la sesión, sin mirar en qué espacio cree estar la pestaña."""
    known = getattr(request.state, _USER_STATE, None)
    if isinstance(known, AuthenticatedUser) and not recheck:
        return known
    cookies = get_auth_cookies(request)
    user = await services.authenticate_session.execute(cookies.session_token(request.cookies))
    setattr(request.state, _USER_STATE, user)
    # Desde aquí, cada línea de log de la petición lleva la cuenta (ADR-015).
    structlog.contextvars.bind_contextvars(tenant_id=str(user.tenant_id))
    return user


async def get_current_user(request: Request, services: Services) -> AuthenticatedUser:
    return await authenticate_request(request, services)


CurrentUser = Annotated[AuthenticatedUser, Depends(get_current_user)]


async def get_ai_user(user: CurrentUser) -> AuthenticatedUser:
    """El usuario de una ruta que usa la IA: antes tiene que haber aceptado su aviso (RNF-01)."""
    user.ensure_ai_notice()
    return user


# Para toda ruta que acabe enviando algo a Claude o a la transcripción.
AiUser = Annotated[AuthenticatedUser, Depends(get_ai_user)]


async def get_switching_user(request: Request, services: Services) -> AuthenticatedUser:
    return await session_user(request, services)


# Solo para cambiar de espacio: ahí la pestaña puede no saber en cuál está.
SwitchingUser = Annotated[AuthenticatedUser, Depends(get_switching_user)]


async def get_deciding_user(request: Request, user: CurrentUser) -> AuthenticatedUser:
    """El usuario que confirma o descarta una propuesta, dentro de su ritmo (P10)."""
    limit: UserRateLimit = request.app.state.decision_limit
    limit.take(user.user_id)
    return user


DecidingUser = Annotated[AuthenticatedUser, Depends(get_deciding_user)]


async def get_demo_loading_user(request: Request, user: CurrentUser) -> AuthenticatedUser:
    """El usuario que carga los datos de ejemplo, dentro de su ritmo por minuto."""
    limit: UserRateLimit = request.app.state.demo_load_limit
    limit.take(user.user_id)
    return user


DemoLoadingUser = Annotated[AuthenticatedUser, Depends(get_demo_loading_user)]
