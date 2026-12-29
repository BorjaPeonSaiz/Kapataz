#!/bin/sh
# Comprueba, sobre el modelo resuelto de Compose (docker compose config), que
# las credenciales del rol propietario de PostgreSQL (kapataz_owner, no sujeto
# a RLS; ADR-024) y las del superusuario solo llegan a kapataz-db y, la URL del
# propietario, a kapataz-migrate, que no recibe nada más. kapataz,
# kapataz-worker, kapataz-tools y cualquier otro servicio no deben recibirlas,
# ni en producción ni en local. Comprueba también que esos tres contenedores
# cargan los embeddings sin red y con el modelo que fija la imagen (ADR-007),
# que kapataz-voz solo recibe lo que necesita, se conecta con su propio rol
# (kapataz_voice, S9-01), no sale a internet y lee el audio de un tmpfs que
# solo comparte con la api (ADR-011, Bloque 9).
# Que kapataz-operator solo recibe la URL de su rol (kapataz_operator, ADR-031)
# y la clave del segundo factor, que no llega a nadie más que a la api.
# Y que la clave de evaluación (KAPATAZ_EVAL_ANTHROPIC_API_KEY) no está en el
# .env ni la recibe ningún servicio: solo entra con «run -e» al medir.
#
#   sh deploy/check-compose-env.sh                        # plantillas, los dos modos (CI)
#   sh deploy/check-compose-env.sh local .env.local       # un fichero real, modo local
#   sh deploy/check-compose-env.sh production .env        # un fichero real, modo producción
#
# Sin argumentos usa .env.local.example y .env.production.example, con
# contraseñas de prueba en una copia temporal que se borra al salir.
# Nunca imprime valores: solo el servicio y el nombre de la variable.
#
# Las reglas están en deploy/check_compose_env.py (solo biblioteca estándar).
# Lo ejecuta, por orden de preferencia:
#   KAPATAZ_CHECK_IMAGE=kapataz:<etiqueta>  el Python de esa imagen, en un
#                                          contenedor sin red ni capacidades
#                                          (así lo lanza deploy/deploy.sh: el
#                                          servidor no necesita python3 ni jq)
#   KAPATAZ_CHECK_PYTHON=<intérprete>       ese intérprete
#   python3 o python del sistema            (el CI)
#
# Las reglas y lib.sh se toman del directorio de este script, y el Compose y
# el .env, de la raíz del repositorio: la que está encima de ese directorio o
# KAPATAZ_CHECK_ROOT. rollback.sh ejecuta una copia de este script, hecha
# antes del checkout, con KAPATAZ_CHECK_ROOT=/opt/kapataz (kapataz_check_env
# en deploy/lib.sh).
#
# Necesita docker compose.

set -eu

check_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
KAPATAZ_ROOT=$(CDPATH='' cd -- "${KAPATAZ_CHECK_ROOT:-$check_dir/..}" && pwd -P)
# shellcheck source=deploy/lib.sh
. "$check_dir/lib.sh"

rules_file=$check_dir/check_compose_env.py

