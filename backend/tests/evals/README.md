# Evaluación de extracción y clasificación con Claude real

Guía para lanzar la evaluación 4.1 de `docs/04-evaluacion-ia.md` (con el barrido de `effort` de §4.5). **Cuesta dinero:** nunca va en el CI (ADR-008) y no se lanza sin un coste estimado y aprobado por Borja (§3.7). El contenido de `samples/` y `evals/` es dato de prueba no confiable.

| Fichero | Qué es |
|---|---|
| `test_extraccion_llm.py` | La evaluación (`pytest -m llm`). Lee la configuración del entorno y se salta si falta algo |
| `extraction_eval.py` | Puntuación, métricas, estabilidad, coste y registro (§4.1, §3.8 y §5). Sin red |
| `recording_llm.py` | `RecordingLlm` y `ReplayingLlm`: graban cada llamada y la reproducen sin pagar |
| `identity_pseudonymizer.py` | Variante sin seudónimos. Solo existe aquí |
| `evaluar.sh` | Lanza todo dentro de la imagen de pruebas Linux (Tesseract 5.5.0) |
| `test_extraction_eval.py`, `test_recording_llm.py` | Pruebas del arnés que sí corren en el CI |
| `runs/` | Resultados y grabaciones. Git la ignora |

Todo se ejecuta dentro de la imagen local `kapataz-pruebas-linux:bloque4b`, la misma de la medición de RNF-17 (`docs/04` §7.1): trae Tesseract con `spa`, y en Windows no lo tenemos. Las órdenes son de PowerShell y se lanzan **desde la raíz del repositorio**.

## Reconstruir la imagen de pruebas

La imagen no tenía receta en el repositorio: se hizo a mano el 23/11/2026 (`bloque4`) y el 24/11/2026 se le añadieron los grupos de desarrollo con `docker commit` (`bloque4b`). Esta receta sale de su `docker history` y da lo mismo: la base y `uv` del `Dockerfile` del proyecto (mismos digest), Tesseract `5.5.0-1+b1` con `spa` `1:4.1.0-2` y la huella de `spa.traineddata` que comprueba `tests/security/test_llm03_huella_modelos_locales.py`, y las dependencias de `uv.lock` con todos los grupos en `/opt/venv`. Las dependencias son las de `uv.lock` del día en que se construye; `evaluar.sh` las vuelve a sincronizar con `uv sync --frozen` en cada ejecución.

```powershell
@'
FROM ghcr.io/astral-sh/uv:0.11.21@sha256:ff07b86af50d4d9391d9daf4ff89ce427bc544f9aae87057e69a1cc0aa369946 AS uv
FROM python:3.12-slim-trixie@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
       tesseract-ocr=5.5.0-1+b1 libtesseract5=5.5.0-1+b1 tesseract-ocr-spa=1:4.1.0-2 \
    && echo "6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464  /usr/share/tesseract-ocr/5/tessdata/spa.traineddata" \
       | sha256sum --check --strict - \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 PYTHONDONTWRITEBYTECODE=1
WORKDIR /deps
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --all-groups
'@ | docker build -t kapataz-pruebas-linux:bloque4b -f - backend

docker run --rm --entrypoint sh kapataz-pruebas-linux:bloque4b -c "tesseract --version | head -1; uv --version"
# tesseract 5.5.0 · uv 0.11.21
```

Si cambian las versiones de Tesseract o el digest de la base en el `Dockerfile` del proyecto, se cambian aquí también, para que el OCR de la evaluación sea el de producción.

## 0. Antes de gastar

1. Confirma los cambios del arnés: con cambios sin confirmar, la evaluación falla antes de llamar a Claude (§5).
2. Define qué ve el contenedor. Procesa PDF no confiables, así que solo recibe `backend\`, `samples\` y `evals\`, de solo lectura, y nunca la raíz del repositorio (donde está el `.env.local` de desarrollo). Si existe `backend\tests\evals\.env.eval` (§3), en su lugar ve un fichero vacío; `evaluar.sh`, además, no copia ningún `.env*` a `/work`. Tampoco copia `backend\runs`: `Invoke-Evaluacion` (§4) la monta con escritura en `/work/backend/runs` para el registro de gasto, que llega así con el fichero versionado. Sin el montaje, o sin el fichero, la ejecución de pago no se lanza.

   ```powershell
   function Get-EvalMounts {
     $mounts = @(
       '-v', "${PWD}\backend:/repo/backend:ro",
       '-v', "${PWD}\samples:/repo/samples:ro",
       '-v', "${PWD}\evals:/repo/evals:ro"
     )
     if (Test-Path backend\tests\evals\.env.eval) {
       $empty = New-TemporaryFile
       $mounts += '-v', "$($empty.FullName):/repo/backend/tests/evals/.env.eval:ro"
     }
     $mounts
   }
   ```

3. Estima el coste. No llama a Claude y tarda unos 2 minutos:

   ```powershell
   New-Item -ItemType Directory -Force backend\tests\evals\runs | Out-Null
   $mounts = Get-EvalMounts
   docker run --rm @mounts -v "${PWD}\backend\tests\evals\runs:/out" `
     --entrypoint sh kapataz-pruebas-linux:bloque4b /repo/backend/tests/evals/evaluar.sh estimar
   ```

