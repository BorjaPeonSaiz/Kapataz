"""Comprobación de deploy/check-compose-env.sh sobre el modelo resuelto de Compose.

Lee de la entrada estándar la salida de «docker compose config --format json»
y escribe una línea por cada infracción, sin ningún valor: solo el servicio y
el nombre de la variable. Sale con 1 si hay alguna, 0 si no y 2 si la entrada
no es válida.

Reglas (ADR-024):
- kapataz-db tiene las contraseñas de kapataz_owner y del superusuario.
- kapataz-migrate existe y su DATABASE_MIGRATION_URL es la del propietario.
  No recibe nada más: ni el .env de la app ni credenciales del superusuario.
- Ningún otro servicio (kapataz, kapataz-worker, kapataz-tools, el proxy
  local...) lleva credenciales del propietario ni del superusuario.

Solo biblioteca estándar y Python 3.9 o posterior: corre en el CI con el
python3 del sistema y en el servidor dentro de la imagen de Kapataz
(KAPATAZ_CHECK_IMAGE), sin instalar nada.
"""

import json
import sys

DB = "kapataz-db"
MIGRATE = "kapataz-migrate"
OWNER_ROLE = "kapataz_owner"
OWNER_URL_PREFIX = "postgresql+asyncpg://kapataz_owner:"
OWNER_URL_HOST = "@kapataz-db:"
MIGRATION_URL = "DATABASE_MIGRATION_URL"
# Solo pueden tener valor en kapataz-db (y la URL, en kapataz-migrate).
PRIVILEGED_KEYS = (MIGRATION_URL, "KAPATAZ_OWNER_DB_PASSWORD", "POSTGRES_PASSWORD")


def _environment(service: object) -> dict[str, str]:
    if not isinstance(service, dict):
        return {}
    environment = service.get("environment") or {}
    if not isinstance(environment, dict):
        return {}
    return {str(key): "" if value is None else str(value) for key, value in environment.items()}


def problems(config: dict[str, object]) -> list[str]:
    """Infracciones del modelo resuelto; nunca incluyen un valor."""
    raw_services = config.get("services")
    services: dict[str, object] = raw_services if isinstance(raw_services, dict) else {}
    db = _environment(services.get(DB))
    owner = db.get("KAPATAZ_OWNER_DB_PASSWORD", "")
    superuser = db.get("POSTGRES_PASSWORD", "")
    found: list[str] = []
    if not owner:
        found.append(f"{DB}: KAPATAZ_OWNER_DB_PASSWORD vacía o ausente")
    if not superuser:
        found.append(f"{DB}: POSTGRES_PASSWORD vacía o ausente")

    def leaks_owner(value: str) -> bool:
        return OWNER_ROLE in value.lower() or bool(owner and owner in value)

    def leaks_superuser(value: str) -> bool:
        return bool(superuser and superuser in value)

    for name in sorted(services):
        if name in (DB, MIGRATE):
            continue
        for key, value in sorted(_environment(services[name]).items()):
            privileged = key in PRIVILEGED_KEYS and value != ""
            if privileged or leaks_owner(value) or leaks_superuser(value):
                found.append(f"{name}: {key} lleva credenciales del propietario o del superusuario")

    if MIGRATE not in services:
        found.append(f"falta el servicio {MIGRATE}")
        return found
    migrate = _environment(services[MIGRATE])
    if not (
        owner
        and migrate.get(MIGRATION_URL, "").startswith(OWNER_URL_PREFIX + owner + OWNER_URL_HOST)
    ):
        found.append(f"{MIGRATE}: {MIGRATION_URL} no es la URL del propietario")
    for key, value in sorted(migrate.items()):
        if key == MIGRATION_URL or value == "":
            continue
        if key == "POSTGRES_PASSWORD" or leaks_superuser(value):
            found.append(f"{MIGRATE}: {key} lleva credenciales del superusuario")
        else:
            found.append(f"{MIGRATE}: recibe {key} y solo necesita {MIGRATION_URL}")
    return found


def main() -> int:
    try:
        config = json.load(sys.stdin)
    except ValueError:
        config = None
    if not isinstance(config, dict):
        sys.stderr.write("la entrada no es el JSON de docker compose config\n")
        return 2
    found = problems(config)
    for line in found:
        sys.stdout.write(line + "\n")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
