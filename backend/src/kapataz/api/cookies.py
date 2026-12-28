"""Cookies de acceso: sesión, CSRF, entrada a medias y dispositivo conocido (ADR-025, F-07).

Con ``COOKIE_SECURE=true`` (obligatorio en producción) los nombres llevan el
prefijo ``__Host-``: el navegador solo las acepta con ``Secure``, ``Path=/`` y
sin ``Domain``, así que otro subdominio de kodigolab.es no puede fijarlas ni
pisarlas. Con ``COOKIE_SECURE=false`` (solo en local por http, también a la IP
del portátil desde el móvil) el navegador rechazaría una cookie ``__Host-``
sin ``Secure``, y los nombres van sin prefijo.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Response

from kapataz.domain.accounts.model import SESSION_TTL
from kapataz.domain.accounts.throttling import KNOWN_DEVICE_TTL

HOST_PREFIX = "__Host-"
LOCAL_SESSION_COOKIE = "kapataz_session"
LOCAL_CSRF_COOKIE = "kapataz_csrf"
LOCAL_LOGIN_COOKIE = "kapataz_login"
LOCAL_DEVICE_COOKIE = "kapataz_device"
SESSION_COOKIE = HOST_PREFIX + LOCAL_SESSION_COOKIE
CSRF_COOKIE = HOST_PREFIX + LOCAL_CSRF_COOKIE
LOGIN_COOKIE = HOST_PREFIX + LOCAL_LOGIN_COOKIE
DEVICE_COOKIE = HOST_PREFIX + LOCAL_DEVICE_COOKIE


@dataclass(frozen=True, slots=True)
class AuthCookies:
    """Nombre y atributos de las cookies, según ``COOKIE_SECURE``."""

    secure: bool

    @property
    def session_name(self) -> str:
        return SESSION_COOKIE if self.secure else LOCAL_SESSION_COOKIE

    @property
    def csrf_name(self) -> str:
        return CSRF_COOKIE if self.secure else LOCAL_CSRF_COOKIE

    @property
    def login_name(self) -> str:
        return LOGIN_COOKIE if self.secure else LOCAL_LOGIN_COOKIE

    @property
    def device_name(self) -> str:
        return DEVICE_COOKIE if self.secure else LOCAL_DEVICE_COOKIE

    def session_token(self, cookies: Mapping[str, str]) -> str | None:
        return cookies.get(self.session_name)

    def csrf_token(self, cookies: Mapping[str, str]) -> str | None:
        return cookies.get(self.csrf_name)

    def login_token(self, cookies: Mapping[str, str]) -> str | None:
        return cookies.get(self.login_name)

    def device_token(self, cookies: Mapping[str, str]) -> str | None:
        return cookies.get(self.device_name)

    def set_session(self, response: Response, token: str, *, lasts: timedelta) -> None:
        self._set(response, self.session_name, token, lasts)

    def clear_session(self, response: Response) -> None:
        self._clear(response, self.session_name)

    def set_login(self, response: Response, token: str, *, lasts: timedelta) -> None:
        """La entrada a medias (RF-AC-04). Es otra cookie: no vale como sesión."""
        self._set(response, self.login_name, token, lasts)

    def clear_login(self, response: Response) -> None:
        self._clear(response, self.login_name)

    def set_device(self, response: Response, token: str) -> None:
        """Este navegador ya ha entrado en esa cuenta (S10-32). Sigue al cerrar la sesión."""
        self._set(response, self.device_name, token, KNOWN_DEVICE_TTL)

    def _set(self, response: Response, name: str, token: str, lasts: timedelta) -> None:
        response.set_cookie(
            name,
            token,
            max_age=max(0, int(lasts.total_seconds())),
            path="/",
            secure=self.secure,
            httponly=True,
            samesite="lax",
        )

    def _clear(self, response: Response, name: str) -> None:
        response.delete_cookie(name, path="/", secure=self.secure, httponly=True, samesite="lax")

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
