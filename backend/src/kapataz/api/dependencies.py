"""Dependencias de FastAPI: casos de uso, configuración y usuario autenticado."""

from typing import TYPE_CHECKING, Annotated

import structlog
from fastapi import Depends, Request

from kapataz.api.cookies import AuthCookies
from kapataz.api.csrf import CsrfTokens
from kapataz.application.services import AppServices
from kapataz.domain.accounts.model import AuthenticatedUser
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


Services = Annotated[AppServices, Depends(get_services)]
CurrentSettings = Annotated[Settings, Depends(get_settings)]
Csrf = Annotated[CsrfTokens, Depends(get_csrf_tokens)]
Cookies = Annotated[AuthCookies, Depends(get_auth_cookies)]


_USER_STATE = "authenticated_user"


async def authenticate_request(
    request: Request, services: AppServices, *, recheck: bool = False
) -> AuthenticatedUser:
    """Quién hace la petición, por su cookie de sesión, o ``NotAuthenticatedError``.

    Lo usan ``CurrentUser`` y, antes de leer el cuerpo de una subida,
    ``UploadSlotsMiddleware`` (S4-13). El usuario queda en el estado de la
    petición: la segunda vez no se vuelve a la base de datos, salvo con
    ``recheck``, que vuelve a validar la sesión aunque ya se conozca (S4-19).
    """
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


async def get_deciding_user(request: Request, user: CurrentUser) -> AuthenticatedUser:
    """El usuario que confirma o descarta una propuesta, dentro de su ritmo (P10)."""
    limit: UserRateLimit = request.app.state.decision_limit
    limit.take(user.user_id)
    return user


DecidingUser = Annotated[AuthenticatedUser, Depends(get_deciding_user)]