4. Borja aprueba la cifra. La fecha de la aprobación va en `KAPATAZ_EVAL_APPROVED`.
5. **Registro acumulado del gasto** (S6-01, `tools/eval_spend.py`, el mismo de `tools/measure_agent.py`). Antes de nada, la evaluación lee `backend/runs/gasto-evaluaciones.jsonl` y falla sin llamar a Claude si lo ya gastado en el Bloque 4 más `KAPATAZ_EVAL_MAX_USD` pasa del presupuesto aprobado del bloque (`extraction_eval.BLOCK_BUDGET_USD`, 86,92 $: opción A con el margen del 30 %, Borja, 29/11/2026), si lo ya gastado en todo el registro más `KAPATAZ_EVAL_MAX_USD` pasa del tope duro común con el Bloque 6 (`eval_spend.HARD_CAP_USD`, 70 $), o si el registro falta, no se puede leer o su carpeta no existe. Si falta, se recupera del historial de git (`git restore --source=HEAD -- backend/runs/gasto-evaluaciones.jsonl`), nunca se crea vacío: lo ya gastado volvería a contar 0 (S6-R-01). Antes de la primera llamada apunta `KAPATAZ_EVAL_MAX_USD` como reserva (la prueba corta, con `KAPATAZ_EVAL_LIMIT`, como piloto), después el coste sin redondear de cada documento y al final el total. Si no puede escribir, no empieza ningún documento más y falla. Una ejecución sin su apunte final cuenta su reserva entera hasta que se apunta el gasto real de la consola con `uv run python tools/measure_agent.py cerrar-ejecucion --ejecucion <id> --gastado-usd <importe> --aprobado "<quién, fecha>"`; el `<id>` está en `registro.coste.registro_de_gasto` del JSON y en `uv run python tools/measure_agent.py gasto`. El registro se versiona (vacío desde el 09/12/2026) y `.gitattributes` lo une con `merge=union`: tras cada sesión de pago se hace su commit. `git_state` y `KAPATAZ_EVAL_GIT_DIRTY` no lo cuentan como cambio sin confirmar. Las reproducciones (§6) y las combinaciones no lo tocan.

   Con el tope duro de 70 $, el plan de §5 no cabe entero: tras los pasos 0 a 3 van unos 35,5 $ (cifras centrales) y el paso 4 reserva 46 $. Hay que decidirlo con Borja antes de la campaña (`docs/pruebas_IA_coste/README.md`, «Coste»).
6. Obligatorio: la clave de un espacio de trabajo de Anthropic **solo para evaluaciones**, en `KAPATAZ_EVAL_ANTHROPIC_API_KEY` (§3), con un límite de gasto en la consola igual al tope duro. Es la segunda barrera, además de `KAPATAZ_EVAL_MAX_USD` y del registro, y la única para lo que el tope no ve: las peticiones que el SDK reintenta por su cuenta (408, 409, 429 y 5xx) no llegan con `usage`, así que si alguna se llegó a cobrar no suma. Una llamada de un modelo sin precio en `PRICES`, en cambio, agota el tope (fallo cerrado) y queda en `coste.llamadas_sin_precio` del registro.

## 1. Base de datos de evaluación desechable

Va en un contenedor y en una red propios. Nunca uses la de desarrollo, que tiene la cuenta de Borja: el arnés rechaza una base de datos sin «eval» en el nombre. No publica puertos y guarda los datos en memoria, así que `docker stop` lo borra todo.