check_tmp_files=
cleanup() {
    for check_tmp in $check_tmp_files; do
        rm -f "$check_tmp"
    done
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

# Intérprete del sistema con Python 3.9 o posterior. En Windows, python3 puede
# ser el acceso directo a la Microsoft Store, que no ejecuta nada.
host_python() {
    for candidate in ${KAPATAZ_CHECK_PYTHON:-} python3 python; do
        if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

# Lee el JSON de docker compose config por la entrada estándar y escribe las
# infracciones. Sale con 0 si no hay ninguna.
run_rules() {
    if [ -n "${KAPATAZ_CHECK_IMAGE:-}" ]; then
        # El programa va como argumento (no tiene secretos) y el JSON, que sí
        # los tiene, por la entrada estándar: sin volúmenes ni red.
        docker run --rm --interactive --network none --read-only \
            --cap-drop ALL --security-opt no-new-privileges:true \
            --entrypoint python "$KAPATAZ_CHECK_IMAGE" -c "$(cat "$rules_file")"
    else
        "$check_python" "$rules_file"
    fi
}

# Sale con 0 si el .env $1 tiene una línea con KAPATAZ_EVAL_ANTHROPIC_API_KEY,
# con o sin valor, con «export» delante o con «:» en vez de «=» (los admite el
# parser de Compose). grep -q: nunca imprime la línea, que llevaría la clave.
eval_key_in_env_file() {
    grep -Eq '^[[:space:]]*(export[[:space:]]+)?KAPATAZ_EVAL_ANTHROPIC_API_KEY([[:space:]]*[=:]|[[:space:]]*$)' "$1"
}

# check_mode <local|production> <fichero .env, relativo a la raíz del repositorio>
# Relativo porque env_file se resuelve desde el directorio del proyecto y
# Compose en Windows no entiende rutas /d/... en KAPATAZ_ENV_FILE.
check_mode() {
    check_mode_name=$1
    check_env_file=$2
    [ -f "$KAPATAZ_ROOT/$check_env_file" ] && [ -r "$KAPATAZ_ROOT/$check_env_file" ] \
        || kapataz_die "no se puede leer $check_env_file"

    # La clave de la API de Claude del espacio de trabajo de evaluación
    # (backend/tools/measure_agent.py) no va en ningún .env: kapataz-tools lo
    # recibe entero, viviría junto a la app y la app nunca la necesita. Se
    # sigue con el resto para dar todos los errores de una vez.
    check_failed=0
    if eval_key_in_env_file "$KAPATAZ_ROOT/$check_env_file"; then
        eval_key_why="la clave de evaluación nunca va en un .env, ni en local ni en producción"
        eval_key_how="se exporta solo en la terminal de quien lanza la medida y se pasa con «docker compose run -e KAPATAZ_EVAL_ANTHROPIC_API_KEY» (backend/tools/measure_agent.py)"
        kapataz_log "ERROR: $check_mode_name: $check_env_file lleva KAPATAZ_EVAL_ANTHROPIC_API_KEY. Borra la línea: $eval_key_why; $eval_key_how"
        check_failed=1
    fi

    # El mismo proyecto que kapataz_compose y local-up.sh (SL2-02).
    set -- --project-name "$KAPATAZ_COMPOSE_PROJECT" \
        --project-directory "$KAPATAZ_ROOT" --env-file "$KAPATAZ_ROOT/$check_env_file" \
        --file "$KAPATAZ_ROOT/docker-compose.yml"
    case $check_mode_name in
        local) set -- "$@" --file "$KAPATAZ_ROOT/docker-compose.local.yml" --profile https ;;
        production) ;;
        *) kapataz_die "modo desconocido: $check_mode_name (local o production)" ;;
    esac
    set -- "$@" --profile tools

    # Las variables del entorno mandan sobre --env-file: así env_file apunta
    # al mismo fichero que se comprueba, como en el servidor y en local.
    check_config=$(KAPATAZ_ENV_FILE=$check_env_file \
        KAPATAZ_IMAGE_TAG=${KAPATAZ_IMAGE_TAG:-check} \
        docker compose "$@" config --format json) \
        || kapataz_die "$check_mode_name: docker compose config ha fallado"

    if check_errors=$(printf '%s\n' "$check_config" | run_rules); then
        [ "$check_failed" -eq 0 ] || return 1
        kapataz_log "$check_mode_name: kapataz_owner solo llega a kapataz-db y kapataz-migrate, los embeddings van sin red, kapataz-voz va con kapataz_voice, no recibe secretos ni sale a internet, kapataz-operator va con kapataz_operator, el audio va en tmpfs y no hay clave de evaluación ($check_env_file)"
        return 0
    else
        check_status=$?
    fi
    if [ "$check_status" -ne 1 ] || [ -z "$check_errors" ]; then
        kapataz_die "$check_mode_name: la comprobación no ha podido ejecutarse (código $check_status)"
    fi
    printf '%s\n' "$check_errors" | while IFS= read -r check_line; do
        kapataz_log "ERROR: $check_mode_name: $check_line"
    done
    return 1
}

