#!/bin/sh
# Lanza la evaluación 4.1 (docs/04) dentro de la imagen de pruebas Linux, con
# Tesseract 5.5.0, como la medición de RNF-17. Cómo se usa: README.md de esta
# carpeta. Lo ejecuta «docker run», nunca el CI: con KAPATAZ_EVAL_ANTHROPIC_API_KEY
# cuesta dinero.
#
# Del repositorio solo llegan, de solo lectura, backend/, samples/ y evals/ en
# /repo (nunca la raíz, que guarda el .env de desarrollo): el contenedor procesa
# PDF no confiables. backend/ se copia a /work para poder instalar el proyecto
# en el entorno de la imagen (el lector de PDF se lanza como subproceso y
# necesita importarlo), sin ningún .env* (tampoco tests/evals/.env.eval). Los
# resultados van a /out, que es backend/tests/evals/runs/ del anfitrión
# (ignorada por git). La clave (KAPATAZ_EVAL_ANTHROPIC_API_KEY) solo llega como
# variable de entorno: este script no la lee ni la escribe.
#
# Registro acumulado del gasto (tools/eval_spend.py): backend/runs del
# anfitrión se monta con escritura en /work/backend/runs. Aquí no se copia:
# una copia de solo lectura dejaría el gasto en el contenedor y se perdería.
# El montaje trae el registro versionado (backend/runs/gasto-evaluaciones.jsonl).
# Sin el montaje, la carpeta no existe, y sin el fichero (S6-R-01) tampoco se
# lanza: se recupera de git en el anfitrión, nunca se crea vacío.
#
# Uso:
#   evaluar.sh migrar   aplica las migraciones con DATABASE_MIGRATION_URL (kapataz_owner)
#   evaluar.sh estimar  estima el coste sin llamar a Claude (/out/estimacion.json)
#   evaluar.sh [...]    lanza la evaluación; los argumentos van a pytest (por ejemplo, -x)
set -eu

mkdir -p /work/backend
cd /repo/backend
tar --exclude=.venv --exclude=__pycache__ --exclude=.mypy_cache --exclude=.ruff_cache \
    --exclude=.pytest_cache --exclude=./tests/evals/runs --exclude=./runs --exclude='.env*' \
    -cf - . | tar -xf - -C /work/backend
ln -s /repo/samples /work/samples
ln -s /repo/evals /work/evals
cd /work/backend
uv sync --frozen --all-groups -q
case "${1:-}" in
    migrar) exec /opt/venv/bin/alembic upgrade head ;;
    estimar) exec /opt/venv/bin/python tools/estimate_eval_cost.py --json /out/estimacion.json ;;
esac
# -W default: un aviso de una dependencia no debe cortar una ejecución pagada
# (la configuración de pytest los convierte en errores).
exec /opt/venv/bin/python -m pytest tests/evals/test_extraccion_llm.py -m llm \
    -p no:cacheprovider -W default -q -rs "$@"
