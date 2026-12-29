# Fase 6 del Bloque 4: prepara la evaluación con Claude real y lanza la prueba corta
# (5 documentos, ≈0,35 $, tope 2 $). Guía completa: docs/pruebas_IA_coste/README.md.
#
# Se ejecuta con un punto delante, desde PowerShell, para que las funciones y variables
# se queden en la sesión y luego se pueda seguir con el barrido en la misma ventana:
#
#   . 'D:\Trabajo\Trabajos\Kapataz\docs\pruebas_IA_coste\prueba-corta.ps1'
#
# No cierres la ventana hasta terminar: la base de datos de evaluación vive en memoria,
# y su contraseña y la clave de la API solo existen en esta sesión.
#
# La clave es la del espacio de trabajo de evaluación y va en KAPATAZ_EVAL_ANTHROPIC_API_KEY.
# Cada ejecución apunta su gasto en backend\runs\gasto-evaluaciones.jsonl (registro acumulado,
# común con el Bloque 6), montado con escritura en el contenedor.

Set-Location 'D:\Trabajo\Trabajos\Kapataz'
function Assert-Ok([string]$what) { if ($LASTEXITCODE -ne 0) { throw "Ha fallado: $what. Mira la sección «Si algo falla» de la guía." } }

# --- Comprobaciones previas -------------------------------------------------------------
docker info *> $null
if ($LASTEXITCODE -ne 0) { throw 'Docker no responde. Arranca Docker Desktop, espera a que diga «running» y vuelve a lanzar el script.' }

docker image inspect kapataz-pruebas-linux:bloque4b *> $null
if ($LASTEXITCODE -ne 0) { throw 'No existe la imagen kapataz-pruebas-linux:bloque4b. Reconstrúyela con backend/tests/evals/README.md, «Reconstruir la imagen de pruebas».' }

# Sin el registro de gasto versionado no se lanza nada (S6-R-01): se recupera de git, nunca
# se crea vacío. La comprobación de cambios de abajo no lo ve, porque lo excluye.
if (-not (Test-Path -PathType Leaf backend\runs\gasto-evaluaciones.jsonl)) {
  throw 'Falta backend\runs\gasto-evaluaciones.jsonl. No lo crees a mano: pide a Claude que lo recupere del historial de git.'
}

# El registro de gasto cambia con cada ejecución y no es código: no cuenta como cambio.
$ledgerExclude = ':(top,exclude)backend/runs/gasto-evaluaciones.jsonl'
if ((git status --porcelain -- . $ledgerExclude | Measure-Object -Line).Lines -ne 0) {
  throw 'El repositorio tiene cambios sin confirmar y la evaluación los rechaza. Haz commit (o pide a Claude que lo haga) y vuelve a lanzar el script.'
}

# Restos de un intento anterior (por ejemplo, si se cerró la ventana a medias)
docker rm -f evaluacion-kapataz-pg *> $null
docker network rm evaluacion-kapataz *> $null

# --- Qué ve el contenedor: solo backend, samples y evals, de solo lectura --------------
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

# --- Base de datos de evaluación desechable (red propia, sin puertos, en memoria) -------
Write-Host '1/5 Creando la base de datos de evaluación...'
docker network create evaluacion-kapataz | Out-Null; Assert-Ok 'crear la red'
$super = [guid]::NewGuid().ToString('N'); $owner = [guid]::NewGuid().ToString('N'); $app = [guid]::NewGuid().ToString('N'); $voice = [guid]::NewGuid().ToString('N'); $operator = [guid]::NewGuid().ToString('N')
docker run -d --rm --name evaluacion-kapataz-pg --network evaluacion-kapataz `
  -e POSTGRES_PASSWORD=$super -e POSTGRES_DB=kapataz_eval `
  -e KAPATAZ_OWNER_DB_PASSWORD=$owner -e KAPATAZ_APP_DB_PASSWORD=$app -e KAPATAZ_VOICE_DB_PASSWORD=$voice -e KAPATAZ_OPERATOR_DB_PASSWORD=$operator `
  -v "${PWD}\deploy\postgres-init:/docker-entrypoint-initdb.d:ro" --tmpfs /var/lib/postgresql/data `
  pgvector/pgvector:pg16@sha256:0dd3149a06e4579a0d70d8fef9945636cd514005e7237deb27f9b67886f8dc4f | Out-Null
