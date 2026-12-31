"""Carga los datos de ejemplo de una cuenta en el entorno local: ``python -m kapataz.local_demo``.

La lanza ``deploy/local-demo.sh`` dentro del contenedor de la api, después de crear
la cuenta con ``kapataz-admin create-user``. Hace lo mismo que «Probar con datos de
ejemplo»: entra con el email y la contraseña y pide la carga a la API (RF-CF-04). Así
no añade otra forma de cargar, y lo que se comprueba es lo que usa la app.
``tools/seed_demo.py`` no sirve aquí: no va en la imagen.

Lee de la entrada estándar el email, la contraseña y el oficio, uno por línea: la
contraseña no queda en la lista de procesos. Solo funciona con ``APP_ENV=local``.
Solo la biblioteca estándar y sin leer ``Settings``.
"""

import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from http import HTTPStatus
from http.cookies import SimpleCookie
from typing import NamedTuple

from kapataz.healthcheck import BASE_URL

# Cargar tarda 2 o 3 segundos (docs/11 §7); con el equipo cargado, bastante más.
_TIMEOUT_SECONDS = 120


class Reply(NamedTuple):
    status: int
    set_cookies: list[str]


# Método, ruta, cuerpo JSON (o None) y cabeceras.
Send = Callable[[str, str, bytes | None, Mapping[str, str]], Reply]


class LocalDemoError(Exception):
    """No se ha podido cargar; el mensaje dice en qué paso."""


def send_http(method: str, path: str, body: bytes | None, headers: Mapping[str, str]) -> Reply:
    request = urllib.request.Request(  # noqa: S310 - URL fija
        f"{BASE_URL}{path}", data=body, headers=dict(headers), method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:  # noqa: S310
            return Reply(response.status, response.headers.get_all("Set-Cookie") or [])
    except urllib.error.HTTPError as error:
        return Reply(error.code, [])


class _Browser:
    """Las cookies y el CSRF, como la SPA.

    A mano y no con ``http.cookiejar``: con ``--https`` las cookies son ``Secure`` y
    aquí, dentro del contenedor, se habla por http.
    """

    def __init__(self, send: Send) -> None:
        self._send = send
        self._cookies: dict[str, str] = {}

    def request(self, method: str, path: str, body: Mapping[str, str] | None = None) -> int:
        headers = {"Content-Type": "application/json"}
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        for name, value in self._cookies.items():
            if name.endswith("kapataz_csrf"):
                headers["X-CSRF-Token"] = value
        data = None if body is None else json.dumps(body).encode()
        reply = self._send(method, path, data, headers)
        for line in reply.set_cookies:
            for name, morsel in SimpleCookie(line).items():
                self._cookies[name] = morsel.value
        return reply.status


def load(email: str, password: str, trade: str, send: Send = send_http) -> None:
    browser = _Browser(send)
    steps: tuple[tuple[str, str, str, Mapping[str, str] | None, HTTPStatus], ...] = (
        ("preparar la entrada", "GET", "/api/auth/csrf", None, HTTPStatus.NO_CONTENT),
        (
            "entrar",
            "POST",
            "/api/auth/login",
            {"email": email, "password": password},
            HTTPStatus.NO_CONTENT,
        ),
        ("cargar los datos", "POST", "/api/auth/space", {"trade": trade}, HTTPStatus.OK),
    )
    for step, method, path, body, expected in steps:
        status = browser.request(method, path, body)
        if status != expected:
            msg = f"al {step}, la app ha respondido {status}"
            raise LocalDemoError(msg)
    # Los datos ya están: si no se puede cerrar la sesión, se avisa y nada más.
    if browser.request("POST", "/api/auth/logout") != HTTPStatus.NO_CONTENT:
        sys.stderr.write("Aviso: la sesión que ha cargado los datos sigue abierta.\n")


def main() -> int:
    if os.environ.get("APP_ENV") != "local":
        sys.stderr.write("Solo se usa en el entorno local (APP_ENV=local).\n")
        return 1
    lines = sys.stdin.read().splitlines()
    try:
        email, password, trade = lines
    except ValueError:
        sys.stderr.write("Hacen falta tres líneas: email, contraseña y oficio.\n")
        return 1
    try:
        load(email, password, trade)
    except (LocalDemoError, OSError) as error:
        sys.stderr.write(f"No se han cargado los datos de ejemplo: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