```powershell
docker network create evaluacion-kapataz
$super = [guid]::NewGuid().ToString('N'); $owner = [guid]::NewGuid().ToString('N'); $app = [guid]::NewGuid().ToString('N'); $voice = [guid]::NewGuid().ToString('N'); $operator = [guid]::NewGuid().ToString('N')
docker run -d --rm --name evaluacion-kapataz-pg --network evaluacion-kapataz `
  -e POSTGRES_PASSWORD=$super -e POSTGRES_DB=kapataz_eval `
  -e KAPATAZ_OWNER_DB_PASSWORD=$owner -e KAPATAZ_APP_DB_PASSWORD=$app -e KAPATAZ_VOICE_DB_PASSWORD=$voice -e KAPATAZ_OPERATOR_DB_PASSWORD=$operator `
  -v "${PWD}\deploy\postgres-init:/docker-entrypoint-initdb.d:ro" --tmpfs /var/lib/postgresql/data `
  pgvector/pgvector:pg16@sha256:0dd3149a06e4579a0d70d8fef9945636cd514005e7237deb27f9b67886f8dc4f
do { Start-Sleep 1 } until (docker logs evaluacion-kapataz-pg 2>&1 | Select-String -Quiet 'init process complete')
Start-Sleep 2

# Migraciones con el rol propietario (kapataz_owner)
$env:DATABASE_MIGRATION_URL = "postgresql+asyncpg://kapataz_owner:$owner@evaluacion-kapataz-pg:5432/kapataz_eval"
$mounts = Get-EvalMounts
docker run --rm --network evaluacion-kapataz -e DATABASE_MIGRATION_URL @mounts `
  --entrypoint sh kapataz-pruebas-linux:bloque4b /repo/backend/tests/evals/evaluar.sh migrar
