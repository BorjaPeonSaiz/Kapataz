#!/bin/sh
# Mide en local el reindexado de la búsqueda con los límites del worker
# (Bloque 5, decisión 9; docs/04-evaluacion-ia.md §4.3, «Medida del
# reindexado, provisional»; docs/operacion/despliegue.md §12).
#
#   sh deploy/local-up.sh        # antes: imagen, base de datos, migraciones y demo
#   sh deploy/measure-reindex.sh -- kapataz-admin reindex --account-id <uuid>
#
# Con otro candidato del fichero de fijado (claves en el Dockerfile), cada uno
# con su imagen:
#
#   EMBEDDINGS_MODEL_KEY=<clave> KAPATAZ_IMAGE_TAG=medir-<clave> sh deploy/local-up.sh
#   KAPATAZ_IMAGE_TAG=medir-<clave> sh deploy/measure-reindex.sh -- kapataz-admin ...
#
# - Ejecuta la orden en kapataz-tools («run --rm»), que tiene los mismos
#   límites de CPU y memoria que kapataz-worker (x-kapataz-worker-resources en
#   docker-compose.yml), la misma imagen y el rol de la app (kapataz_app,
#   sujeto a RLS).
# - Dentro del contenedor, antes de empezar, lee los límites del cgroup y se
#   niega a medir si no están: una medida sin límites no vale.
# - Escribe el modelo de embeddings de la imagen, el tiempo de la orden (con
#   la carga del modelo, como en un reindexado real desde cero) y la memoria
#   máxima del contenedor (memory.peak del cgroup v2).
# - Nunca escribe la salida de la base de datos ni datos de la cuenta: solo lo
#   que escriba la propia orden.
#
# Variables opcionales:
#   KAPATAZ_LOCAL_ENV_FILE   por defecto .env.local
#   KAPATAZ_IMAGE_TAG        imagen que se mide; por defecto, la de .env.local

set -eu

KAPATAZ_ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
# shellcheck source=deploy/lib.sh
. "$KAPATAZ_ROOT/deploy/lib.sh"

usage() {
    cat <<'EOF'
Uso: sh deploy/measure-reindex.sh -- <orden de reindexado y sus argumentos>

Por ejemplo:
  sh deploy/measure-reindex.sh -- kapataz-admin reindex --account-id <uuid>
EOF
}

# Lo que corre dentro del contenedor, con la orden en "$@". Los límites se
# leen del cgroup v2 del propio contenedor.
# shellcheck disable=SC2016 # se expande dentro del contenedor, no aquí
measure_script='
set -eu
cgroup=/sys/fs/cgroup
cpu_max=$(cat "$cgroup/cpu.max" 2>/dev/null || echo desconocido)
memory_max=$(cat "$cgroup/memory.max" 2>/dev/null || echo desconocido)
echo "modelo de embeddings: ${EMBEDDINGS_MODEL:-desconocido}"
echo "límites del contenedor: cpu.max=$cpu_max memory.max=$memory_max"
case "$cpu_max $memory_max" in
    *max* | *desconocido*)
        echo "el contenedor no tiene los límites del worker; no se mide" >&2
        exit 3
        ;;
esac
start=$(date +%s%N)
"$@"
end=$(date +%s%N)
echo "tiempo de la orden: $(((end - start) / 1000000)) ms"
echo "memoria máxima del contenedor: $(cat "$cgroup/memory.peak" 2>/dev/null || echo desconocida) bytes"
'

main() {
    case ${1:-} in
        -h | --help)
            usage
            exit 0
            ;;
        --) shift ;;
        *)
            usage >&2
            kapataz_die "falta «--» antes de la orden"
            ;;
    esac
    [ "$#" -gt 0 ] || {
        usage >&2
        kapataz_die "falta la orden de reindexado"
    }

    kapataz_require docker
    [ -r "$KAPATAZ_LOCAL_ENV_FILE" ] \
        || kapataz_die "falta $KAPATAZ_LOCAL_ENV_FILE: cp .env.local.example .env.local y sh deploy/local-up.sh"

    # Se mide la imagen que hay, la de local-up.sh: si falta, «run» la
    # construiría por su cuenta, quizá con otro modelo.
    # config --images también lista la imagen de kapataz-db, de la que depende.
    images=$(kapataz_local_compose config --images kapataz-tools) \
        || kapataz_die "docker compose config ha fallado"
    image=$(printf '%s\n' "$images" | grep -m 1 '^kapataz:') \
        || kapataz_die "kapataz-tools no usa una imagen kapataz:<etiqueta>"
    docker image inspect "$image" >/dev/null 2>&1 \
        || kapataz_die "no existe la imagen $image: constrúyela antes con sh deploy/local-up.sh"

    kapataz_log "midiendo el reindexado con $image en kapataz-tools, con los límites del worker"
    # --no-tty: la salida es la misma en Git Bash y en Linux.
    kapataz_local_compose --profile tools run --rm --no-tty \
        kapataz-tools sh -c "$measure_script" measure-reindex "$@"
}

main "$@"
