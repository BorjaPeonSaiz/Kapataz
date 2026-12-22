# shellcheck shell=sh
# Funciones comunes de los scripts de deploy/. No se ejecuta: se carga con
#   . "$KAPATAZ_ROOT/deploy/lib.sh"
# después de fijar KAPATAZ_ROOT (la raíz del repositorio; en el servidor,
# /opt/kapataz).
#
# Estado del despliegue (fuera de git, en .deploy/):
#   current   etiqueta de la imagen que está en marcha
#   previous  etiqueta anterior, a la que vuelve rollback.sh
#   history   registro de despliegues y vueltas atrás

: "${KAPATAZ_ROOT:?Falta KAPATAZ_ROOT}"
KAPATAZ_STATE_DIR=${KAPATAZ_STATE_DIR:-$KAPATAZ_ROOT/.deploy}
# Tiempo máximo para que los servicios queden sanos tras «up».
KAPATAZ_WAIT_TIMEOUT=${KAPATAZ_WAIT_TIMEOUT:-180}
# El .env de producción, relativo a la raíz. Fijo a propósito: no se toma de
# la terminal, para que kapataz_compose use siempre el mismo fichero que
# comprueba kapataz_check_env (SL-02). Relativo porque env_file se resuelve
# desde el directorio del proyecto (deploy/check-compose-env.sh).
KAPATAZ_PRODUCTION_ENV_FILE=.env
# Proyecto de Compose, en producción y en local. Se pasa siempre con
# --project-name, que manda sobre COMPOSE_PROJECT_NAME (de la terminal o del
# .env) y sobre «name:» (SL2-02). Con otro nombre, «up» crearía una segunda
# pila: otro kapataz-db sobre el mismo volumen kapataz-db-data (de nombre
# fijo), un segundo «kapataz» en kronoqr-app, y kapataz_db_running no vería
# la base en marcha, así que deploy.sh se saltaría la copia.
KAPATAZ_COMPOSE_PROJECT=kapataz

# El .env del entorno local (deploy/local-up.sh y deploy/measure-reindex.sh).
KAPATAZ_LOCAL_ENV_FILE=${KAPATAZ_LOCAL_ENV_FILE:-$KAPATAZ_ROOT/.env.local}

kapataz_log() {
    printf '%s [kapataz] %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" >&2
}

kapataz_die() {
    kapataz_log "ERROR: $*"
    exit 1
}

kapataz_require() {
    for kapataz_cmd in "$@"; do
        command -v "$kapataz_cmd" >/dev/null 2>&1 \
            || kapataz_die "falta la orden «$kapataz_cmd»"
    done
}

# docker compose con el fichero de producción, el proyecto kapataz
# (KAPATAZ_COMPOSE_PROJECT) y la etiqueta que se le pase en KAPATAZ_IMAGE_TAG.
#
# El .env es siempre KAPATAZ_PRODUCTION_ENV_FILE, para interpolar
# (--env-file, que además manda sobre un COMPOSE_ENV_FILES heredado) y como
# env_file de la app (KAPATAZ_ENV_FILE, que manda sobre un valor heredado de la
# terminal o escrito en el propio .env). Es el mismo que comprueba
# kapataz_check_env.
kapataz_compose() {
    KAPATAZ_ENV_FILE=$KAPATAZ_PRODUCTION_ENV_FILE docker compose \
        --project-name "$KAPATAZ_COMPOSE_PROJECT" \
        --project-directory "$KAPATAZ_ROOT" \
        --env-file "$KAPATAZ_ROOT/$KAPATAZ_PRODUCTION_ENV_FILE" \
        --file "$KAPATAZ_ROOT/docker-compose.yml" \
        "$@"
}

# docker compose del entorno local: docker-compose.yml más
# docker-compose.local.yml, con KAPATAZ_LOCAL_ENV_FILE. Proyecto fijo, como en
# producción (KAPATAZ_COMPOSE_PROJECT, SL2-02): un COMPOSE_PROJECT_NAME en la
# terminal o en .env.local no crea una segunda pila sobre los mismos volúmenes.
kapataz_local_compose() {
    docker compose \
        --project-name "$KAPATAZ_COMPOSE_PROJECT" \
        --project-directory "$KAPATAZ_ROOT" \
        --env-file "$KAPATAZ_LOCAL_ENV_FILE" \
        --file "$KAPATAZ_ROOT/docker-compose.yml" \
        --file "$KAPATAZ_ROOT/docker-compose.local.yml" \
        "$@"
}

