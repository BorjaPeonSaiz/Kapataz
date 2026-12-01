"""Health check del contenedor de la api: ``python -m kapataz.healthcheck`` (F-08).

Lo usan el ``HEALTHCHECK`` del Dockerfile y el de ``kapataz`` en
docker-compose.yml. Sano si:

- ``/api/health`` responde 200 (la app y la base de datos), y
- fuera de ``APP_ENV=local``, ``/openapi.json`` y ``/docs`` responden 404: en
  producción no se publican el esquema ni la documentación interactiva. Sin
  ``APP_ENV`` o con un valor desconocido se exige lo mismo que en producción.

Solo la biblioteca estándar y sin leer ``Settings``: corre cada 15 s.
"""

import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from http import HTTPStatus

BASE_URL = "http://127.0.0.1:8000"
HEALTH_PATH = "/api/health"
# Lo que solo existe con APP_ENV=local (api/app.py).
LOCAL_ONLY_PATHS = ("/openapi.json", "/docs")
# El de Compose y el del Dockerfile cortan a los 5 s.
_HEALTH_TIMEOUT_SECONDS = 2.5
_PATH_TIMEOUT_SECONDS = 1.0

# Estado HTTP de una ruta, o None si no responde.
Fetch = Callable[[str, float], int | None]


def fetch_status(path: str, timeout: float) -> int | None:
    try:
        with urllib.request.urlopen(f"{BASE_URL}{path}", timeout=timeout) as response:  # noqa: S310 - URL fija
            status: int = response.status
            return status
    except urllib.error.HTTPError as error:
        return error.code
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def problems(app_env: str | None, fetch: Fetch = fetch_status) -> list[str]:
    """Lo que no está bien; vacía si el contenedor está sano."""
    found: list[str] = []
    health = fetch(HEALTH_PATH, _HEALTH_TIMEOUT_SECONDS)
    if health != HTTPStatus.OK:
        found.append(f"{HEALTH_PATH} responde {health}")
    if app_env != "local":
        for path in LOCAL_ONLY_PATHS:
            status = fetch(path, _PATH_TIMEOUT_SECONDS)
            if status != HTTPStatus.NOT_FOUND:
                found.append(f"{path} responde {status} y en producción debe dar 404")
    return found


def main() -> int:
    found = problems(os.environ.get("APP_ENV"))
    for problem in found:
        sys.stderr.write(f"{problem}\n")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
