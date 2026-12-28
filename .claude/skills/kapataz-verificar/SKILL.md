---
name: kapataz-verificar
description: Verificación completa de Kapataz antes de un commit o PR. Estáticas del backend, pytest con un PostgreSQL desechable con los roles del CI, cobertura de domain/, frontend, el job de seguridad del CI (gitleaks, Trivy, Semgrep y audits) y seguimiento del CI tras el push. Úsala al cerrar una fase, al verificar el trabajo de un agente o antes de un push.
---

# Verificación completa de Kapataz

Es la verificación del hilo principal: lo que se apunta en `HANDOFF.md` como «Verificación del hilo principal». Nunca lanza nada de pago (`-m llm`).

## 1. Estáticas del backend

En `backend/`, con Bash:

```bash
uv run ruff check
uv run ruff format --check
uv run mypy --strict src tools
uv run mypy tests
uv run lint-imports
uv run python tools/traceability.py --check
```

`mypy src` no cubre las pruebas: el CI pasa también `mypy tests`.

## 2. PostgreSQL desechable con los roles del CI

El puerto debe quedar fuera de 55458-55657 (reservado en Windows). Docker Desktop tiene que estar arrancado: si no lo está, pídeselo a Borja.

```bash
cd "d:/Trabajo/Trabajos/Kapataz"
MSYS_NO_PATHCONV=1 docker run -d --rm --name kapataz-it-main -p 127.0.0.1:55440:5432 \
  -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=postgres-ci -e POSTGRES_DB=kapataz_test \
  -e KAPATAZ_OWNER_DB_PASSWORD=owner-ci -e KAPATAZ_APP_DB_PASSWORD=app-ci \
  -e KAPATAZ_VOICE_DB_PASSWORD=voice-ci -e KAPATAZ_OPERATOR_DB_PASSWORD=operator-ci \
  -v "D:/Trabajo/Trabajos/Kapataz/deploy/postgres-init/10-roles.sh:/docker-entrypoint-initdb.d/10-roles.sh:ro" \
  pgvector/pgvector:pg16
# Hay que esperar al segundo «ready to accept connections»: el primero es el del servidor temporal de initdb.
for i in $(seq 1 40); do docker logs kapataz-it-main 2>&1 | grep -c "ready to accept connections" | grep -q 2 && break; sleep 2; done
```

## 3. pytest con cobertura

Tarda unos 10 minutos: lánzalo en segundo plano.

```bash
cd backend && TEST_DATABASE_URL=postgresql+asyncpg://kapataz_app:app-ci@127.0.0.1:55440/kapataz_test \
  TEST_DATABASE_MIGRATION_URL=postgresql+asyncpg://kapataz_owner:owner-ci@127.0.0.1:55440/kapataz_test \
  TEST_DATABASE_VOICE_URL=postgresql+asyncpg://kapataz_voice:voice-ci@127.0.0.1:55440/kapataz_test \
  TEST_DATABASE_OPERATOR_URL=postgresql+asyncpg://kapataz_operator:operator-ci@127.0.0.1:55440/kapataz_test \
  LLM_BACKEND=fake EMAIL_BACKEND=fake \
  uv run pytest -m "not llm" -q -p no:cacheprovider --cov --cov-report= 2>&1 | grep -E "passed|failed|error" | tail -3
uv run coverage report --include="src/kapataz/domain/*" | grep TOTAL   # ≥ 90 % (ADR-033)
docker stop kapataz-it-main
```

Para siempre el contenedor, aunque fallen las pruebas. Las 14 saltadas habituales son por Windows o por Tesseract. Sin `TEST_DATABASE_URL`, las de integración se saltan con su motivo: más de 700 saltadas quiere decir que no han llegado a la base.

## 4. Frontend

Con PowerShell, desde una ruta con la unidad en mayúscula. Desde `/d/...`, vitest resuelve el módulo dos veces y fallan todas las suites.

```powershell
Set-Location 'D:\Trabajo\Trabajos\Kapataz\frontend'
npm run type-check
npx eslint --max-warnings 0 .
npx prettier --check --end-of-line auto .
npm run test:unit
npm run build
```

Después del build, las pruebas de navegador (Playwright), que sirven ese build con su propio PostgreSQL. Tardan menos de un minuto. La primera vez, `npx playwright install --only-shell chromium`.

```bash
cd "d:/Trabajo/Trabajos/Kapataz"
MSYS_NO_PATHCONV=1 docker run -d --rm --name kapataz-e2e -p 127.0.0.1:55442:5432 \
  -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=postgres-ci -e POSTGRES_DB=kapataz_e2e \
  -e KAPATAZ_OWNER_DB_PASSWORD=owner-ci -e KAPATAZ_APP_DB_PASSWORD=app-ci \
  -e KAPATAZ_VOICE_DB_PASSWORD=voice-ci -e KAPATAZ_OPERATOR_DB_PASSWORD=operator-ci \
  -v "D:/Trabajo/Trabajos/Kapataz/deploy/postgres-init/10-roles.sh:/docker-entrypoint-initdb.d/10-roles.sh:ro" \
  pgvector/pgvector:pg16
for i in $(seq 1 40); do docker logs kapataz-e2e 2>&1 | grep -c "ready to accept connections" | grep -q 2 && break; sleep 2; done
(cd frontend && npm run test:e2e)
docker stop kapataz-e2e
```

Si algo falla, la traza queda en `frontend/test-results/` y se abre con `npx playwright show-trace`.

- Al subir `@playwright/test`, sube a la vez `PLAYWRIGHT_IMAGE` en `ci.yml`: tienen que ser la misma versión.
- Para repetir en local el paso del CI (el navegador en su imagen), monta una copia de `frontend/`, porque `npm ci` sustituye `node_modules`, y usa `--output=/tmp/out`: con la salida en un volumen de Windows, las descargas fallan con `download.path: canceled`.