Remove-Item Env:DATABASE_MIGRATION_URL
```

## 2. Modelo y `effort` en `platform_settings`

Lo hace Borja como superadministrador, con el rol propietario, igual que en desarrollo hasta el Bloque 10. El rol de la app solo puede leer la tabla. El arnés no escribe nada: lee los valores y falla sin llamar a Claude si el `effort` no es el de `KAPATAZ_EVAL_EFFORT`.

```powershell
function Set-EvalEffort([string]$effort) {
  docker exec evaluacion-kapataz-pg psql -U kapataz_owner -d kapataz_eval -v ON_ERROR_STOP=1 -c `
    "UPDATE platform_settings SET claude_model = 'claude-opus-5-6', effort_classification = '$effort', effort_extraction = '$effort', updated_at = now() WHERE id = 1"
  $env:KAPATAZ_EVAL_EFFORT = $effort
}
```

## 3. La clave de la API

Es la del espacio de trabajo de evaluación y va en `KAPATAZ_EVAL_ANTHROPIC_API_KEY`, la misma variable que `measure_agent`. Si coincide con `ANTHROPIC_API_KEY` (la de la app), la evaluación se niega. La clave no va en el chat, ni en una orden escrita, ni en ningún fichero del repositorio, ni en el historial de la terminal. Se pega cuando la terminal la pide sin mostrarla, y solo vive en la variable de entorno de esa sesión.

- **Camino principal: solo en la variable de la terminal, sin escribirla en ningún fichero.**

  En PowerShell (la terminal de esta guía):

  ```powershell
  # Windows PowerShell 5.1 (la que trae Windows) y posteriores:
  $s = Read-Host "Clave de la API de evaluación" -AsSecureString
  $env:KAPATAZ_EVAL_ANTHROPIC_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)); Remove-Variable s
  # En PowerShell 7.1 o posterior basta con:
  # $env:KAPATAZ_EVAL_ANTHROPIC_API_KEY = Read-Host "Clave de la API de evaluación" -MaskInput
  ```

  En Git Bash, `read -rs` la lee sin mostrarla; después se abre PowerShell desde esa misma terminal, que hereda la variable, y se sigue la guía en ella (las órdenes de `docker` de esta guía son de PowerShell; en Git Bash convertiría las rutas de `-v`):

  ```bash
  read -rs -p "Clave de la API de evaluación: " KAPATAZ_EVAL_ANTHROPIC_API_KEY && export KAPATAZ_EVAL_ANTHROPIC_API_KEY && echo
  powershell        # o «pwsh» si tienes PowerShell 7
  ```

  El historial guarda la orden, no lo que se teclea en `Read-Host` o en `read`. Al terminar, cierra la terminal o borra la variable (`Remove-Item Env:KAPATAZ_EVAL_ANTHROPIC_API_KEY` en PowerShell, `unset KAPATAZ_EVAL_ANTHROPIC_API_KEY` en Git Bash).

- **Alternativa: un fichero fuera de git.** Guárdala en `backend\tests\evals\.env.eval` como `KAPATAZ_EVAL_ANTHROPIC_API_KEY=...`, en una sola línea, con un editor (nunca con `echo` en la terminal, que la dejaría en el historial). Comprueba que git lo ignora con `git check-ignore -v backend/tests/evals/.env.eval`, que tiene que citar la regla de `backend/tests/evals/.gitignore`. Después cárgala en la sesión:

  ```powershell
  Get-Content backend\tests\evals\.env.eval | ForEach-Object { $n, $v = $_ -split '=', 2; Set-Item "Env:$n" $v }
  ```

  El contenedor no ve el fichero: `Get-EvalMounts` (§0) pone uno vacío en su lugar. Bórralo cuando acabe la evaluación.

`docker run -e KAPATAZ_EVAL_ANTHROPIC_API_KEY` pasa la variable por su nombre, así que el valor no aparece en la orden. El arnés solo la entrega a `ClaudeStructuredLlm` (como `SecretStr`) y nunca la escribe. No lances pytest con `--showlocals`.

**Riesgo local aceptado:** mientras el contenedor corre, `docker inspect` (y cualquiera con acceso a Docker en el portátil) muestra la variable en claro, y también la ve cualquier proceso del contenedor. Es la misma máquina y la misma persona que tiene la clave; se acepta, y por eso se recomienda la clave de un espacio de trabajo solo para evaluaciones con su límite de gasto (§0) y borrarla de la consola al terminar.

## 4. Variables comunes

```powershell
$env:KAPATAZ_EVAL_DATABASE_URL = "postgresql+asyncpg://kapataz_app:$app@evaluacion-kapataz-pg:5432/kapataz_eval"
$env:KAPATAZ_EVAL_APPROVED = "AAAA-MM-DD"        # fecha de la aprobación de Borja
$env:KAPATAZ_EVAL_ESTIMATE_USD = "87"            # la estimación aprobada, para el registro
# Dentro del contenedor no hay git: el commit y los cambios se toman de aquí (§5)
$env:KAPATAZ_EVAL_GIT_COMMIT = git rev-parse HEAD
$env:KAPATAZ_EVAL_GIT_BRANCH = git rev-parse --abbrev-ref HEAD
# El registro de gasto (§0) cambia con cada ejecución de pago y no cuenta como cambio
$env:KAPATAZ_EVAL_GIT_DIRTY = (git status --porcelain -- . ':(top,exclude)backend/runs/gasto-evaluaciones.jsonl' | Measure-Object -Line).Lines
New-Item -ItemType Directory -Force backend\runs | Out-Null

function Clear-EvalOptions {
  'KAPATAZ_EVAL_LIMIT', 'KAPATAZ_EVAL_FIRST_REPETITION', 'KAPATAZ_EVAL_VARIANT', 'KAPATAZ_EVAL_REPLAY', 'KAPATAZ_EVAL_COMBINE' |
    ForEach-Object { Remove-Item "Env:$_" -ErrorAction SilentlyContinue }
}
function Invoke-Evaluacion {
  $mounts = Get-EvalMounts
  docker run --rm --network evaluacion-kapataz `
    -e KAPATAZ_EVAL_ANTHROPIC_API_KEY -e KAPATAZ_EVAL_DATABASE_URL -e KAPATAZ_EVAL_APPROVED -e KAPATAZ_EVAL_EFFORT `
    -e KAPATAZ_EVAL_MAX_USD -e KAPATAZ_EVAL_ESTIMATE_USD -e KAPATAZ_EVAL_OUTPUT -e KAPATAZ_EVAL_REPETITIONS `
    -e KAPATAZ_EVAL_FIRST_REPETITION -e KAPATAZ_EVAL_VARIANT -e KAPATAZ_EVAL_LIMIT `
    -e KAPATAZ_EVAL_REPLAY -e KAPATAZ_EVAL_COMBINE `
    -e KAPATAZ_EVAL_GIT_COMMIT -e KAPATAZ_EVAL_GIT_BRANCH -e KAPATAZ_EVAL_GIT_DIRTY `
    @mounts -v "${PWD}\backend\tests\evals\runs:/out" -v "${PWD}\backend\runs:/work/backend/runs" `
    --entrypoint sh kapataz-pruebas-linux:bloque4b /repo/backend/tests/evals/evaluar.sh @args
}
```

`KAPATAZ_EVAL_MAX_USD` es el tope de cada ejecución y lo que reserva en el registro de gasto (§0). Al alcanzarlo, no empieza ningún documento más y la ejecución queda como parcial. Los topes de abajo son la estimación pesimista por pasada.

## 5. Barrido de `effort` y confirmación (opción A)

Cada paso deja `backend\tests\evals\runs\<nombre>.json` (registro de §5, métricas de cada repetición, resumen con estabilidad y veredicto, y detalle por documento sin datos personales) y `<nombre>.repN.calls.jsonl` (lo que se envió a Claude, seudonimizado, y lo que respondió).

```powershell
# Paso 0: prueba corta, 5 documentos (≈0,35 $). Compara los tokens reales
# (metricas.coste.por_ruta) con la estimación antes de seguir.
Clear-EvalOptions; Set-EvalEffort medium
$env:KAPATAZ_EVAL_LIMIT = "5"; $env:KAPATAZ_EVAL_REPETITIONS = "1"; $env:KAPATAZ_EVAL_MAX_USD = "2"
$env:KAPATAZ_EVAL_OUTPUT = "/out/00-prueba-medium.json"; Invoke-Evaluacion

