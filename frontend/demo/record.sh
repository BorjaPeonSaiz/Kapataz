#!/bin/sh
# Graba y monta el vídeo de la demo (docs/portafolio/guion-demo.md). Desde Git Bash, con Docker:
#
#   sh frontend/demo/record.sh       # todos los capítulos y el vídeo entero
#   sh frontend/demo/record.sh 5     # solo el capítulo 5; los anteriores, deprisa y sin grabar
#   sh frontend/demo/record.sh ensayo  # todos deprisa y sin grabar, para ver que funcionan
#   sh frontend/demo/record.sh redes   # el vídeo vertical para redes sociales
#
# La IA es simulada y no hay clave: no cuesta dinero. Usa contenedores, una red sin salida a
# internet y un volumen propios (kapataz-video-*), sin publicar puertos, y los borra al acabar.
# No toca la pila local.
set -eu

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
command -v cygpath >/dev/null && ROOT=$(cygpath -m "$ROOT")
export MSYS_NO_PATHCONV=1
OUT="$ROOT/frontend/demo/out"
CHAPTER=${1:-}
TOUR=tour.ts ASSEMBLE=assemble.py
[ "$CHAPTER" != redes ] || { CHAPTER= TOUR=social.ts ASSEMBLE=assemble_social.py; }
APP_IMAGE=kapataz-ocr-test:video
POSTGRES_IMAGE=$(sed -n 's/^ *POSTGRES_IMAGE: //p' "$ROOT/.github/workflows/ci.yml")
PLAYWRIGHT_IMAGE=$(sed -n 's/^ *PLAYWRIGHT_IMAGE: //p' "$ROOT/.github/workflows/ci.yml")

clean() {
    docker rm --force --volumes kapataz-video-app kapataz-video-db >/dev/null 2>&1 || true
    docker volume rm --force kapataz-video-work >/dev/null 2>&1 || true
    docker network rm kapataz-video-net >/dev/null 2>&1 || true
}
# Con KEEP=1 se quedan, para volver a montar sin grabar otra vez (la última orden de este script).
trap '[ -n "${KEEP:-}" ] || clean' EXIT
trap 'exit 130' INT TERM
clean

[ -n "${SKIP_BUILD:-}" ] || docker build --quiet --target ocr-test --tag "$APP_IMAGE" "$ROOT"

# Solo genera las frases que han cambiado. La primera vez descarga el modelo de voz (4,5 GB).
uv run --script "$ROOT/frontend/demo/speak.py" "$OUT/voice"

# Los tres comparten la red del primero: las direcciones son las de las pruebas. Es interna porque
# ven el repositorio entero, también un `.env.local` con claves: así nada puede salir fuera.
docker network create --internal kapataz-video-net >/dev/null
docker run --detach --name kapataz-video-db --network kapataz-video-net --env PGPORT=55442 \
    --env POSTGRES_USER=postgres --env POSTGRES_PASSWORD=postgres-ci --env POSTGRES_DB=kapataz_e2e \
    --env KAPATAZ_OWNER_DB_PASSWORD=owner-ci --env KAPATAZ_APP_DB_PASSWORD=app-ci \
    --env KAPATAZ_VOICE_DB_PASSWORD=voice-ci --env KAPATAZ_OPERATOR_DB_PASSWORD=operator-ci \
    --volume "$ROOT/deploy/postgres-init/10-roles.sh:/docker-entrypoint-initdb.d/10-roles.sh:ro" \
    "$POSTGRES_IMAGE" >/dev/null
until docker exec kapataz-video-db pg_isready --quiet --host 127.0.0.1 --username postgres; do
    sleep 1
done
docker run --detach --name kapataz-video-app --network container:kapataz-video-db \
    --tmpfs /tmp:size=1g,mode=1777 --volume "$ROOT:/repo:ro" --workdir /repo/backend \
    --entrypoint python "$APP_IMAGE" -m tests.browser.video_server >/dev/null
tries=0
until docker exec kapataz-video-app python -c \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8011/now', timeout=2)" 2>/dev/null
do
    tries=$((tries + 1))
    [ "$tries" -lt 60 ] || { docker logs --tail=60 kapataz-video-app; exit 1; }
    sleep 2
done

docker volume create kapataz-video-work >/dev/null
# La «foto» de una factura en papel que se sube desde el móvil.
docker run --rm --network none --user 0 --volume "$ROOT:/repo:ro" --volume kapataz-video-work:/video \
    --entrypoint python "$APP_IMAGE" /repo/frontend/demo/photo.py \
    /repo/samples/purchases/electricista/doc-002.pdf /video/photo.jpg
docker run --rm --init --ipc host --network container:kapataz-video-db \
    --env HOME=/tmp --env CHAPTER="$CHAPTER" --env TOUR="$TOUR" \
    --volume "$ROOT:/repo:ro" --volume kapataz-video-work:/video --workdir /repo/frontend \
    "$PLAYWRIGHT_IMAGE" sh -c \
    "cp -r demo/out/voice /video/ && npx playwright test --config demo/playwright.video.config.ts" \
    || {
        docker logs kapataz-video-app >"$OUT/app.log" 2>&1
        echo "La toma ha fallado. El registro del servidor: $OUT/app.log"
        exit 1
    }

[ "$CHAPTER" != ensayo ] || exit 0
docker run --rm --network none --user 0 --volume kapataz-video-work:/video:ro \
    --volume "$ROOT/frontend:/frontend:ro" --volume "$OUT:/out" --entrypoint python \
    "$APP_IMAGE" "/frontend/demo/$ASSEMBLE"