No uses `npm run lint` en Windows: Prettier falla por los CRLF de la copia de trabajo (`core.autocrlf=true`; en el índice y en el CI son LF). Con `--end-of-line auto`, cualquier fallo de Prettier es real. Para arreglarlo, `npx prettier --write` solo sobre los ficheros cambiados: sobre una carpeta pasa a LF ficheros que no se han tocado.

## 5. Antes de cada push: el job `seguridad`

El job `seguridad` se detiene en el primer fallo, así que un fallo tapa los de detrás: pásalo entero en local antes de cada push. Las imágenes están fijadas en `.github/workflows/ci.yml` (`GITLEAKS_IMAGE`, `TRIVY_IMAGE` y `SEMGREP_IMAGE`), y las órdenes de Semgrep son las de sus pasos: si cambian allí, cámbialas aquí.

```bash
cd "d:/Trabajo/Trabajos/Kapataz"
IMG=$(grep -m1 "GITLEAKS_IMAGE:" .github/workflows/ci.yml | awk '{print $2}')
MSYS_NO_PATHCONV=1 docker run --rm -v "D:/Trabajo/Trabajos/Kapataz:/repo" "$IMG" git /repo --redact --no-banner
# Trivy, sobre una copia de lo versionado y lo nuevo sin ignorar (lo que ve el CI).
# Sobre la carpeta de trabajo montada desde Windows agota el tiempo; así tarda medio minuto.
EXP=$(mktemp -d)
git ls-files -co --exclude-standard -z | tar --null -T - -cf - 2>/dev/null | tar -xf - -C "$EXP"
IMG=$(grep -m1 "TRIVY_IMAGE:" .github/workflows/ci.yml | awk '{print $2}')
MSYS_NO_PATHCONV=1 docker run --rm -v "$(cygpath -m "$EXP"):/src:ro" "$IMG" fs --scanners vuln,secret,misconfig \
  --severity HIGH,CRITICAL --exit-code 1 --no-progress --skip-version-check /src
rm -rf "$EXP"
IMG=$(grep -m1 "SEMGREP_IMAGE:" .github/workflows/ci.yml | awk '{print $2}')
# Semgrep, sobre la misma lista de ficheros, copiada dentro del contenedor: 16 s.
# Con la carpeta montada desde Windows tarda más de 10 minutos.
git ls-files -co --exclude-standard -z | tar --null -T - -cf - 2>/dev/null \
  | MSYS_NO_PATHCONV=1 docker run --rm -i --entrypoint sh "$IMG" -c '
    mkdir /tmp/src && cd /tmp/src && tar -xf - &&
    semgrep scan --metrics=off --error --severity ERROR --config .semgrep/ --config p/python \
      --config p/fastapi --config p/typescript --config p/javascript --config p/dockerfile \
      --config p/github-actions --config p/secrets --exclude backend/src/kapataz/static . &&
    semgrep scan --test --metrics=off --config .semgrep/kapataz.yml .semgrep/kapataz.py'
(cd backend && uv run --frozen pip-audit --skip-editable --progress-spinner off --ignore-vuln CVE-2026-137940)
(cd backend && uv run --frozen bandit -c pyproject.toml -r src --severity-level high)
(cd frontend && npm audit --audit-level=high)
```

- Semgrep marca `text()` de SQLAlchemy con SQL armado aunque solo se interpolen constantes. Si los datos van como parámetros, `# nosemgrep` al final de la línea que solo tiene el `text(...)`, con la justificación encima. Sin id: con él, la línea pasa de 100 columnas, y en línea propia ruff lo toma por código comentado (ERA001).
- pip-audit ignora CVE-2026-137940 de Pillow hasta que salga la corrección (`docs/pendientes.md`). npm audit solo falla con severidad alta; las 5 moderadas de las herramientas de desarrollo son conocidas.
- gitleaks revisa todas las ramas: un falso positivo en una rama de trabajo bloquea cualquier PR hasta que su huella esté en el `.gitleaksignore` de `main`.
- Trivy del job `imagen` puede fallar sin cambios nuestros cuando Debian publica un parche, porque la capa de paquetes sale de la caché. Se arregla cambiando la fecha de `DEBIAN_SECURITY_REFRESH` en el `Dockerfile`. Por eso, mira también el CI de `main` después de cada integración.

## 6. Tras el push

Solo con autorización de Borja.

```bash
sleep 30; id=$(gh run list --branch "$(git branch --show-current)" --limit 1 --json databaseId --jq '.[0].databaseId')
gh run watch "$id" --exit-status --interval 30 >/dev/null 2>&1
gh run view "$id" --json headSha,conclusion,jobs --jq '{headSha, conclusion, jobs:[.jobs[]|{name,conclusion}]}'
```

Lánzalo en segundo plano. Si falla, `gh run view "$id" --log-failed`; nunca saques en la respuesta el valor de un secreto que muestre gitleaks.

## 7. Al aceptar el trabajo de un agente

Si un agente no ha comprobado que sus pruebas nuevas fallan sin el arreglo, hazlo tú:

1. guarda una copia del fichero arreglado;
2. `git checkout HEAD -- <fichero>`;
3. ejecuta solo esas pruebas, que tienen que fallar;
4. restaura la copia.

## Informe

Resume el resultado en el formato de `HANDOFF.md`:

- backend: estáticas en verde; N pruebas con PostgreSQL (14 saltadas por Windows o Tesseract) y cobertura de `domain/` del X %;
- frontend: type-check, eslint, N pruebas, build y N pruebas de navegador.