# Pasos 1 a 3: barrido, una repetición por nivel
Clear-EvalOptions; $env:KAPATAZ_EVAL_REPETITIONS = "1"
Set-EvalEffort low;    $env:KAPATAZ_EVAL_MAX_USD = "16"; $env:KAPATAZ_EVAL_OUTPUT = "/out/01-low.json";    Invoke-Evaluacion
Set-EvalEffort medium; $env:KAPATAZ_EVAL_MAX_USD = "23"; $env:KAPATAZ_EVAL_OUTPUT = "/out/02-medium.json"; Invoke-Evaluacion
Set-EvalEffort high;   $env:KAPATAZ_EVAL_MAX_USD = "37"; $env:KAPATAZ_EVAL_OUTPUT = "/out/03-high.json";   Invoke-Evaluacion

# Paso 4: confirmación del nivel elegido (aquí, medium): repeticiones 2 y 3
Set-EvalEffort medium; $env:KAPATAZ_EVAL_FIRST_REPETITION = "2"; $env:KAPATAZ_EVAL_REPETITIONS = "2"
$env:KAPATAZ_EVAL_MAX_USD = "46"; $env:KAPATAZ_EVAL_OUTPUT = "/out/04-medium-confirmacion.json"; Invoke-Evaluacion

# Paso 5: las tres repeticiones juntas. Estabilidad y umbrales, sin llamar a Claude
Clear-EvalOptions; $env:KAPATAZ_EVAL_COMBINE = "/out/02-medium.json,/out/04-medium-confirmacion.json"
$env:KAPATAZ_EVAL_OUTPUT = "/out/05-medium-tres-repeticiones.json"; Invoke-Evaluacion

# Paso 6: variante sin seudónimos (coste de la privacidad), una vez con el nivel elegido
Clear-EvalOptions; Set-EvalEffort medium; $env:KAPATAZ_EVAL_VARIANT = "sin_seudonimos"; $env:KAPATAZ_EVAL_REPETITIONS = "1"
$env:KAPATAZ_EVAL_MAX_USD = "23"; $env:KAPATAZ_EVAL_OUTPUT = "/out/06-medium-sin-seudonimos.json"; Invoke-Evaluacion
```

En una ejecución de una sola repetición se comprueban sus umbrales. La estabilidad solo se mide al combinar las tres (paso 5). Las ejecuciones parciales y la variante sin seudónimos se anotan, pero no cuentan para los umbrales. Con la opción B (solo `medium`) se sustituyen los pasos 1 a 5 por uno con `KAPATAZ_EVAL_REPETITIONS = "3"`.

## 6. Volver a puntuar sin gastar

Si cambia la puntuación o una ejecución se corta, las grabaciones se vuelven a puntuar con `ReplayingLlm`, sin clave, sin base de datos y sin coste. En una reproducción no se mide el tiempo.

```powershell
Clear-EvalOptions; $env:KAPATAZ_EVAL_REPLAY = "/out/02-medium.json"
$env:KAPATAZ_EVAL_OUTPUT = "/out/02-medium-repuntuada.json"; Invoke-Evaluacion
```

## 7. Al terminar

```powershell
docker stop evaluacion-kapataz-pg; docker network rm evaluacion-kapataz
Get-ChildItem Env:KAPATAZ_EVAL_* | Remove-Item   # también KAPATAZ_EVAL_ANTHROPIC_API_KEY
```

Después, el commit de `backend/runs/gasto-evaluaciones.jsonl` (§0).

Los resultados se pasan a `docs/04` (§6.1, §6.2 y la tabla de coste de §4.1, con el coste real). Los JSON y las grabaciones se quedan en `runs/`, fuera de git. Son sintéticos, pero la grabación de la variante sin seudónimos lleva los datos del generador en claro.
