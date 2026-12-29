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

Y para los embeddings (ADR-007, LLM03), en kapataz, kapataz-worker y
kapataz-tools:
- HF_HUB_OFFLINE=1, HF_HUB_DISABLE_TELEMETRY=1, TOKENIZERS_PARALLELISM=false y
  ORT_DISABLE_TELEMETRY=1: nada se descarga, y ni huggingface_hub ni
  onnxruntime envían telemetría.
- EMBEDDINGS_MODEL lo fija la imagen, que solo lleva ese modelo. Si Compose o
  el .env lo cambiaran, la app buscaría un modelo que no tiene. Solo se admite
  vacío: sin embeddings, la búsqueda va solo por texto.

Y para la voz (ADR-011, D1 y D3 de la propuesta 03 del Bloque 9), si existe
kapataz-voz (una etiqueta anterior al Bloque 9 no lo tiene):
- Solo recibe APP_ENV, DATABASE_URL, las VOICE_* y las cuatro variables sin
  red de arriba: ni el .env, ni la clave de sesión, ni la de Claude, ni la del
  SMTP. VOICE_BACKEND=whisper y VOICE_MODEL, como EMBEDDINGS_MODEL, lo fija
  la imagen.
- Su DATABASE_URL es la de su propio rol, kapataz_voice (S9-01), con la
  contraseña que tiene kapataz-db, y no lleva la de kapataz_app. La de
  kapataz_voice no llega a ningún otro servicio.
- Solo está en kapataz-internal, que no sale a internet.
- El audio: VOICE_AUDIO_DIR es la misma en kapataz y en kapataz-voz, los dos
  montan ahí el mismo volumen, nadie más lo monta y es un tmpfs.

Y para el operador (ADR-031, K28), si existe kapataz-operator (una etiqueta
anterior a la superadministración no lo tiene):
- Solo recibe DATABASE_URL, la de su propio rol, kapataz_operator, y
  SECOND_FACTOR_KEY, la misma que la api. La contraseña de kapataz_operator no
  llega a ningún otro servicio, y él no lleva la de kapataz_app.
  Esto también se exige a una etiqueta anterior, que recibe el .env entero.
- Solo está en kapataz-internal.
- Su registro de Docker es «none»: enseña la clave del segundo factor (S10-41).
- SECOND_FACTOR_KEY no llega a nadie más (S10-36).

Y para la clave de la API de Claude del espacio de trabajo de evaluación
(KAPATAZ_EVAL_ANTHROPIC_API_KEY, backend/tools/measure_agent.py): ningún
servicio la recibe, ni vacía. Solo entra con «docker compose run -e
KAPATAZ_EVAL_ANTHROPIC_API_KEY», desde la terminal de quien lanza la medida,
y eso no aparece en «docker compose config». check-compose-env.sh la busca
además en el propio .env.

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
# Contenedores de la app, con la imagen y su modelo de embeddings.
APP_SERVICES = ("kapataz", "kapataz-worker", "kapataz-tools")
OFFLINE = (
    ("HF_HUB_OFFLINE", "1"),
    ("HF_HUB_DISABLE_TELEMETRY", "1"),
    ("TOKENIZERS_PARALLELISM", "false"),
    ("ORT_DISABLE_TELEMETRY", "1"),
)
IMAGE_MODEL = "EMBEDDINGS_MODEL"
# kapataz-voz: lo único que recibe y lo que tiene que valer.
API = "kapataz"
VOICE = "kapataz-voz"
VOICE_ALLOWED = (
    "APP_ENV",
    "DATABASE_URL",
    "VOICE_BACKEND",
    "VOICE_AUDIO_DIR",
    "VOICE_MODEL_DIR",
    "VOICE_CPU_THREADS",
    *(key for key, _ in OFFLINE),
)
INTERNAL_NETWORK = "kapataz-internal"
AUDIO_DIR = "VOICE_AUDIO_DIR"
VOICE_ROLE_VAR = "KAPATAZ_VOICE_DB_PASSWORD"
APP_ROLE_VAR = "KAPATAZ_APP_DB_PASSWORD"
# kapataz-operator: lo único que recibe.
OPERATOR = "kapataz-operator"
OPERATOR_ROLE_VAR = "KAPATAZ_OPERATOR_DB_PASSWORD"
SECOND_FACTOR = "SECOND_FACTOR_KEY"
OPERATOR_ALLOWED = ("DATABASE_URL", SECOND_FACTOR)
# Clave del espacio de trabajo de evaluación: nunca en Compose ni en un .env.
EVAL_API_KEY = "KAPATAZ_EVAL_ANTHROPIC_API_KEY"


