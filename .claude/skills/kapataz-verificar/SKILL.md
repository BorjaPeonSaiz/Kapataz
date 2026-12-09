---
name: kapataz-verificar
description: Verificación completa de Kapataz antes de un commit o PR. Estáticas del backend, pytest con un PostgreSQL desechable con los roles del CI, cobertura de domain/, frontend y seguimiento del CI tras el push. Úsala al cerrar una fase, al verificar el trabajo de un agente o antes de un push.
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
  LLM_BACKEND=fake EMAIL_BACKEND=fake \
  uv run pytest -m "not llm" -q -p no:cacheprovider --cov --cov-report= 2>&1 | grep -E "passed|failed|error" | tail -3
uv run coverage report --include="src/kapataz/domain/*" | grep TOTAL   # ≥ 90 % (ADR-033)
docker stop kapataz-it-main
```

Para siempre el contenedor, aunque fallen las pruebas. Las 14 saltadas habituales son por Windows o por Tesseract.

## 4. Frontend

Con PowerShell, desde una ruta con la unidad en mayúscula. Desde `/d/...`, vitest resuelve el módulo dos veces y fallan todas las suites.

```powershell
Set-Location 'D:\Trabajo\Trabajos\Kapataz\frontend'
npm run type-check
npx eslint .
npm run test:unit
npm run build
```

`npm run lint` incluye Prettier, que en Windows falla en 9 ficheros de configuración por CRLF (trampa conocida). Cualquier otro fallo de Prettier es real.

## 5. Antes del push, si se han tocado dependencias o el Dockerfile

El job `seguridad` se detiene en el primer fallo, así que conviene probarlo todo en local. Las imágenes están fijadas en `.github/workflows/ci.yml` (`GITLEAKS_IMAGE` y `TRIVY_IMAGE`).

```bash
IMG=$(grep -m1 "GITLEAKS_IMAGE:" .github/workflows/ci.yml | awk '{print $2}')
MSYS_NO_PATHCONV=1 docker run --rm -v "D:/Trabajo/Trabajos/Kapataz:/repo" "$IMG" git /repo --redact --no-banner
IMG=$(grep -m1 "TRIVY_IMAGE:" .github/workflows/ci.yml | awk '{print $2}')
MSYS_NO_PATHCONV=1 docker run --rm -v "D:/Trabajo/Trabajos/Kapataz:/src:ro" "$IMG" fs --scanners vuln,secret,misconfig \
  --severity HIGH,CRITICAL --exit-code 1 --skip-dirs /src/backend/.venv --skip-dirs /src/frontend/node_modules \
  --no-progress --skip-version-check /src
(cd backend && uv run --frozen pip-audit --skip-editable --progress-spinner off)
```

- gitleaks revisa todas las ramas: un falso positivo se ignora por su huella en el `.gitleaksignore` de `main`.
- Una CVE de Debian en la imagen se arregla cambiando la fecha de `DEBIAN_SECURITY_REFRESH` en el `Dockerfile`.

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
- frontend: type-check, eslint, N pruebas y build.