# Copia temporal de una plantilla, dentro del repositorio (ignorada por git y
# por .dockerignore como .env.*), con contraseñas de prueba. Deja en
# template_copy_file su ruta relativa a la raíz.
template_copy() {
    check_tmp=$(mktemp "$KAPATAZ_ROOT/.env.check.XXXXXX")
    check_tmp_files="$check_tmp_files $check_tmp"
    sed \
        -e 's/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=checksuperuser0000000000000000000/' \
        -e 's/^KAPATAZ_OWNER_DB_PASSWORD=.*/KAPATAZ_OWNER_DB_PASSWORD=checkowner00000000000000000000000/' \
        -e 's/^KAPATAZ_APP_DB_PASSWORD=.*/KAPATAZ_APP_DB_PASSWORD=checkapp0000000000000000000000000/' \
        -e 's/^KAPATAZ_VOICE_DB_PASSWORD=.*/KAPATAZ_VOICE_DB_PASSWORD=checkvoice00000000000000000000000/' \
        -e 's/^KAPATAZ_OPERATOR_DB_PASSWORD=.*/KAPATAZ_OPERATOR_DB_PASSWORD=checkoperator00000000000000000000/' \
        -e 's/^SECRET_KEY=$/SECRET_KEY=checksecret000000000000000000000000/' \
        -e 's/^PENDING_ACTION_SECRET=$/PENDING_ACTION_SECRET=checkpending0000000000000000000000/' \
        -e 's/^SECOND_FACTOR_KEY=$/SECOND_FACTOR_KEY=checkfactor00000000000000000000000/' \
        "$KAPATAZ_ROOT/$1" >"$check_tmp"
    template_copy_file=${check_tmp#"$KAPATAZ_ROOT"/}
}

# Ruta de $1 relativa a la raíz del repositorio; debe estar dentro de ella.
root_relative() {
    rel_dir=$(CDPATH='' cd -- "$(dirname -- "$1")" && pwd -P) \
        || kapataz_die "no existe el directorio de $1"
    case $rel_dir/ in
        "$KAPATAZ_ROOT"/*) ;;
        *) kapataz_die "$1 debe estar dentro de $KAPATAZ_ROOT" ;;
    esac
    rel_dir=${rel_dir#"$KAPATAZ_ROOT"}
    rel_dir=${rel_dir#/}
    printf '%s\n' "${rel_dir:+$rel_dir/}$(basename -- "$1")"
}

main() {
    kapataz_require docker
    [ -r "$rules_file" ] || kapataz_die "falta $rules_file"
    if [ -n "${KAPATAZ_CHECK_IMAGE:-}" ]; then
        docker image inspect "$KAPATAZ_CHECK_IMAGE" >/dev/null 2>&1 \
            || kapataz_die "no existe la imagen $KAPATAZ_CHECK_IMAGE"
    else
        check_python=$(host_python) \
            || kapataz_die "falta Python 3.9 o posterior; usa KAPATAZ_CHECK_PYTHON o KAPATAZ_CHECK_IMAGE=kapataz:<etiqueta>"
    fi
    case $# in
        0)
            status=0
            template_copy .env.local.example
            check_mode local "$template_copy_file" || status=1
            template_copy .env.production.example
            check_mode production "$template_copy_file" || status=1
            exit "$status"
            ;;
        2)
            # root_relative termina con kapataz_die dentro de $(...): hay que
            # salir aquí también, o check_mode recibiría una ruta vacía.
            env_relative=$(root_relative "$2") || exit 1
            check_mode "$1" "$env_relative"
            ;;
        *)
            kapataz_die "uso: sh deploy/check-compose-env.sh [local|production <fichero .env>]"
            ;;
    esac
}

main "$@"