Assert-Ok 'arrancar PostgreSQL'
do { Start-Sleep 1 } until ((docker logs evaluacion-kapataz-pg 2>&1 | Out-String) -match 'init process complete')
Start-Sleep 2

Write-Host '2/5 Aplicando las migraciones...'
$env:DATABASE_MIGRATION_URL = "postgresql+asyncpg://kapataz_owner:$owner@evaluacion-kapataz-pg:5432/kapataz_eval"
$mounts = Get-EvalMounts
docker run --rm --network evaluacion-kapataz -e DATABASE_MIGRATION_URL @mounts `
  --entrypoint sh kapataz-pruebas-linux:bloque4b /repo/backend/tests/evals/evaluar.sh migrar
$migrated = $LASTEXITCODE
Remove-Item Env:DATABASE_MIGRATION_URL
if ($migrated -ne 0) { throw 'Han fallado las migraciones. Mira la sección «Si algo falla» de la guía.' }

# --- Modelo y effort, como superadministrador ------------------------------------------
function Set-EvalEffort([string]$effort) {
  docker exec evaluacion-kapataz-pg psql -U kapataz_owner -d kapataz_eval -v ON_ERROR_STOP=1 -c `
    "UPDATE platform_settings SET claude_model = 'claude-opus-5-6', effort_classification = '$effort', effort_extraction = '$effort', updated_at = now() WHERE id = 1" | Out-Null
  Assert-Ok "fijar el effort $effort"
  $env:KAPATAZ_EVAL_EFFORT = $effort
}

# --- La clave, sin mostrarla ni guardarla en ningún fichero -----------------------------
Write-Host '3/5 Pega la clave del espacio de trabajo de evaluación (no se verá al escribir) y pulsa Intro.'
$s = Read-Host 'Clave de la API de evaluación' -AsSecureString
$env:KAPATAZ_EVAL_ANTHROPIC_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)); Remove-Variable s
if (-not $env:KAPATAZ_EVAL_ANTHROPIC_API_KEY) { throw 'No se ha recibido la clave.' }

# --- Variables comunes ------------------------------------------------------------------
$env:KAPATAZ_EVAL_DATABASE_URL = "postgresql+asyncpg://kapataz_app:$app@evaluacion-kapataz-pg:5432/kapataz_eval"
$env:KAPATAZ_EVAL_APPROVED = '2026-11-29'      # aprobación del presupuesto (opción A)
$env:KAPATAZ_EVAL_ESTIMATE_USD = '87'          # estimación aprobada, con el margen del 30 %
$env:KAPATAZ_EVAL_GIT_COMMIT = git rev-parse HEAD
$env:KAPATAZ_EVAL_GIT_BRANCH = git rev-parse --abbrev-ref HEAD
$env:KAPATAZ_EVAL_GIT_DIRTY = (git status --porcelain -- . $ledgerExclude | Measure-Object -Line).Lines
New-Item -ItemType Directory -Force backend\tests\evals\runs | Out-Null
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

# --- Prueba corta -----------------------------------------------------------------------
Write-Host '4/5 Prueba corta: 5 documentos con effort medium (tope 2 $)...'
Clear-EvalOptions; Set-EvalEffort medium
$env:KAPATAZ_EVAL_LIMIT = '5'; $env:KAPATAZ_EVAL_REPETITIONS = '1'; $env:KAPATAZ_EVAL_MAX_USD = '2'
$env:KAPATAZ_EVAL_OUTPUT = '/out/00-prueba-medium.json'
Invoke-Evaluacion

Write-Host ''
Write-Host '5/5 Hecho. El resultado está en backend\tests\evals\runs\00-prueba-medium.json.'
Write-Host 'Díselo a Claude y NO cierres esta ventana: el barrido se lanza desde aquí.'
