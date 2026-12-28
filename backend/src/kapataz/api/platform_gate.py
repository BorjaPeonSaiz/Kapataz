"""La puerta de la zona de superadministración (ADR-031, K8).

Sin una sesión de plataforma, cualquier ruta de ``/api/platform`` responde el
mismo 404 que una que no existe, sin leer el cuerpo ni validar nada: un 401, un
405 o un 422 dirían que la zona está ahí. Solo pasa el acceso, y si falla, por lo
que sea, también responde ese 404.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

import structlog
from fastapi import Response
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kapataz.api.cookies import HOST_PREFIX
from kapataz.api.csrf import CSRF_HEADER, SAFE_METHODS, CsrfTokens
from kapataz.api.errors import not_found_response
from kapataz.application.use_cases.platform.access import AuthenticatedAdmin
from kapataz.domain.platform.errors import PlatformAccessError
from kapataz.infrastructure.logging.exception_summary import exception_summary

PLATFORM_PATH: Final = "/api/platform"
SESSION_PATH: Final = f"{PLATFORM_PATH}/session"
LOCAL_PLATFORM_SESSION_COOKIE: Final = "kapataz_platform_session"
LOCAL_PLATFORM_CSRF_COOKIE: Final = "kapataz_platform_csrf"

_ADMIN_STATE = "platform_admin"
_log = structlog.get_logger("kapataz.http")


def is_platform_path(path: str) -> bool:
    return path == PLATFORM_PATH or path.startswith(f"{PLATFORM_PATH}/")


@dataclass(frozen=True, slots=True)
class PlatformCookies:
    """Las de la zona, distintas de las de un cliente y con ``SameSite=Strict`` (K8)."""

    secure: bool

    @property
    def session_name(self) -> str:
        return self._name(LOCAL_PLATFORM_SESSION_COOKIE)

    @property
    def csrf_name(self) -> str:
        return self._name(LOCAL_PLATFORM_CSRF_COOKIE)

    def session_token(self, cookies: Mapping[str, str]) -> str | None:
        return cookies.get(self.session_name)

    def open(self, response: Response, token: str, csrf: str, *, lasts: timedelta) -> None:
        self._set(response, self.session_name, token, lasts, httponly=True)
        # Legible por JavaScript a propósito: la página la copia en X-CSRF-Token.
        self._set(response, self.csrf_name, csrf, lasts, httponly=False)

    def clear(self, response: Response) -> None:
        for name, httponly in ((self.session_name, True), (self.csrf_name, False)):
            response.delete_cookie(
                name, path="/", secure=self.secure, httponly=httponly, samesite="strict"
            )

    def _name(self, local: str) -> str:
        return HOST_PREFIX + local if self.secure else local

    def _set(
        self, response: Response, name: str, value: str, lasts: timedelta, *, httponly: bool
    ) -> None:
        response.set_cookie(
            name,
            value,
            max_age=max(0, int(lasts.total_seconds())),
            path="/",
            secure=self.secure,
            httponly=httponly,
            samesite="strict",
        )


class PlatformCsrf:
    """El doble envío de la zona, ligado a su sesión y no a la de un cliente (F-07).

    Solo vale en sus rutas: en las de un cliente, el suyo.
    """

    def __init__(self, tokens: CsrfTokens, cookies: PlatformCookies) -> None:
        self._tokens = tokens
        self._cookies = cookies

    def matches(self, request: Request) -> bool:
        session = self._cookies.session_token(request.cookies)
        if session is None or not is_platform_path(request.scope["path"]):
            return False
        return self._tokens.matches(
            request.cookies.get(self._cookies.csrf_name),
            request.headers.get(CSRF_HEADER),
            session,
        )


type AuthenticateAdmin = Callable[[str | None], Awaitable[AuthenticatedAdmin]]


class PlatformGateMiddleware:
    """Va por dentro de ``CsrfMiddleware``: una escritura sin ningún CSRF responde el mismo
    403 que en cualquier otra ruta de ``/api``, exista o no."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        cookies: PlatformCookies,
        csrf: PlatformCsrf,
        authenticate: AuthenticateAdmin,
    ) -> None:
        self.app = app
        self._cookies = cookies
        self._csrf = csrf
        self._authenticate = authenticate

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_platform_path(scope["path"]):
            await self.app(scope, receive, send)
            return
        if scope["method"] == "POST" and scope["path"] == SESSION_PATH:
            await self._enter(scope, receive, send)
            return
        request = Request(scope)
        try:
            admin = await self._admin(request)
        except PlatformAccessError:
            await not_found_response()(scope, receive, send)
            return
        setattr(request.state, _ADMIN_STATE, admin)
        await self.app(scope, receive, send)

    async def _admin(self, request: Request) -> AuthenticatedAdmin:
        if request.method not in SAFE_METHODS and not self._csrf.matches(request):
            raise PlatformAccessError("La escritura no trae el CSRF de la zona.")
        return await self._authenticate(self._cookies.session_token(request.cookies))

    async def _enter(self, scope: Scope, receive: Receive, send: Send) -> None:
        """El acceso. Cualquier fallo (el código, el límite, un campo mal o un error nuestro)
        da el mismo 404: un 500 diría que la zona existe."""
        started = failed = False

        async def send_or_hide(message: Message) -> None:
            nonlocal started, failed
            started = True
            if message["type"] == "http.response.start" and message["status"] >= 400:  # noqa: PLR2004
                failed = True
                _log.warning("acceso_a_la_plataforma_rechazado", motivo=message["status"])
                await not_found_response()(scope, receive, send)
            if not failed:
                await send(message)

        try:
            await self.app(scope, receive, send_or_hide)
        except Exception as error:
            if started:
                raise
            _log.error("acceso_a_la_plataforma_fallido", **exception_summary(error))
            await not_found_response()(scope, receive, send)


def admin_of(request: Request) -> AuthenticatedAdmin:
    """Quien ha pasado la puerta. Una ruta de la zona fuera de ella no llegaría a nada."""
    admin = getattr(request.state, _ADMIN_STATE, None)
    if not isinstance(admin, AuthenticatedAdmin):
        raise PlatformAccessError("La petición no ha pasado por la puerta de la zona.")
    return admin