def _environment(service: object) -> dict[str, str]:
    if not isinstance(service, dict):
        return {}
    environment = service.get("environment") or {}
    if not isinstance(environment, dict):
        return {}
    return {str(key): "" if value is None else str(value) for key, value in environment.items()}


def _embedding_problems(services: dict[str, object]) -> list[str]:
    """Embeddings sin red y con el modelo de la imagen en los contenedores de la app."""
    found: list[str] = []
    for name in APP_SERVICES:
        if name not in services:
            continue
        environment = _environment(services[name])
        for key, expected in OFFLINE:
            if environment.get(key) != expected:
                found.append(f"{name}: {key} debe valer {expected} (embeddings sin red)")
        if environment.get(IMAGE_MODEL, "") != "":
            found.append(
                f"{name}: {IMAGE_MODEL} lo fija la imagen; en Compose o en el .env, solo vacío"
            )
    return found


def _mounts(service: object) -> list[dict[str, object]]:
    if not isinstance(service, dict):
        return []
    return [mount for mount in service.get("volumes") or [] if isinstance(mount, dict)]


def _audio_volume(service: object, target: str) -> str:
    """El volumen con nombre montado en ``target``, o vacío."""
    for mount in _mounts(service):
        if mount.get("type") == "volume" and mount.get("target") == target:
            return str(mount.get("source") or "")
    return ""


def _role_problems(
    services: dict[str, object], service: str, role: str, password_var: str
) -> list[str]:
    """``service`` con su propio rol, y la contraseña de ese rol solo en él y en la base."""
    db = _environment(services.get(DB))
    password = db.get(password_var, "")
    app_password = db.get(APP_ROLE_VAR, "")
    url = _environment(services[service]).get("DATABASE_URL", "")
    found: list[str] = []
    if not password:
        found.append(f"{DB}: {password_var} vacía o ausente")
    elif not url.startswith(f"postgresql+asyncpg://{role}:{password}{OWNER_URL_HOST}"):
        found.append(f"{service}: DATABASE_URL no es la del rol {role}")
    if "kapataz_app" in url.lower() or (app_password and app_password in url):
        found.append(f"{service}: DATABASE_URL lleva credenciales de kapataz_app")
    for name in sorted(services):
        if name in (DB, service):
            continue
        for key, value in sorted(_environment(services[name]).items()):
            if (key == password_var and value != "") or (password and password in value):
                found.append(f"{name}: {key} lleva la contraseña de {role}")
    return found


def _network_problems(services: dict[str, object], name: str) -> list[str]:
    """``name`` solo en la red interna, que no sale a internet."""
    service = services[name]
    networks = service.get("networks") if isinstance(service, dict) else None
    if isinstance(networks, dict) and set(networks) == {INTERNAL_NETWORK}:
        return []
    return [f"{name}: solo puede estar en {INTERNAL_NETWORK} (sin salida a internet)"]