# kapataz_check_env <etiqueta> [<directorio de la comprobación>]
# Comprueba con check-compose-env.sh, en modo producción y con el Python de
# kapataz:<etiqueta>, que el .env de kapataz_compose y el docker-compose.yml
# del árbol de trabajo solo dan las credenciales de kapataz_owner a kapataz-db
# y kapataz-migrate (ADR-024). Sale con 0 si es así.
#
# El directorio debe tener check-compose-env.sh, check_compose_env.py y
# lib.sh; por defecto, deploy/ del árbol de trabajo. rollback.sh pasa una
# copia hecha antes del checkout: así el Compose de una etiqueta antigua se
# juzga con las reglas de hoy y no con las suyas, que pueden ser más laxas o
# no existir.
kapataz_check_env() {
    KAPATAZ_CHECK_IMAGE=kapataz:$1 KAPATAZ_IMAGE_TAG=$1 KAPATAZ_CHECK_ROOT=$KAPATAZ_ROOT \
        sh "${2:-$KAPATAZ_ROOT/deploy}/check-compose-env.sh" \
        production "$KAPATAZ_ROOT/$KAPATAZ_PRODUCTION_ENV_FILE"
}

# kapataz_check_env_snapshot <directorio>
# Copia en ese directorio la comprobación del árbol de trabajo actual, para
# usarla con kapataz_check_env después de un checkout.
kapataz_check_env_snapshot() {
    cp "$KAPATAZ_ROOT/deploy/check-compose-env.sh" \
        "$KAPATAZ_ROOT/deploy/check_compose_env.py" \
        "$KAPATAZ_ROOT/deploy/lib.sh" \
        "$1/"
}

kapataz_state_get() {
    if [ -r "$KAPATAZ_STATE_DIR/$1" ]; then
        sed -n '1p' "$KAPATAZ_STATE_DIR/$1"
    fi
}

kapataz_state_set() {
    mkdir -p "$KAPATAZ_STATE_DIR"
    printf '%s\n' "$2" >"$KAPATAZ_STATE_DIR/$1.tmp"
    mv "$KAPATAZ_STATE_DIR/$1.tmp" "$KAPATAZ_STATE_DIR/$1"
}

kapataz_history() {
    mkdir -p "$KAPATAZ_STATE_DIR"
    printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" >>"$KAPATAZ_STATE_DIR/history"
}

# Commit de git que corresponde a una etiqueta de imagen: el propio commit
# hasta la 1.0.0 (ADR-032) o la etiqueta vX.Y.Z desde entonces.
kapataz_tag_commit() {
    git -C "$KAPATAZ_ROOT" rev-parse --verify --quiet "$1^{commit}" \
        || git -C "$KAPATAZ_ROOT" rev-parse --verify --quiet "v$1^{commit}"
}

kapataz_db_running() {
    [ -n "$(KAPATAZ_IMAGE_TAG=unused kapataz_compose ps --status running --quiet kapataz-db 2>/dev/null)" ]
}

# Comprueba /api/health como lo vería el nginx de KronoQR: desde la red
# kronoqr-app, por el nombre kapataz. Exige además que ese nombre resuelva a
# un solo contenedor (ADR-014, «Prueba de red») y que la versión que informa
# /api/health sea la etiqueta desplegada (el commit hasta la 1.0.0, ADR-032).
# En producción, /openapi.json y /docs deben dar 404 (F-08): si responden, la
# app arrancó en modo local.
kapataz_check_health() {
    docker run --rm \
        --network kronoqr-app \
        --read-only --cap-drop ALL --security-opt no-new-privileges:true \
        --env "KAPATAZ_EXPECTED_VERSION=$1" \
        --entrypoint python \
        "kapataz:$1" -c '
import json, os, socket, sys, urllib.error, urllib.request
ips = {info[4][0] for info in socket.getaddrinfo("kapataz", 8000, proto=socket.IPPROTO_TCP)}
if len(ips) != 1:
    sys.exit("kapataz resuelve a %d direcciones en kronoqr-app: %s" % (len(ips), sorted(ips)))
with urllib.request.urlopen("http://kapataz:8000/api/health", timeout=5) as r:
    body = r.read().decode("utf-8", "replace")
print("health %s" % body[:500])
version = json.loads(body).get("version")
expected = os.environ["KAPATAZ_EXPECTED_VERSION"]
if version != expected:
    sys.exit("/api/health informa la versión %r y se esperaba %r" % (version, expected))
for path in ("/openapi.json", "/docs"):
    try:
        with urllib.request.urlopen("http://kapataz:8000" + path, timeout=5) as r:
            status = r.status
    except urllib.error.HTTPError as error:
        status = error.code
    if status != 404:
        sys.exit("%s responde %s y en producción debe dar 404 (¿APP_ENV?)" % (path, status))
'
}

# Pone en marcha la api, el worker y kapataz-voz con la etiqueta dada y espera
# a que estén sanos. No toca la base de datos ni ejecuta migraciones.
kapataz_activate() {
    kapataz_log "arrancando kapataz, kapataz-worker y kapataz-voz con kapataz:$1"
    KAPATAZ_IMAGE_TAG=$1 kapataz_compose up --detach --no-build \
        --wait --wait-timeout "$KAPATAZ_WAIT_TIMEOUT" \
        kapataz kapataz-worker kapataz-voz \
        && kapataz_check_health "$1"
}

# Deja el árbol de trabajo en el commit de una etiqueta, para que
# docker-compose.yml y deploy/postgres-init coincidan con la imagen.
kapataz_checkout() {
    git -C "$KAPATAZ_ROOT" -c advice.detachedHead=false checkout --quiet --detach "$1"
}
