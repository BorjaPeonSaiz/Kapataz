#!/usr/bin/env bash
# Hook Stop de Claude Code: comprobaciones rápidas del código sin commit.
#
# - Backend (ruff, formato y mypy) solo si hay cambios en su Python o su configuración;
#   frontend (type-check) solo si los hay en su TypeScript o Vue.
# - Si algo falla, sale con 2 y Claude sigue trabajando con el error delante.
#   Si ya venía de un aviso de este hook, solo avisa: así no hay bucle.
# - Si los cambios son los mismos que en la última pasada en verde, no repite nada.
#
# Comprueba con lo que ya está instalado: no sincroniza dependencias ni ejecuta
# los scripts de package.json, que la sesión puede haber cambiado (S9b-06).
#
# No sustituye a la skill kapataz-verificar (pruebas, contratos y seguridad).
set -uo pipefail

input=$(cat)
cd "${CLAUDE_PROJECT_DIR:-.}" && root=$(git rev-parse --show-toplevel) && cd "$root" || exit 0

changes() { git ls-files --modified --others --deleted --exclude-standard -- "$@"; git diff --cached --name-only -- "$@"; }

backend=$(changes 'backend/*.py' 'backend/pyproject.toml' 'backend/uv.lock')
frontend=$(changes 'frontend/*.ts' 'frontend/*.vue' 'frontend/tsconfig*.json' 'frontend/package*.json')
[ -z "$backend$frontend" ] && exit 0

fingerprint=$(
  {
    git rev-parse HEAD
    printf '%s\n%s\n' "$backend" "$frontend" | sort -u | while IFS= read -r file; do
      [ -n "$file" ] || continue
      printf '%s ' "$file"
      if [ -f "$file" ]; then git hash-object -- "$file"; else echo deleted; fi
    done
  } | git hash-object --stdin
)
passed_file="$(git rev-parse --absolute-git-dir)/kapataz-stop-checks"
[ "$(cat "$passed_file" 2>/dev/null)" = "$fingerprint" ] && exit 0

logs=$(mktemp -d) || exit 0
trap 'rm -rf "$logs"' EXIT

# run NOMBRE ORDEN...: guarda la salida solo si falla.
run() {
  local name=$1 output
  shift
  output=$("$@" 2>&1) || printf '== %s\n%s\n' "$name" "$(tail -n 40 <<<"$output")" >>"$logs/$area"
}

check_backend() {
  local area=backend
  local uv_run=(uv run --frozen --no-sync)
  cd backend || return
  run "ruff check" "${uv_run[@]}" ruff check
  run "ruff format --check" "${uv_run[@]}" ruff format --check
  run "mypy --strict src tools" "${uv_run[@]}" mypy --strict src tools
  run "mypy tests" "${uv_run[@]}" mypy tests
}

check_frontend() {
  local area=frontend
  cd frontend || return
  run "vue-tsc" node node_modules/vue-tsc/bin/vue-tsc.js --noEmit -p tsconfig.json
}

[ -n "$backend" ] && check_backend &
[ -n "$frontend" ] && check_frontend &
wait

failures=$(cat "$logs"/* 2>/dev/null)
if [ -z "$failures" ]; then
  echo "$fingerprint" >"$passed_file"
  exit 0
fi

if grep -Eq '"stop_hook_active"[[:space:]]*:[[:space:]]*true' <<<"$input"; then
  echo '{"systemMessage": "Las comprobaciones rápidas (ruff, mypy o type-check) siguen fallando."}'
  exit 0
fi
printf 'Comprobaciones rápidas en rojo. Corrígelas antes de terminar, o explica por qué no toca hacerlo ahora.\n%s\n' "$failures" >&2
exit 2