def _operator_problems(services: dict[str, object]) -> list[str]:
    """kapataz-operator con su rol y la clave del segundo factor, que solo comparte con la api."""
    if OPERATOR not in services:
        # Una vuelta atrás: ese docker-compose.yml no la vacía, y el rol sigue en la base.
        return [
            f"{name}: recibe {OPERATOR_ROLE_VAR}; quítala del .env antes de volver a esta etiqueta"
            for name in sorted(services)
            if name != DB and _environment(services[name]).get(OPERATOR_ROLE_VAR, "")
        ]
    found = _role_problems(services, OPERATOR, "kapataz_operator", OPERATOR_ROLE_VAR)
    operator = _environment(services[OPERATOR])
    for key in sorted(operator):
        if key not in OPERATOR_ALLOWED:
            found.append(f"{OPERATOR}: recibe {key} y solo administra la plataforma (K28)")
    if operator.get(SECOND_FACTOR, "") != _environment(services.get(API)).get(SECOND_FACTOR, ""):
        found.append(f"{API} y {OPERATOR}: {SECOND_FACTOR} tiene que ser la misma en los dos")
    service = services[OPERATOR]
    logging = service.get("logging") if isinstance(service, dict) else None
    if not isinstance(logging, dict) or logging.get("driver") != "none":
        found.append(f"{OPERATOR}: logging.driver tiene que ser none (S10-41)")
    for name in sorted(services):
        if name not in (API, OPERATOR) and _environment(services[name]).get(SECOND_FACTOR, ""):
            found.append(f"{name}: recibe {SECOND_FACTOR} y no la usa (S10-36)")
    return found + _network_problems(services, OPERATOR)


def _voice_problems(config: dict[str, object], services: dict[str, object]) -> list[str]:
    """kapataz-voz sin secretos ni salida, y el audio en un tmpfs que solo comparte con la api."""
    if VOICE not in services:
        return []
    found = _role_problems(services, VOICE, "kapataz_voice", VOICE_ROLE_VAR)
    voice = _environment(services[VOICE])
    for key in sorted(voice):
        if key not in VOICE_ALLOWED:
            found.append(f"{VOICE}: recibe {key} y solo transcribe (D1)")
    for key, expected in OFFLINE:
        if voice.get(key) != expected:
            found.append(f"{VOICE}: {key} debe valer {expected} (Whisper sin red)")
    if voice.get("VOICE_BACKEND") != "whisper":
        found.append(f"{VOICE}: VOICE_BACKEND debe valer whisper")
    found += _network_problems(services, VOICE)

    directory = voice.get(AUDIO_DIR, "")
    if not directory or _environment(services.get(API)).get(AUDIO_DIR) != directory:
        found.append(f"{API} y {VOICE}: {AUDIO_DIR} tiene que ser la misma en los dos")
        return found
    volume = _audio_volume(services[VOICE], directory)
    if not volume or _audio_volume(services.get(API), directory) != volume:
        found.append(f"{API} y {VOICE}: tienen que montar el mismo volumen en {AUDIO_DIR}")
        return found
    for name in sorted(services):
        if name not in (API, VOICE) and any(
            mount.get("source") == volume for mount in _mounts(services[name])
        ):
            found.append(f"{name}: monta el volumen del audio y solo lo usan {API} y {VOICE}")
    volumes = config.get("volumes")
    definition = volumes.get(volume) if isinstance(volumes, dict) else None
    options = definition.get("driver_opts") if isinstance(definition, dict) else None
    if not isinstance(options, dict) or options.get("type") != "tmpfs":
        found.append(f"volumen {volume}: el audio solo espera en un tmpfs (D3)")
    return found


def _eval_key_problems(services: dict[str, object]) -> list[str]:
    """Ningún servicio recibe la clave de evaluación, ni vacía."""
    return [
        f"{name}: recibe {EVAL_API_KEY}; la clave de evaluación nunca va en Compose"
        " ni en un .env, solo con -e al lanzar la medida"
        for name in sorted(services)
        if EVAL_API_KEY in _environment(services[name])
    ]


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

    found += _embedding_problems(services)
    found += _voice_problems(config, services)
    found += _operator_problems(services)
    found += _eval_key_problems(services)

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
