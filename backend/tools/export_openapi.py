"""Exporta los contratos OpenAPI a ``docs/api/`` (ADR-002).

``openapi.json`` es el de la app y ``openapi-plataforma.json``, el de la zona de
superadministración, que va aparte para que la app no la mencione (ADR-031).

Uso, desde ``backend/``:

    uv run python tools/export_openapi.py          # escribe los ficheros
    uv run python tools/export_openapi.py --check  # falla si no coincide

El frontend genera su cliente tipado a partir del primero.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from kapataz.api.app import create_app, platform_openapi
from kapataz.bootstrap import build_container
from kapataz.infrastructure.settings import Settings

BACKEND_DIR = Path(__file__).resolve().parent.parent
OPENAPI_PATH = BACKEND_DIR.parent / "docs" / "api" / "openapi.json"
PLATFORM_OPENAPI_PATH = OPENAPI_PATH.with_name("openapi-plataforma.json")


def build_openapi_schema() -> dict[str, Any]:
    # Configuración ficticia: el contrato no depende del entorno y el motor de
    # base de datos no se conecta hasta la primera consulta.
    settings = Settings(
        _env_file=None,
        app_env="local",
        database_url="postgresql://export:export@localhost:5432/export",
        secret_key=SecretStr("exportacion-del-contrato-openapi-sin-secretos"),  # ficticia
        git_commit="export",
    )
    container = build_container(settings)
    return create_app(settings, container.services).openapi()


def render(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Solo comprueba; no escribe.")
    args = parser.parse_args()

    contracts = {
        OPENAPI_PATH: render(build_openapi_schema()),
        PLATFORM_OPENAPI_PATH: render(platform_openapi()),
    }
    if args.check:
        outdated = [
            path
            for path, rendered in contracts.items()
            if not path.exists() or path.read_text(encoding="utf-8") != rendered
        ]
        for path in outdated:
            print(f"{path} no coincide con la API. Ejecuta tools/export_openapi.py.")
        if not outdated:
            print("Contratos al día.")
        return 1 if outdated else 0

    OPENAPI_PATH.parent.mkdir(parents=True, exist_ok=True)
    for path, rendered in contracts.items():
        path.write_text(rendered, encoding="utf-8", newline="\n")
        print(f"Escrito {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
