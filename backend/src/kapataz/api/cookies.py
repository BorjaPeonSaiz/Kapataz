"""Cookies de sesión y CSRF (ADR-025, F-07).

Con ``COOKIE_SECURE=true`` (obligatorio en producción) los nombres llevan el
prefijo ``__Host-``: el navegador solo las acepta con ``Secure``, ``Path=/`` y
sin ``Domain``, así que otro subdominio de kodigolab.es no puede fijarlas ni
pisarlas. Con ``COOKIE_SECURE=false`` (solo en local por http, también a la IP
del portátil desde el móvil) el navegador rechazaría una cookie ``__Host-``
sin ``Secure``, y los nombres van sin prefijo.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from fastapi import Response

from kapataz.domain.accounts.model import SESSION_TTL

HOST_PREFIX = "__Host-"
LOCAL_SESSION_COOKIE = "kapataz_session"
LOCAL_CSRF_COOKIE = "kapataz_csrf"
SESSION_COOKIE = HOST_PREFIX + LOCAL_SESSION_COOKIE
CSRF_COOKIE = HOST_PREFIX + LOCAL_CSRF_COOKIE


@dataclass(frozen=True, slots=True)
class AuthCookies:
    """Nombre y atributos de las dos cookies, según ``COOKIE_SECURE``."""

    secure: bool

    @property
    def session_name(self) -> str:
        return SESSION_COOKIE if self.secure else LOCAL_SESSION_COOKIE

    @property
    def csrf_name(self) -> str:
        return CSRF_COOKIE if self.secure else LOCAL_CSRF_COOKIE

    def session_token(self, cookies: Mapping[str, str]) -> str | None:
        return cookies.get(self.session_name)

    def csrf_token(self, cookies: Mapping[str, str]) -> str | None:
        return cookies.get(self.csrf_name)

    def set_session(
        self, response: Response, token: str, *, expires_at: datetime, now: datetime
    ) -> None:
        response.set_cookie(
            self.session_name,
            token,
            max_age=max(0, int((expires_at - now).total_seconds())),
            path="/",
            secure=self.secure,
            httponly=True,
            samesite="lax",
        )

    def clear_session(self, response: Response) -> None:
        response.delete_cookie(
            self.session_name, path="/", secure=self.secure, httponly=True, samesite="lax"
        )

    def set_csrf(self, response: Response, token: str) -> None:
        # Legible por JavaScript a propósito: la SPA la copia en X-CSRF-Token.
        response.set_cookie(
            self.csrf_name,
            token,
            max_age=int(SESSION_TTL.total_seconds()),
            path="/",
            secure=self.secure,
            httponly=False,
            samesite="lax",
        )
