# Despliegue de Kapataz

Procedimiento de despliegue en producción (`https://kapataz.kodigolab.es`) y en local, según ADR-014. Hasta cerrar el Bloque 12 solo se usa en local: el primer despliegue en el servidor se hace en ese bloque (plan maestro, §1.5). Este documento es la única guía para desplegar: la Fase 0 del plan de verificación exige poder montar un servidor vacío siguiendo solo `docs/operacion/`.

## 1. Qué se despliega

| Pieza | Qué es | Redes | Puertos publicados |
|---|---|---|---|
| `kapataz` | api (FastAPI + build de Vue), `uvicorn` en `0.0.0.0:8000` | `kapataz-internal`, `kapataz-egress`, `kronoqr-app` | ninguno |
| `kapataz-worker` | `python -m kapataz.worker` | `kapataz-internal`, `kapataz-egress` | ninguno |
| `kapataz-voz` | `python -m kapataz.voice_worker`: solo la cola «transcripcion», con Whisper cargado al arrancar (Bloque 9, sección 13) | `kapataz-internal` | ninguno |
| `kapataz-db` | `pgvector/pgvector:pg16`, fijada por digest | `kapataz-internal` | ninguno |
| `kapataz-tools` | misma imagen; solo con `run --rm`: el mantenimiento de `kapataz-admin` (reindexar, verificar la cadena y ver los ajustes), con el rol de la app y los límites del worker | `kapataz-internal` | ninguno |
| `kapataz-operator` | misma imagen; solo con `run --rm`: la superadministración de `kapataz-admin`, con el rol `kapataz_operator` (ADR-031) | `kapataz-internal` | ninguno |
| `kapataz-migrate` | misma imagen; solo con `run --rm` desde `deploy.sh` y `local-up.sh`: `alembic upgrade head` con el rol propietario | `kapataz-internal` | ninguno |

- **Redes:**
  - `kapataz-internal` es `internal: true`: no tiene salida a internet y solo la ven nuestros servicios.
  - `kapataz-egress` da salida a internet a la api y al worker (API de Claude, SMTP).
  - `kronoqr-app` es la red del nginx de KronoQR. Es externa: la crea KronoQR, y solo se une `kapataz`.
- **Volúmenes:** `kapataz-db-data` (PostgreSQL), `kapataz-uploads` (ficheros, en `/data/uploads`) y `kapataz-audio` (el audio dictado en espera, un tmpfs que solo montan la api y `kapataz-voz`, en `/run/kapataz-audio`; sección 13.4). Tienen nombre fijo y no dependen del nombre del proyecto.
- **Imagen:** `kapataz:<commit>` hasta la 1.0.0 y `kapataz:<versión>` después (ADR-032). Se construye en el propio servidor y nunca se descarga de un registro (`pull_policy: never`). Nunca se usa `latest`. Lleva dentro un modelo de embeddings y uno de Whisper, de solo lectura, que se cargan sin red (secciones 12 y 13).
- **Roles de PostgreSQL** (`deploy/postgres-init/10-roles.sh`, se ejecuta al crear el volumen y, en cada despliegue, antes de las migraciones; crea los que falten y no toca los que existen, ni su contraseña):
  - `kapataz_owner` es propietario de la base de datos y del esquema; ejecuta las migraciones.
  - `kapataz_app` es el rol de la aplicación, sin `BYPASSRLS`, sin propiedad de tablas y sin permiso para crear objetos.
  - `kapataz_voice` es el rol de `kapataz-voz` (Bloque 9, S9-01), como `kapataz_app` pero con menos permisos: leer el estado de `transcriptions` sin su texto, escribir el resultado y tomar y terminar sus tareas de la cola (migración 0027).
  - `kapataz_operator` es el rol de `kapataz-operator` (Bloque 10): no tiene permiso sobre ninguna tabla y solo ejecuta las funciones del operador, que apuntan cada cambio (migración 0036).
- **Secretos:** solo en `/opt/kapataz/.env`, con permisos 600. Compose lo usa para interpolar `docker-compose.yml` y lo pasa a los contenedores de la app, con estas diferencias:
  - `kapataz`, `kapataz-worker` y `kapataz-tools` reciben `DATABASE_URL` (rol `kapataz_app`) y el resto de la configuración de la app. Las cinco contraseñas de PostgreSQL y `DATABASE_MIGRATION_URL` les llegan vacías, y al worker y a `kapataz-tools`, también `SECOND_FACTOR_KEY`: nunca tienen credenciales de `kapataz_owner`, que no está sujeto a RLS (ADR-024).
  - `kapataz-voz` no recibe `.env` (D1 del Bloque 9): solo `APP_ENV`, `DATABASE_URL` con su propio rol, `kapataz_voice`, que `docker-compose.yml` compone con `KAPATAZ_VOICE_DB_PASSWORD` como la de `kapataz-migrate`, y sus variables `VOICE_*` y sin red. `deploy/check-compose-env.sh` comprueba que no lleva el rol ni la contraseña de `kapataz_app`, y que la de `kapataz_voice` no llega a otro servicio. Ni la clave de sesión, ni la firma de las propuestas, ni la de Claude, ni la del SMTP.
  - `kapataz-operator` no recibe `.env`: solo su `DATABASE_URL`, que `docker-compose.yml` compone con `KAPATAZ_OPERATOR_DB_PASSWORD`, y `SECOND_FACTOR_KEY`, la misma que la api. También lo comprueba `deploy/check-compose-env.sh`.
  - `kapataz-migrate` no recibe `.env` ni el volumen de ficheros: solo `DATABASE_MIGRATION_URL`, la URL de `kapataz_owner`, que `docker-compose.yml` compone con `KAPATAZ_OWNER_DB_PASSWORD` y que Alembic lee del entorno. Esa URL no va en `.env`. Ni la clave de sesión ni la de la API de Claude llegan al contenedor que tiene el rol propietario.
  - `kapataz-db` no recibe `.env`: solo sus cinco contraseñas.
  - La clave del espacio de trabajo de evaluación (`KAPATAZ_EVAL_ANTHROPIC_API_KEY`) nunca va en un `.env` ni la recibe ningún servicio. Se exporta solo en la terminal de quien lanza una medida de pago y se pasa con `docker compose run -e KAPATAZ_EVAL_ANTHROPIC_API_KEY` (`backend/tools/measure_agent.py`).
  - Lo comprueba `sh deploy/check-compose-env.sh` (reglas en `deploy/check_compose_env.py`) en el CI, en modo local y en modo producción; `deploy.sh` en cada despliegue, con el `.env` real, antes de la copia y de las migraciones, y `rollback.sh` antes de cada vuelta atrás. Los scripts de `deploy/` usan siempre `/opt/kapataz/.env`, tanto para la comprobación como para `docker compose`: un `KAPATAZ_ENV_FILE` o un `COMPOSE_ENV_FILES` que traiga la terminal no tiene efecto. Del mismo modo, el proyecto de Compose es siempre `kapataz` (`--project-name`), en producción y en local: un `COMPOSE_PROJECT_NAME` en la terminal o en el `.env` no crea una segunda pila sobre los mismos volúmenes. En el servidor no hace falta jq ni python3: con `KAPATAZ_CHECK_IMAGE=kapataz:<etiqueta>` usa el Python de la imagen, en un contenedor sin red. Nunca imprime ningún valor. A mano: `KAPATAZ_CHECK_IMAGE=kapataz:"$(cat .deploy/current)" sh deploy/check-compose-env.sh production .env`.

## 2. Entorno local

Requisitos: Docker Desktop (o Docker Engine con Compose v2) y Git Bash en Windows.

```sh
cp .env.local.example .env.local   # la primera vez; solo datos sintéticos
sh deploy/local-up.sh              # construye, migra y arranca; espera a los health checks
sh deploy/local-demo.sh            # crea una cuenta con datos de ejemplo y enseña cómo entrar
```

La app queda en `http://localhost:8000`. `deploy/local-up.sh` crea la red `kronoqr-app` vacía si no existe, para que el Compose sea el mismo que en el servidor. Al terminar, enseña el commit que dice `/api/health`: con `-dirty` detrás, la imagen lleva cambios sin commit o ficheros sin versionar.

`deploy/local-demo.sh [email] [electricista|albanil]` crea una cuenta de cortesía (por defecto, `demo@example.com`) con una contraseña aleatoria, que enseña una sola vez, y carga en ella los datos de ejemplo por la API, como «Probar con datos de ejemplo». Hace falta porque el registro está cerrado (RN-13) y en local no se envía ningún email. Si la cuenta ya existe, no la toca: usa otro email.

Probado desde cero el 31/12/2026: un clon nuevo, hecho en Windows, contra un Docker sin imágenes, cachés ni volúmenes. El CI repite el arranque y la demo en cada PR y comprueba que la imagen y la app dicen su commit (ADR-032).

`docker-compose.local.yml` se usa siempre de forma explícita, nunca con el nombre de override automático de Compose:

```sh
docker compose --env-file .env.local -f docker-compose.yml -f docker-compose.local.yml ps
docker compose --env-file .env.local -f docker-compose.yml -f docker-compose.local.yml logs -f kapataz
docker compose --env-file .env.local -f docker-compose.yml -f docker-compose.local.yml down      # -v borra los datos
```

En local, la api publica `127.0.0.1:8000` y usa `APP_ENV=local`, `COOKIE_SECURE=false` y `EMAIL_BACKEND=fake`. Los contenedores reciben lo mismo que en producción (sección 1): solo `kapataz-migrate` tiene la URL de `kapataz_owner`. Un `.env.local` copiado de una plantilla anterior aún lleva la línea `DATABASE_MIGRATION_URL`; se puede borrar, y mientras tanto `kapataz`, `kapataz-worker` y `kapataz-tools` la reciben vacía, y `kapataz-migrate` no lee el `.env.local`.

Un `.env.local` antiguo hay que completarlo con los valores de la plantilla (`.env.local.example`). `local-up.sh` crea los roles que falten en el volumen que ya existe, antes de migrar:

| Variable | Desde | Sin ella |
|---|---|---|
| `KAPATAZ_VOICE_DB_PASSWORD` | Bloque 9 | Compose no arranca |
| `KAPATAZ_OPERATOR_DB_PASSWORD` | Bloque 10, fase 5 | Compose no arranca |
| `SECOND_FACTOR_KEY` | Bloque 10, fase 5 | `kapataz-operator` no funciona. Al ponerla, las cuentas locales que ya tuvieran segundo factor dejan de poder usarlo |

`REGISTRATION_OPEN`, `REGISTRATION_ALLOWLIST`, `AI_MONTHLY_TOKEN_LIMIT` y `AI_GLOBAL_MONTHLY_TOKEN_LIMIT` ya no se leen: se pueden borrar (sección 4.7).

### 2.1 HTTPS en la red local

Para entrar desde un móvil real por HTTPS (criterio de terminado del Bloque 1), usa `sh deploy/local-up.sh --https <IP del portátil>`. Añade el proxy `kapataz-local-tls`, un nginx sin root con la configuración de la sección 10 y un certificado de mkcert, en `https://<IP>:8443`. La guía completa, con la instalación de mkcert, el certificado en Android y en iPhone y el cortafuegos de Windows, está en [https-local.md](https-local.md).

Ese modo usa el perfil `https` de Compose: para pararlo todo, añade `--profile https` a `down`.

> En Windows, los `.sh` deben tener finales de línea LF. Con `core.autocrlf=true`, Git los convierte a CRLF al hacer checkout y PostgreSQL no puede ejecutar el script de inicio. Lo evita un `.gitattributes` con `*.sh text eol=lf`.

## 3. Requisitos del servidor

- VPS de la UE con KronoQR. Su nginx (`kronoqr-nginx-1`) ocupa los puertos 80 y 443 y está en la red `kronoqr-app`.
- Docker Engine con el plugin Compose v2 (2.24 o posterior), `git` y `age` (`apt install age`), para las copias cifradas.
- Un usuario de despliegue con acceso por clave SSH y en el grupo `docker`. No se despliega como root.
- Cortafuegos con solo 22, 80 y 443 abiertos. Kapataz no publica ningún puerto.
- Memoria para los límites de Kapataz, además de lo que ya usa KronoQR: 2 GiB la api (desde el Bloque 6), 2 GiB el worker y 1 GiB PostgreSQL, 5 GiB en total, y otros 2 GiB mientras corre `kapataz-tools` (un reindexado). Son límites, no reservas: en reposo, la api y el worker usan unos 130 MiB cada uno (sección 12.5).
- Disco para las imágenes: cada una ocupa unos 1,3 GB sin comprimir, de los que unos 250 MB son el modelo de embeddings, compartido entre versiones con el mismo modelo (sección 12.5). Se conservan al menos dos (sección 5). La construcción descarga el modelo de `huggingface.co` una sola vez: después sale de la caché de BuildKit.

## 4. Primer despliegue

### 4.1 Preparar `/opt/kapataz`

```sh
sudo mkdir -p /opt/kapataz && sudo chown "$USER": /opt/kapataz
git clone https://github.com/BorjaPeonSaiz/Kapataz.git /opt/kapataz
cd /opt/kapataz
cp .env.production.example .env
chmod 600 .env
```

Rellena `.env`:

- Cada contraseña, y `SECRET_KEY`, `PENDING_ACTION_SECRET` y `SECOND_FACTOR_KEY`, con `openssl rand -hex 32`, todas distintas. Solo letras y números: van dentro de URL, y Compose interpreta el carácter `$`.
- Copia `SECOND_FACTOR_KEY` fuera del servidor, separada de las copias de la base de datos (ADR-038). Si se pierde, nadie con la verificación en dos pasos puede entrar, ni con su app ni con sus códigos.
- `FORWARDED_ALLOW_IPS` con la subred real de `kronoqr-app` (se espera `172.18.0.0/16`). El límite de intentos cuenta por IP (ADR-025): con un valor equivocado, todos los clientes comparten la del proxy y 30 fallos de cualquiera dejan sin entrar a todos durante 15 minutos. Nunca `*`, que deja a cualquiera inventarse la suya. Se comprueba con:

  ```sh
  docker network inspect kronoqr-app --format '{{(index .IPAM.Config 0).Subnet}}'
  ```

- `SMTP_*` con el proveedor de la UE. `LLM_BACKEND=fake` en el Bloque 1.

Las contraseñas de PostgreSQL solo se aplican al crear el volumen `kapataz-db-data`. Cambiarlas después en `.env` no cambia las de la base de datos: se cambian con `ALTER ROLE` y luego en `.env`.

### 4.2 Clave de las copias

La clave privada de `age` se genera y se guarda **fuera del servidor**, por ejemplo en el gestor de contraseñas. En el servidor solo queda la clave pública:

```sh
# En el portátil:
age-keygen -o kapataz-backup.key        # guárdala fuera del servidor y del repositorio
age-keygen -y kapataz-backup.key        # imprime la clave pública (age1...)

# En el servidor:
mkdir -p /opt/kapataz/.deploy
echo 'age1...' > /opt/kapataz/.deploy/backup-recipients.txt
sudo mkdir -p /var/backups/kapataz && sudo chown "$USER": /var/backups/kapataz
```

### 4.3 Desplegar

```sh
cd /opt/kapataz
sh deploy/deploy.sh <commit de main>
```

En el primer despliegue no hay copia, porque la base de datos aún no existe. `kapataz-db` se crea, `10-roles.sh` crea los roles y después se aplican las migraciones. En los siguientes, `deploy.sh` (y `local-up.sh` en local) vuelve a lanzar `10-roles.sh` dentro de `kapataz-db` antes de las migraciones: así un volumen anterior al Bloque 9 recibe `kapataz_voice` antes de la migración 0027, que le da permisos, y uno anterior a la 0036, `kapataz_operator`. Antes, `KAPATAZ_VOICE_DB_PASSWORD` y `KAPATAZ_OPERATOR_DB_PASSWORD` tienen que estar en el `.env` (`openssl rand -hex 32`); sin ellas, Compose no arranca.

Las copias (`deploy/backup-db.sh`) se hacen con `--no-unlogged-table-data`: `transcriptions` es `UNLOGGED` (S9-04) y su texto, de vida corta, no entra en ellas. Al restaurar, la tabla queda vacía.

### 4.4 nginx

El administrador añade el bloque de la sección 10. Hasta entonces, el health check de `deploy.sh` ya comprueba la app desde `kronoqr-app`, pero no por HTTPS.

### 4.5 Cuenta de cortesía

Mientras queden pendientes legales, el registro está cerrado (RN-13). Las cuentas de cortesía se crean con `kapataz-admin` (o, para el superadministrador, desde la zona):

```sh
cd /opt/kapataz
sh deploy/compose.sh run --rm kapataz-operator kapataz-admin create-user --email persona@example.com
```

`kapataz-operator` y `kapataz-tools` solo están en `kapataz-internal`: llegan a la base de datos, pero no a internet ni a `kronoqr-app`. Sin argumentos muestran la ayuda de `kapataz-admin`, que dice en cuál va cada orden. Ninguno ejecuta migraciones: eso es `kapataz-migrate`.

Para que alguien se registre por su cuenta con el registro cerrado, se habilita su email con `allow-email`, que lo pide por la entrada estándar.

### 4.6 Quitar el segundo factor a quien no puede entrar

Solo si ha perdido el móvil y los códigos de recuperación (RF-AC-04, K6). **Comprueba antes quién lo pide**, por una vía distinta del email desde el que escribe: quien le haya robado el correo pediría lo mismo.

```sh
sh deploy/compose.sh run --rm kapataz-operator kapataz-admin remove-second-factor
```

Pide el email de la cuenta, avisa a su dueño y lo apunta en `platform_audit_events`. No cambia la contraseña.

### 4.7 Ajustes de la plataforma

El modelo de Claude, el `effort`, los límites de uso de IA, los plazos, el registro y la dirección de soporte están en la base de datos, no en `.env`. Se cambian en `https://<dominio>/plataforma` (RF-SA-01) o desde el servidor; aquí, cada cambio queda apuntado con autor «servidor»:

```sh
sh deploy/compose.sh run --rm kapataz-tools kapataz-admin show-settings
sh deploy/compose.sh run --rm kapataz-operator kapataz-admin set support_email contacto@kodigolab.es
sh deploy/compose.sh run --rm kapataz-operator kapataz-admin set effort_chat high
sh deploy/compose.sh run --rm kapataz-operator kapataz-admin set-account-limit --account-id <uuid> --tokens 3000000
```

Un modelo nuevo se activa con sus precios, en dólares por millón de tokens, después de mirar su retención de datos y sus cambios (ADR-005). `revert-model` vuelve al anterior:

```sh
sh deploy/compose.sh run --rm kapataz-operator kapataz-admin activate-model --model claude-opus-5-6 \
  --input-price 4 --output-price 20 --cache-write-price 5 --cache-read-price 0.20 --reviewed
```

Abrir el registro (`set registration_open true`) exige además `--legal-closed`: solo con todos los pendientes legales cerrados (RN-13).

### 4.8 Alta y recuperación del superadministrador

Solo desde el servidor (RF-SA-01). La orden pide el email, la contraseña y un código de la app de códigos; hasta que el código coincide, no crea nada:

```sh
sh deploy/compose.sh run --rm kapataz-operator kapataz-admin create-platform-admin
```

La clave del segundo factor sale una sola vez, en la terminal: `kapataz-operator` y `kapataz-tools` no dejan registro en Docker (`docker logs` no enseña nada), así que tampoco queda en el disco.

Después entra en `/plataforma`, que no tiene enlace desde la app, con el email, la contraseña y el código siguiente. Cada cinco códigos fallados con la contraseña buena le llega un email: si no ha sido, `renew-platform-admin --new-password` cambia la contraseña y el segundo factor, y cierra sus sesiones.

Si pierde el móvil, `renew-platform-admin` le da otro segundo factor y cierra sus sesiones. Con `--new-password`, cambia además la contraseña.

### 4.9 Quitar un dato anterior

Cuando se corrige una ficha, se fusionan dos proveedores o el titular cambia «Mis datos», lo que había antes se guarda solo para seguir ocultándolo a Claude (ADR-030, «Precisiones de S10-54»). Ninguna pantalla lo enseña, así que si alguien pide que se suprima, se quita desde el servidor:

```sh
sh deploy/compose.sh run --rm kapataz-tools kapataz-admin forget-former-data --account-id <uuid>
```

Pide el nombre, el NIF, la dirección, el teléfono, el email o el IBAN, uno cada vez, tal como estaba escrito; no importan las mayúsculas, las tildes, los espacios de más ni los separadores del NIF, del teléfono o del IBAN. Si quien lo tenía conserva más datos anteriores, dice cuántos, sin enseñarlos: suelen ser otras formas de escribir el nombre, así que hay que pedir las que falten y repetir la orden. Si no encuentra nada, sale con error. Si el dato aún está en una ficha o en «Mis datos», no quita nada y también sale con error: el titular de la cuenta tiene que corregirla antes. Al hacerlo se guarda como anterior, y entonces se quita.

## 5. Despliegue normal

Antes de desplegar, en local:

1. El PR está integrado en `main` con el CI en verde.
2. Ese mismo commit se ha probado con `sh deploy/local-up.sh`.
3. Desde la 1.0.0, además, la migración se ha probado sobre una copia de producción restaurada en local (sección 7.3).
4. Si el commit cambia la versión del aviso de IA (`AI_NOTICE_VERSION`), o es el primero que lo trae (migración 0033), no quedan documentos por leer: el aviso se comprueba al subirlos, así que los que ya están en la cola se enviarían a Claude sin haberlo aceptado (RNF-01).
5. Si es el primer commit con el acceso nuevo (migración 0034), los emails de la cuenta los envía `kapataz-worker`: sin él no llega ningún enlace. Los enlaces de verificación ya enviados siguen valiendo, pero la página pide la contraseña del registro. La versión anterior no funciona con esta migración: volver a ella exige antes `alembic downgrade 0033_aviso_de_ia`, o registrarse y verificar fallan (entrar, no). Se acepta porque todavía no hay producción.
6. Si es el primer commit con el segundo factor (migración 0035), `.env` lleva ya `SECOND_FACTOR_KEY`: sin ella la app no arranca.
7. Si es el primer commit con la superadministración (migración 0036), `.env` lleva ya `KAPATAZ_OPERATOR_DB_PASSWORD`. Los límites de uso y el registro dejan de leerse de `.env`: empiezan con los valores provisionales y el registro cerrado, y los emails de `REGISTRATION_ALLOWLIST` hay que habilitarlos de nuevo (`allow-email`). La versión anterior no funciona con esta migración para quitar un segundo factor.

En el servidor:

```sh
cd /opt/kapataz
sh deploy/deploy.sh <commit>
```

`deploy.sh` hace, por orden:

1. `git fetch` y comprueba que el commit está en `origin/main` y que el árbol de trabajo no tiene cambios.
2. Construye `kapataz:<commit>` desde `git archive`, así que solo entra lo versionado. La versión en marcha sigue funcionando mientras tanto.
3. Deja `/opt/kapataz` en ese commit, para que `docker-compose.yml` coincida con la imagen, y comprueba con `deploy/check-compose-env.sh` que el `.env` real y ese `docker-compose.yml` solo dan las credenciales de `kapataz_owner` a `kapataz-db` y `kapataz-migrate`. Si no, no despliega.
4. Hace una copia cifrada de la base de datos (`deploy/backup-db.sh pre-deploy-<commit>`). Si falla, no despliega.
5. Lanza `10-roles.sh` dentro de `kapataz-db` (crea los roles que falten) y ejecuta `alembic upgrade head` con `kapataz-migrate`. Si falla, no despliega y la versión anterior sigue en marcha.
6. `up -d` de `kapataz`, `kapataz-worker` y `kapataz-voz` con la nueva etiqueta, y espera a sus health checks.
7. Pide `/api/health` desde un contenedor en `kronoqr-app`, por el nombre `kapataz`, como lo haría nginx. Exige que `kapataz` resuelva a un solo contenedor y que la versión que informa sea la desplegada.

Si falla cualquier paso desde el 3, vuelve al commit y a la etiqueta anteriores. El estado queda en `.deploy/current`, `.deploy/previous` y `.deploy/history`.

Las migraciones no se deshacen solas. Toda migración debe ser compatible con la versión anterior, y una irreversible se despliega en dos pasos compatibles. Si una migración rompe datos, se restaura la copia del paso 4 (sección 7.2).

Después, las comprobaciones de la sección 8.

Para operar con la versión en marcha:

```sh
sh deploy/compose.sh ps
sh deploy/compose.sh logs --tail=200 kapataz
```

Las imágenes antiguas no se borran solas. Conserva al menos las dos últimas, para poder volver atrás:

```sh
docker image ls kapataz
docker image rm kapataz:<etiqueta antigua>
```

## 6. Vuelta atrás

```sh
cd /opt/kapataz
sh deploy/rollback.sh              # a la etiqueta de .deploy/previous
sh deploy/rollback.sh <etiqueta>   # a una etiqueta concreta (su imagen debe existir)
```

Para volver a una etiqueta anterior a la superadministración (migración 0036), quita antes `KAPATAZ_OPERATOR_DB_PASSWORD` del `.env` y guárdala: esa versión se la pasaría a la api y al worker. `rollback.sh` lo comprueba y se niega si sigue ahí.

`rollback.sh` deja el árbol en el commit de esa etiqueta y, antes de parar nada, pasa `deploy/check-compose-env.sh` sobre su `docker-compose.yml` y el `.env` real. Usa la comprobación del commit en marcha, copiada antes del checkout, y no la de la etiqueta destino, que puede ser más laxa o no existir. Si `kapataz_owner` llegara a otro servicio que no sea `kapataz-db` o `kapataz-migrate`, vuelve al commit anterior, apunta `rollback-rechazado` en `.deploy/history` y no toca la versión en marcha. Si pasa, recrea solo `kapataz`, `kapataz-worker` y `kapataz-voz`, con la misma espera de health checks y la comprobación desde `kronoqr-app`. La base de datos no se toca. Si la etiqueta destino no queda sana, vuelve a la que estaba.

Probado en local el 12/11/2026 con tres commits: despliegue inicial, despliegue con copia, despliegue roto que vuelve solo al anterior, y `rollback.sh`. La comprobación de credenciales de `rollback.sh` (SL-02) se ensayó en local el 01/12/2026, en un clon desechable, con `KAPATAZ_CHECK_IMAGE`. Se probó contra una etiqueta cuyo Compose daba la URL del propietario a la app y cuyas propias reglas, laxas, lo aceptaban. `rollback.sh` la rechazó con las reglas actuales, volvió al commit anterior y no tocó ningún contenedor. Antes del primer despliegue falta repetir, con la pila local parada, un despliegue y una vuelta atrás que sí se completen (`docs/pendientes.md`, Bloque 12).

## 7. Copias de seguridad

### 7.1 Hacer una copia

```sh
sh deploy/backup-db.sh [etiqueta]
```

Hace `pg_dump` en formato custom dentro de `kapataz-db`, lo cifra con `age` hacia la clave pública y lo deja en `/var/backups/kapataz/kapataz-<fecha UTC>-<etiqueta>.dump.age`, con permisos 600. Borra las copias locales de más de 14 días (`BACKUP_RETENTION_DAYS`).

> **Pendiente del Bloque 10 (RNF-15):** envío de cada copia fuera del servidor, a un almacenamiento en la UE, archivado continuo de WAL (RPO ≤ 15 min), copia de `kapataz-uploads` y tarea programada. Hasta entonces, las copias se quedan en el propio VPS y no protegen de su pérdida.

### 7.2 Restaurar una copia en producción

Solo con la app parada y tras decidirlo de forma explícita: se pierde todo lo escrito después de la copia.

```sh
cd /opt/kapataz
sh deploy/compose.sh stop kapataz kapataz-worker kapataz-voz
# Copia el .dump.age al portátil, descífralo allí y súbelo por un canal seguro;
# la clave privada nunca va al servidor.
sh deploy/compose.sh exec -T kapataz-db \
  pg_restore --username=postgres --dbname=kapataz --clean --if-exists --exit-on-error < kapataz.dump
sh deploy/compose.sh up -d --wait kapataz kapataz-worker kapataz-voz
shred -u kapataz.dump
```

### 7.3 Simulacro de restauración en local

Una copia que no se ha restaurado no cuenta como copia. En el portátil, con un volumen local limpio:

```sh
age --decrypt --identity kapataz-backup.key kapataz-<fecha>.dump.age > /tmp/kapataz.dump
C="docker compose --env-file .env.local -f docker-compose.yml -f docker-compose.local.yml"
$C down -v && $C up -d --wait kapataz-db
$C exec -T kapataz-db pg_restore --username=postgres --dbname=kapataz --clean --if-exists --exit-on-error < /tmp/kapataz.dump
$C run --rm --no-deps kapataz-migrate        # alembic upgrade head de la versión nueva
rm /tmp/kapataz.dump
```

Anota la fecha, el tamaño y el tiempo que tarda (RTO). El cifrado, la restauración en una base de datos nueva, la propiedad de las tablas y RLS se probaron el 12/11/2026.

## 8. Comprobaciones tras desplegar

Desde el portátil, salvo que se indique otra cosa.

| Qué | Cómo | Esperado |
|---|---|---|
| HTTP redirige a HTTPS | `curl -sI http://kapataz.kodigolab.es/` | `301` a `https://kapataz.kodigolab.es/` |
| HTTPS y health | `curl -s https://kapataz.kodigolab.es/api/health` | `200`, `"status":"ok"` y `version` igual al commit desplegado |
| HSTS y cabeceras | `curl -sI https://kapataz.kodigolab.es/` | `strict-transport-security: max-age=31536000; includeSubDomains` una sola vez, más CSP, `x-content-type-options` y `x-frame-options` |
| SSE sin búfer | Con sesión iniciada (cookies y `X-CSRF-Token`): `curl -sN -o /dev/null -w '%{time_starttransfer} %{time_total}\n' -d '{"message":"hola"}' -H 'Content-Type: application/json' ... https://kapataz.kodigolab.es/api/chat` | El primer byte llega en centésimas y el total tarda lo que tarda el `FakeLlm`. Si los dos tiempos son casi iguales, hay búfer. nginx consume `X-Accel-Buffering` y no la reenvía al cliente |
| IP real del cliente | `tests/e2e_api/test_transporte.py` contra producción (ADR-014, `qa-testing`) | La api ve la IP pública del portátil, no `172.18.x.x`, también con una `X-Forwarded-For` falsa, y por IPv4 y por IPv6 (`curl -4` y `curl -6`). Si por IPv6 nginx ve la puerta de enlace de Docker, todos esos clientes comparten contador: activa IPv6 en la red de Docker o quita el registro AAAA. Los logs no registran la IP, porque es un dato personal |
| Tamaño de subida | Con sesión iniciada: `POST /api/documents` con 2 PDF de 20 MiB (41 MiB en total), y otra de unos 45 MiB | La primera la acepta la app; la segunda la rechaza la app con `413` en `application/problem+json`, no nginx con su página HTML (ADR-010, S4-01) |
| `kapataz-db` no es accesible desde `kronoqr-app` | En el servidor: comandos de abajo | No resuelve el nombre y no conecta por IP |
| `kapataz` resuelve a un solo contenedor | Lo comprueba `deploy.sh` en cada despliegue | Una sola dirección |
| Puertos 8000 y 5432 cerrados desde fuera | `nc -vz -w 5 <IP pública> 8000` y `nc -vz -w 5 <IP pública> 5432` (o `nmap -Pn -p 22,80,443,5432,8000 <IP pública>`) | Solo responden 22, 80 y 443 |

Prueba de red en el servidor:

```sh
# Por nombre: no debe resolver.
docker run --rm --network kronoqr-app --entrypoint python kapataz:"$(cat .deploy/current)" \
  -c "import socket; socket.getaddrinfo('kapataz-db', 5432)"
# -> socket.gaierror: Name or service not known

# Por IP: no debe conectar.
DB_IP=$(docker inspect -f '{{(index .NetworkSettings.Networks "kapataz-internal").IPAddress}}' kapataz-kapataz-db-1)
docker run --rm --network kronoqr-app --entrypoint python kapataz:"$(cat .deploy/current)" \
  -c "import socket; socket.create_connection(('$DB_IP', 5432), timeout=3)"
# -> TimeoutError u OSError
```

El resultado de estas comprobaciones se anota en el PR del bloque.

## 9. Problemas frecuentes

- **`Falta KAPATAZ_IMAGE_TAG`:** se ha llamado a `docker compose` directamente. En el servidor se usa `sh deploy/compose.sh`, y en local, `sh deploy/local-up.sh` o `--env-file .env.local`.
- **`network kronoqr-app declared as external, but could not be found`:** en local, ejecuta `sh deploy/local-up.sh`, que la crea. En el servidor, KronoQR no está en marcha.
- **No llegan los emails de verificación o de recuperación:** los envía `kapataz-worker`. Mira que esté en marcha y busca `email_no_enviado` en su log, con el tipo de error. Se reintenta 4 veces en unos 13 minutos; después hay que pedir otro enlace. Con `EMAIL_BACKEND=fake` no sale ninguno, y el log dice `email_omitido`.
- **`502` en nginx:** `kapataz` no está sano o no está en `kronoqr-app`. Revisa `sh deploy/compose.sh ps` y `docker network inspect kronoqr-app`.
- **La búsqueda va solo por texto** (log `embeddings_modelo_no_disponible`, con el modelo y el tipo de error): el modelo de la imagen no carga. Si el motivo es `EmbeddingModelUnavailableError`, falta un fichero o su huella no es la del fijado; la imagen está dañada o `EMBEDDINGS_MODEL_DIR` apunta a otro sitio, y se reconstruye. Si es otro, suele ser memoria: compara `docker stats` con el límite (sección 12.5). El fallo se recuerda hasta reiniciar el contenedor.
- **`deploy/check-compose-env.sh`: «EMBEDDINGS_MODEL lo fija la imagen»:** el `.env` tiene una línea `EMBEDDINGS_MODEL=`. Bórrala: el modelo se elige al construir la imagen (sección 12).
- **La IP de todos los clientes es `172.18.x.x`:** `FORWARDED_ALLOW_IPS` no coincide con la subred de `kronoqr-app`, o nginx no envía `X-Forwarded-For`. Corrígelo pronto: el límite de intentos los cuenta como uno solo (sección 3). uvicorn 0.54.0, fijado en `backend/pyproject.toml`, admite rangos CIDR en esa opción.

## 11. Prueba del bloque de nginx en local

El bloque de la sección 10 se probó el 12/11/2026 con `nginx:1.29` en la red `kronoqr-app` local y un certificado autofirmado:

- `nginx -t` es correcto.
- nginx arranca sin que exista `kapataz` (responde `502`) y empieza a enrutar cuando aparece, sin recargarlo.
- HTTP redirige con `301` a HTTPS.
- `/api/health` responde `200` con HSTS una sola vez.
- El chat por SSE da el primer byte a los 0,02 s, con un total de 0,83 s, así que no hay búfer.

## 10. Para el administrador del VPS

Kapataz se despliega en `/opt/kapataz` con el proyecto de Compose `kapataz`. Solo el contenedor `kapataz` se une a la red `kronoqr-app`, y escucha en el puerto 8000 sin TLS. No publica ningún puerto en el host. HSTS y las cabeceras de seguridad las pone la app.

Bloque para la configuración del nginx de KronoQR (`kronoqr-nginx-1`):

```nginx
# Kapataz — https://kapataz.kodigolab.es (ADR-014)

server {
    listen 80;
    listen [::]:80;
    server_name kapataz.kodigolab.es;

    # Como en el bloque HTTPS: quien entra por http:// trae la misma query.
    access_log off;

    # Si este nginx atiende el reto ACME por HTTP para emitir o renovar
    # certificados, copia aquí la misma location que usan los demás dominios
    # (normalmente /.well-known/acme-challenge/) antes de la redirección.

    location / {
        return 301 https://$host$request_uri;
    }
}

server {
    listen 443 ssl;
    listen [::]:443 ssl;
    # Con nginx 1.25.1 o posterior; en versiones anteriores, usa
    # «listen 443 ssl http2;» y quita esta línea.
    http2 on;
    server_name kapataz.kodigolab.es;

    # Certificado de kapataz.kodigolab.es: el mismo mecanismo y la misma
    # ubicación que ya usan los demás dominios de este nginx.
    # ssl_certificate     <fullchain de kapataz.kodigolab.es>;
    # ssl_certificate_key <clave privada de kapataz.kodigolab.es>;
    # Si hay un include común de parámetros TLS, inclúyelo aquí también.

    # Sin log de acceso: registraría la IP del cliente y la query, que lleva el
    # token de /verificar-email (ADR-015; la app tampoco registra la query).
    # Si el administrador necesita uno, que use $uri en vez de $request.
    access_log off;

    # No añadas Strict-Transport-Security aquí: la pone la app. Si un include
    # común ya la añade, comprueba que no sale duplicada.

    # Subidas de PDF (Bloque 4) y audio (Bloque 9); la app aplica límites
    # menores por endpoint: 41 MiB la subida de PDF (ADR-010).
    client_max_body_size 50m;

    # Resolver interno de Docker. Con la dirección en una variable, nginx
    # resuelve «kapataz» al atender cada petición y no al arrancar: así
    # nginx arranca aunque Kapataz no exista todavía, y sigue la IP nueva
    # cuando Docker recrea el contenedor en cada despliegue.
    resolver 127.0.0.11 valid=10s ipv6=off;
    resolver_timeout 5s;
    set $kapataz_upstream http://kapataz:8000;

    location / {
        proxy_pass $kapataz_upstream;

        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        # Sustituye a la del cliente, no le añade: nginx es el único proxy (S10-31).
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;

        # SSE del chat: sin búfer ni caché, y conexiones largas.
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
    }

    # PROPUESTA (S4-13), comentada: la decide el administrador. Frena por IP
    # las subidas de PDF antes de que lleguen a la app. La app ya pide sesión
    # antes de leer el cuerpo y deja como mucho 2 subidas a la vez por cuenta
    # y 4 en total (ADR-010), pero no ve varias cuentas o muchas conexiones
    # desde una misma IP. El frontend sube tandas de 2 PDF de una en una:
    # 20 PDF son 10 peticiones seguidas, que caben en la ráfaga.
    #
    # En el contexto http (fuera de este server). Solo cuenta los POST: con
    # la clave vacía, el listado (GET /api/documents) no se limita.
    #
    #   map $request_method $kapataz_upload_ip {
    #       POST    $binary_remote_addr;
    #       default "";
    #   }
    #   limit_req_zone  $kapataz_upload_ip zone=kapataz_subidas:1m rate=10r/m;
    #   limit_conn_zone $kapataz_upload_ip zone=kapataz_subidas_conn:1m;
    #
    # Aquí, junto a la location / y con sus mismas directivas de proxy:
    #
    #   location = /api/documents {
    #       limit_req  zone=kapataz_subidas burst=10 nodelay;
    #       limit_conn kapataz_subidas_conn 2;
    #       limit_req_status  429;
    #       limit_conn_status 429;
    #
    #       proxy_pass $kapataz_upstream;
    #       # ... el resto de directivas de la location / ...
    #   }
    #
    # Una oficina o una red móvil con NAT comparte IP: si hay quejas, subir
    # limit_conn antes que quitar el límite.
}
```

Notas:

- **Variable en `proxy_pass`:** sin parte de URI, nginx pasa la petición original sin cambios, que es lo que necesita la app.
- **Compresión:** no incluyas `text/event-stream` en `gzip_types`, porque el SSE se quedaría en búfer.
- **IP real del cliente:** uvicorn solo acepta `X-Forwarded-*` de la subred de `kronoqr-app` (`172.18.0.0/16`) y toma la IP más a la derecha que no sea de esa subred. Si delante de este nginx hubiera otro proxy o CDN, avísanos.
- **Cuándo recargar:** tras añadir el bloque, ejecuta `docker exec kronoqr-nginx-1 nginx -t` y después `docker exec kronoqr-nginx-1 nginx -s reload`.
- **Comprobación:** `curl -sI https://kapataz.kodigolab.es/api/health` debe devolver `200` con `strict-transport-security`.
- **Copia local (para el equipo de Kapataz):** `deploy/local-tls/kapataz.conf` reproduce este bloque para el HTTPS local ([https-local.md](https-local.md)). Los dos se cambian a la vez.

## 12. Modelo de embeddings

La búsqueda híbrida (ADR-007) calcula embeddings con un modelo abierto en nuestro servidor (fastembed, ONNX en CPU). El worker vectoriza los documentos, en la cola «indexado», y la api, la consulta, con 1 hilo, con carga perezosa en la primera búsqueda y, si el modelo falla, con búsqueda solo por texto.

### 12.1 El modelo va dentro de la imagen

- **Un solo modelo por imagen.** El fichero de fijado (`backend/src/kapataz/infrastructure/embeddings/pinned_models.toml`) fija cada candidato con su repositorio de Hugging Face, la revisión (un commit), los ficheros, su tamaño y su SHA-256. El Dockerfile tiene una etapa `embeddings-<clave>` por candidato, que descarga cada fichero con `ADD --checksum=sha256:…`: si la huella no coincide, el build falla. El argumento de construcción `EMBEDDINGS_MODEL_KEY` elige la etapa, y BuildKit solo construye, y solo descarga, esa.
- **Las etapas no se escriben a mano.** Las genera `deploy/embeddings_dockerfile.py` desde el fichero de fijado. Si cambia el fijado, `python3 deploy/embeddings_dockerfile.py --write` (en Windows, `uv run --no-project --python 3.12 python deploy/embeddings_dockerfile.py --write`). El job `lint · plataforma` del CI lo comprueba con `--check`.
- **Dónde queda.** En `/opt/kapataz/models/embeddings/<directorio>/` (`EMBEDDINGS_MODEL_DIR`), de root, con ficheros `0644` y directorios `0755`: el usuario 10001 lo lee y no lo puede cambiar. El build lo comprueba como el usuario 10001: el modelo que anuncia la imagen está en el fichero de fijado y su huella coincide.
- **Sin red.** La imagen fija `HF_HUB_OFFLINE=1`, `HF_HUB_DISABLE_TELEMETRY=1`, `TOKENIZERS_PARALLELISM=false` y `ORT_DISABLE_TELEMETRY=1` (onnxruntime 1.32 trae telemetría hacia Microsoft, huggingface_hub también tiene la suya, y la api y el worker tienen salida a internet; RNF-01), y `docker-compose.yml` los repite para la api, el worker y `kapataz-tools`. Nada se descarga al arrancar. `LocalEmbeddings` vuelve a comprobar la huella antes de cargar el modelo.
- **`EMBEDDINGS_MODEL` lo fija la imagen**, en la etapa del modelo que lleva, y no se pone en Compose ni en el `.env`: así la imagen nunca anuncia un modelo que no tiene. Solo se admite `EMBEDDINGS_MODEL=` vacío en el `.env`, que apaga los embeddings: la búsqueda va solo por texto. `deploy/check-compose-env.sh` lo comprueba en el CI y en cada despliegue y vuelta atrás, junto con el modo sin red.
- **Capas.** Las del modelo van debajo de las de la app: una versión nueva de Kapataz con el mismo modelo no repite sus cientos de MB en el disco del servidor.

Claves (la tabla completa, con tamaño y licencia, está en el bloque generado del Dockerfile):

| `EMBEDDINGS_MODEL_KEY` | `EMBEDDINGS_MODEL` | Dimensión | Ficheros |
|---|---|---|---|
| `paraphrase-multilingual-minilm-l12-v2` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | 384 | 252 MB |
| `jina-embeddings-v2-base-es` (por defecto, el de producción) | `jinaai/jina-embeddings-v2-base-es` | 768 | 644 MB |
| `potion-multilingual-128m` | `minishlab/potion-multilingual-128M` | 256 | 531 MB |

El modelo por defecto es jina, elegido en la fase 3 del Bloque 5 midiendo los tres (`docs/04-evaluacion-ia.md` §4.3; Borja, 02/12/2026). El de producción es siempre el valor por defecto del Dockerfile (`ARG EMBEDDINGS_MODEL_KEY`): `deploy.sh` no pasa otro, el job `imagen` del CI construye y prueba ese, y se cambia en un PR.

### 12.2 Cambiar de modelo

Cambiar de modelo, o de revisión, es reindexar, no migrar: cada vector guarda el modelo que lo calculó (`<nombre>@<revisión>`), y la búsqueda solo usa los del modelo en uso. Hasta reindexar, la búsqueda de una cuenta sigue solo por texto.

1. PR que cambia `ARG EMBEDDINGS_MODEL_KEY` en el Dockerfile.
2. Despliegue normal (sección 5).
3. Reindexado de cada cuenta con `kapataz-admin`, desde `kapataz-tools` (que tiene los mismos límites que el worker): `sh deploy/compose.sh run --rm kapataz-tools kapataz-admin reindex --account-id <uuid>`.

El reindexado incluye el histórico aprobado y los presupuestos enviados con la app. Al desplegar la migración 0020 (Bloque 7) hay que lanzarlo una vez en cada cuenta que ya tenga presupuestos enviados: los anteriores no se encuentran hasta entonces.

Una vuelta atrás a una imagen con otro modelo deja la búsqueda solo por texto hasta reindexar con ese modelo.

### 12.3 Construir con otro candidato en local

```sh
EMBEDDINGS_MODEL_KEY=paraphrase-multilingual-minilm-l12-v2 KAPATAZ_IMAGE_TAG=medir-minilm sh deploy/local-up.sh
# o solo la imagen:
docker build --build-arg EMBEDDINGS_MODEL_KEY=paraphrase-multilingual-minilm-l12-v2 -t kapataz:medir-minilm .
```

`docker-compose.local.yml` pasa `EMBEDDINGS_MODEL_KEY` al build solo si tiene valor (en `.env.local` o en la terminal); si no, vale el del Dockerfile. Borra las imágenes de medida al terminar (`docker image rm kapataz:medir-…`).

### 12.4 Medir el reindexado con los límites del worker

Decisión 9 del Bloque 5 (provisional hasta tener el servidor de referencia, Bloque 12): el reindexado completo de la demo se mide en el portátil, dentro del contenedor y con los límites de CPU y memoria del worker.

```sh
sh deploy/local-up.sh                       # imagen, base de datos, migraciones; después, la demo
sh deploy/measure-reindex.sh -- kapataz-admin reindex --account-id <uuid de la cuenta de la demo>
# con otro candidato, cada uno con su imagen:
KAPATAZ_IMAGE_TAG=medir-minilm sh deploy/measure-reindex.sh -- kapataz-admin reindex --account-id <uuid>
```

`measure-reindex.sh` ejecuta la orden en `kapataz-tools` con `run --rm`. Ese servicio tiene en `docker-compose.yml` los mismos límites que `kapataz-worker` (`x-kapataz-worker-resources`: 1 CPU, 2048 MiB y 256 procesos; reserva de 256 MiB), la misma imagen y el rol de la app, sujeto a RLS. Dentro del contenedor:

- lee los límites del cgroup (`cpu.max` y `memory.max`) y se niega a medir si no están;
- escribe el modelo de embeddings de la imagen;
- mide el tiempo de la orden, con la carga del modelo incluida, como en un reindexado desde cero;
- escribe la memoria máxima del contenedor (`memory.peak` del cgroup v2).

No usa una imagen que no exista: si falta, pide `local-up.sh`, para no medir una construida con otro modelo. El resultado se anota en la tabla de `docs/04-evaluacion-ia.md` (fase 3) y se repite en el servidor de referencia antes de la 1.0.0 (`docs/pendientes.md`).

### 12.5 Tamaño y memoria

Medido en local el 02/12/2026 con Docker Desktop 29.7 (WSL2): con MiniLM en la fase 2 y con jina, el modelo de producción, en la fase 4 del Bloque 5.

**Imagen** (suma de capas sin comprimir; entre paréntesis, comprimida):

| Imagen | Tamaño | Diferencia |
|---|---|---|
| `main` tras el Bloque 4, sin embeddings | 0,92 GB (302 MB) | |
| Con MiniLM (fase 2, provisional) | 1,29 GB (565 MB) | +252 MB del modelo, en capas propias y compartidas entre versiones; +122 MB de dependencias (fastembed, onnxruntime, tokenizers) en la capa de la app |
| **Con jina (la de producción)** | **1,68 GB (730 MB)** | +392 MB frente a MiniLM: el ONNX de jina pesa 641 MB (unos 360 MB comprimido) y el de MiniLM, 252 MB. Va en sus propias capas, debajo de la app |
| Etapa `ocr-test` con jina (solo CI) | 1,99 GB (825 MB) | las dependencias de desarrollo |

Docker Desktop con el almacén de containerd muestra «2,41 GB» en `docker image ls` porque suma la imagen comprimida y la descomprimida.

En el servidor la imagen se construye allí mismo (sección 1): el primer build con jina descarga de Hugging Face sus 644 MB, con la huella comprobada, y los siguientes reutilizan esas capas mientras no cambie el modelo. Hay que contar con unos 0,4 GB más de disco por la imagen y otro tanto por la caché de BuildKit.

**Memoria de jina cargado** (`LocalEmbeddings` en la imagen, sin red y de solo lectura; `load()`, 20 consultas y 64 fragmentos cortos, y VmRSS/VmHWM de `/proc/self/status`):

| Medida | Con los límites de la api (1,5 CPU, 1536 MiB) | Con los del worker (1 CPU, 2048 MiB) |
|---|---|---|
| RSS de Python antes de cargar | 32 MiB | 32 MiB |
| RSS con el modelo cargado | 746 MiB | 836 MiB |
| Pico (VmHWM) tras calcular | 890 MiB | 890 MiB |
| Pico del contenedor (`memory.peak`) | 854 MiB | 854 MiB |
| Carga (huella + ONNX) | 3,1 s | 3,2 s |
| Consulta, p50 y máximo de 20 | 31 y 41 ms | 31 y 38 ms |
| 64 fragmentos cortos | 2,2 s | 2,7 s |
| Veces en el límite del cgroup | 0 | 0 |

La RSS con el modelo cargado cambia de una ejecución a otra; el pico, no. jina añade al proceso unos 715 MiB cargado y unos 860 MiB de pico; MiniLM añadía 630 y 660. Para comparar:

- la api en reposo usa unos 130 MiB (`docker stats`);
- el modelo de spaCy de la seudonimización (`es_core_news_md`) añade unos 256 MiB;
- los tmpfs de subida de la api (`/tmp` 64 MiB y `/var/tmp` 192 MiB) cuentan en su límite cuando se llenan.

**Presupuesto de la api, estimado en el Bloque 5 (límite de entonces: 1536 MiB; Borja, 02/12/2026).** Lo sustituye la medida del Bloque 6, justo debajo: desde entonces, el límite es de 2048 MiB.

- **Con jina:** 130 MiB en reposo, más 715 del modelo, más hasta 256 de tmpfs: unos 1.100 MiB, con pico de 1.245.
- **Desde el Bloque 6,** cuando la api seudonimice el chat con spaCy, 256 MiB más: unos 1.356 MiB, con pico de 1.500. Quedan 36 MiB en el peor caso: cuatro subidas a la vez que llenan los tmpfs mientras se calcula una consulta. Hay que medirlo de nuevo con spaCy cargado en la api (Bloque 6).
- El job `imagen` del CI carga el modelo con `--memory 1g`, la parte del presupuesto de la api que le toca al modelo: un modelo que no cabe en 1 GiB solo, tampoco cabe en la api. Con jina, el contenedor llega a 855 MiB, sin tocar el límite.

**Medida del Bloque 6** (09/12/2026, fase 4; decisión D10). La api, con jina y spaCy cargados y turnos reales del chat, no cabe en 1536 MiB con margen: el peor caso medido llega a 1.518 MiB. **Pasa a 2048 MiB** (aprobado por Borja el 04/12/2026 para este caso), con unos 530 MiB de margen.

Método, en local y sin gasto (`LLM_BACKEND=fake`, sin `ANTHROPIC_API_KEY`; nunca la API de Claude):

1. Imagen de producción, con jina: `sh deploy/local-up.sh` (commit `39d3929`).
2. Datos: una base de datos desechable (`pgvector/pgvector:pg16` con los roles de `deploy/postgres-init`, base `kapataz_medir`) preparada con `uv run python tools/measure_agent.py preparar --embeddings-model jinaai/jina-embeddings-v2-base-es --cases <fichero inexistente>`: las demos del electricista y del albañil, 527 fragmentos con su vector de jina y un usuario en cada espacio. El contenedor se une a `kapataz-internal` solo mientras se mide.
3. Medida dentro del servicio `kapataz` de Compose, con sus límites, sus tmpfs y de solo lectura: `docker compose <las opciones de kapataz_local_compose> run --rm --no-deps -e DATABASE_URL=<la de kapataz_medir> -v <guion>:/measure:ro kapataz python /measure/<guion>.py`. El guion se niega a medir sin los límites del cgroup, sin `LLM_BACKEND=fake` o con una clave de Claude.
4. El guion construye la app real (`kapataz.bootstrap.build_container`) con dos cambios: el LLM es `FakeLlm` guionizado (la primera llamada de cada turno pide `buscar_trabajos_similares` y `pendientes_de_cobro`; la segunda responde con texto) y el seudonimizador es el de producción (`PresidioPseudonymizer`, spaCy `es_core_news_md`), no el `FakePseudonymizer` de `LLM_BACKEND=fake`, que no carga spaCy. Los turnos van por `StreamChatReply`, el caso de uso de `POST /api/chat`.
5. Fases: la app construida; el primer turno, que carga spaCy (primera seudonimización) y jina (primera búsqueda); 12 turnos seguidos, alternando las dos cuentas, con uno de cada tres de 3.990 caracteres con nombres, direcciones y teléfonos inventados; 4 turnos a la vez, tres veces; y otra vez 4 a la vez, tres veces, con los dos tmpfs llenos hasta `ENOSPC` (192 + 64 MiB): cuatro subidas a la vez. La ingesta, en la api, solo ocupa ese tmpfs (la lectura, el OCR y el indexado son del worker). En el peor caso en frío, los tmpfs se llenan antes del primer turno.
6. Un hilo lee `memory.current` del cgroup cada 10 ms; en cada fase, `memory.peak`, `memory.stat` (`anon`, `shmem`) y VmRSS/VmHWM de `/proc/self/status`; al final, `memory.events`.
7. Comprobación: `agent_steps` de `kapataz_medir`, que cada `buscar_trabajos_similares` se ejecutó con filas. Ojo con el límite de 60 búsquedas por cuenta y hora (`SEARCHES_PER_HOUR`): cada ejecución hace 37, repartidas entre las dos cuentas. Una quinta ejecución seguida tocó el límite, la búsqueda no llegó a cargar jina y se descartó; se repitió con las demos preparadas de nuevo.

Cifras (MiB; del contenedor, salvo VmHWM, que es del proceso):

| Medida | 1 | 2 | 3 (frío) | 4 (frío) | 5 (frío, con 2048 MiB) |
|---|---|---|---|---|---|
| App construida, sin modelos | 127 | 129 | 128 | 128 | 127 |
| Carga de spaCy y jina en el primer turno | 8,2 s | 7,6 s | 8,0 s | 7,5 s | 7,7 s |
| Base con los dos modelos cargados, sin tmpfs | 1.157 | 1.231 | 1.245 | 1.228 | 1.175 |
| Pico de los turnos, sin tmpfs | 1.231 (al cargar) | 1.246 | — | — | — |
| **Pico con los tmpfs llenos** | **1.428** | **1.504** | **1.518** | **1.504** | **1.487** |
| Pico del proceso (VmHWM) | 1.287 | 1.289 | 1.304 | 1.288 | 1.283 |
| Margen frente a 1536 MiB | 108 | 32 | 18 | 32 | 49 |
| Veces en el límite (`memory.events`) | 0 | 0 | 0 | 0 | 0 |

- **Reposo de la api real** (uvicorn, tras `local-up.sh`, sin ningún turno): 137 MiB de `memory.current`, 132 MiB en `docker stats` y 149 MiB de VmRSS.
- **spaCy y jina juntos añaden 1.030-1.120 MiB** a la app en reposo; la estimación del Bloque 5 era de 970 (715 + 256). Como en el Bloque 5, la memoria con los modelos cargados cambia de una ejecución a otra, hasta 90 MiB.
- **El pico es la carga de los modelos**, unos 75-100 MiB por encima de la base. Los turnos, seguidos o cuatro a la vez, apenas suben 15 MiB: la seudonimización y el embedding de la consulta van cada uno en su ejecutor de 1 hilo.
- **El peor caso** son los tmpfs llenos mientras se cargan los modelos o se calculan turnos: 1.487-1.518 MiB, a 18-49 MiB de 1536. No hubo OOM, pero ese margen es menor que la variación entre ejecuciones.
- **Con 2048 MiB** (ejecución 5): las mismas cifras, sin presión, y 530-620 MiB de margen sobre el peor caso medido.
- El guion de medida no se versiona; el método es este. Se repite en el servidor de referencia (Bloque 12).
- **Subidas de fotos** (Bloque 9b, 26/12/2026; medido solo el caso de uso `ImportPhotos`, sin HTTP ni modelos): una subida de 5 fotos de 8 MiB añade 80 MiB anónimos, y cuatro a la vez, 275. Sumados al peor caso de arriba (1.518 MiB, con los tmpfs llenos), unos 1.793: caben en 2048, con unos 255 MiB de margen. Es una suma, no una medida conjunta.

**Presupuesto del worker (límite: 2048 MiB desde el 02/12/2026; antes, 1536).** El worker procesa una tarea cada vez (`concurrency=1`), pero lo que carga se queda: jina, desde el primer indexado, y spaCy, desde la primera importación.

- **Indexar** (medido, sin spaCy, con los fragmentos de uno en uno y sin la arena de onnxruntime): el proceso llega a 994 MiB (VmHWM) y el contenedor, a 956 MiB. Es el pico de la carga del modelo: el cálculo no lo supera.
- **Lo que se queda tras indexar,** con el modelo aún cargado: 872-895 MiB de RSS (816-837 anónimos), casi lo mismo que jina recién cargado. En el worker, que no se reinicia entre tareas, esa es la base desde el primer indexado. Antes de la fase 4 eran 1.423-1.452 MiB (1.367-1.395 anónimos): onnxruntime se quedaba en su arena la memoria del lote más grande.
- **Importar con OCR después de indexar** (estimado, no medido): esos 895 MiB, más spaCy (256 MiB), más el proceso aislado que abre el PDF (128 MiB con las muestras; su límite es de 512 MiB de memoria virtual) y Tesseract: unos 1,3 GB con las muestras. Con un PDF que agote el límite del proceso aislado, unos 1,7 GB: cabe, con unos 380 MiB de margen. Antes eran 1,85 y 2,2 GB: con ese PDF, OOM.
- **Con fotos** (Bloque 9b, medido el 26/12/2026 en la imagen, con 1 CPU y 2048 MiB; jina y spaCy cargados, 1.069 MiB anónimos de base): convertir y leer un documento de 5 fotos lleva el contenedor a 1.338 MiB (JPEG de 12 Mpx y 7,9 MiB), 1.371 (JPEG de 48 Mpx) y **1.459** (PNG de 49 Mpx, el peor caso). Quedan 589 MiB de margen, sin tocar el límite.
- **Tesseract con páginas hostiles** (26/12/2026, sobre la imagen; memoria virtual del proceso, cortado a los 62 s): 319 MiB con una foto de 9 Mpx llena de texto diminuto, 351 con un escaneado de 40 Mpx lleno de texto normal y **1.123** con uno de 40 Mpx lleno de texto diminuto. Sumado a la base, ese último pasaba del límite del worker. Desde la fase 3c, Tesseract corre con 512 MiB como máximo (`RLIMIT_AS`): el peor caso queda en unos 1.581 MiB, y el OCR falla en vez del worker.
- **Se revisa** con la medida en el servidor de referencia (sección 12.4) y con Whisper (Bloque 9). Si entonces no cabe, el indexado puede ir a un proceso hijo, como el PDF: devolvería también los 836 MiB del modelo, a cambio de cargarlo (unos 2-3 s) en cada tarea.

**Por qué el indexado retenía memoria y cómo se corrigió** (Borja, 02/12/2026: lotes más pequeños y sin la arena; el proceso hijo, solo si no bastaba). Medido con la imagen de jina y el método de la sección 12.4, en una base propia con la demo cargada (`measure_retrieval.py --model none`), dentro del mismo proceso que reindexa y con el modelo aún cargado, como en el worker. Demo del electricista, 1 CPU y 2048 MiB:

| `LocalEmbeddings` | Reindexado | Pico del proceso (VmHWM) | RSS tras indexar (anónima) | Pico del contenedor |
|---|---|---|---|---|
| Lotes de 32, con arena (antes) | 81,7 s | 1.436 MiB | 1.436 (1.379) MiB | 1.405 MiB |
| Lotes de 32, sin arena | 112,3 s | 1.318 MiB | 889 (832) MiB | 1.276 MiB |
| De uno en uno, con arena | 23,7 s | 994 MiB | 914 (857) MiB | 956 MiB |
| **De uno en uno, sin arena (ahora)** | **22,3-26,2 s** | **994 MiB** | **872-873 (816) MiB** | **956 MiB** |

- **El lote era el problema.** Cada documento manda junto su fragmento de documento (hasta 471 tokens en la demo) y sus líneas (18 tokens de mediana). En un lote, ONNX rellena cada texto hasta el más largo, y la atención crece con el cuadrado de esa longitud: casi todo el cálculo y la memoria eran relleno. De uno en uno, el reindexado es casi 4 veces más rápido, y el pico lo marca el fragmento más largo, que el tokenizador de jina corta en 512 tokens.
- **La arena retenía el pico.** Con los lotes de 32, `malloc_trim` solo devolvía 19 MiB (de 1.436 a 1.417): no era el `malloc` de glibc, sino la arena de onnxruntime. Sin ella, la memoria vuelve al terminar cada cálculo.
- **Los vectores no cambian:** los 271 fragmentos del electricista dan exactamente los mismos vectores en lotes de 32 y de uno en uno (diferencia máxima 0), y las métricas de las 60 consultas de desarrollo son las mismas (híbrida 0,8497).
- **Peor caso del troceado** (un fragmento de documento de 2.000 caracteres y 50 líneas de 1.000, sin palabras reconocibles, todos cortados a 512 tokens): de uno en uno y sin arena, el proceso no pasa del pico de la carga (888 MiB) y se queda en 778; con arena, en 946. Con los lotes de 32 de antes, vectorizar seguidos los fragmentos de la demo llevó el contenedor a 1.981 MiB, a 67 del límite.
- **La consulta no cambia:** es un solo texto. Con los límites de la api, el embedding de la consulta tarda lo mismo con la arena y sin ella (p50 de 30,7-31,5 ms frente a 30,6-32,6 ms, en 35 medidas tras 5 de calentamiento), así que la api usa el mismo ajuste.
- **No hace falta el proceso hijo:** tras indexar, el worker retiene 37-59 MiB por encima de jina recién cargado (836 MiB), y con el peor PDF del OCR quedan unos 380 MiB de margen. Un proceso hijo solo devolvería además el propio modelo.

**Reindexado con jina y los límites del worker** (2048 MiB, 1 CPU; base de datos propia, desechable; demo con el troceado con contexto; tiempo de `kapataz-admin reindex` con la carga del modelo). Desde la fase 4, con los fragmentos de uno en uno y sin la arena de onnxruntime:

| Demo | Documentos | Fragmentos | Tiempo de la orden | Pico del contenedor | Pico del proceso (VmHWM) | Veces en el límite | Antes (lotes de 32, con arena) |
|---|---|---|---|---|---|---|---|
| Electricista | 45 | 271 | 28,4-30,1 s (tres ejecuciones) | 955-956 MiB | 994 MiB | 0 | 85,4-88,5 s; 1.410-1.452 MiB |
| Albañil | 39 | 256 | 32,0-32,2 s (tres ejecuciones) | 956 MiB | 994 MiB | 0 | 108,8-125,2 s; 1.417-1.422 MiB |

Estas cifras son del histórico solo. Desde el Bloque 7 el reindexado incluye también los presupuestos enviados (25 más en la demo del electricista), así que tardará más; se mide de nuevo en el Bloque 12.

Las dos demos quedan muy por debajo de 2 min en el portátil; el umbral cuenta en el servidor de referencia (Bloque 12). El tiempo lo marca la CPU: antes, con 1536 MiB, el reindexado tardaba lo mismo que con 2048 y el contenedor tocaba el límite 704 veces, liberando caché, sin OOM (`evals/retrieval/results/contenedor-reindexado-troceado-con-contexto-20261202.json`).

**Fase 3: los tres candidatos** (02/12/2026; `docs/04-evaluacion-ia.md` §7.3), con los límites de entonces (api y worker en 1536 MiB):

| Modelo | Lo que añade cargado | Pico (VmHWM) | Presupuesto de la api con spaCy |
|---|---|---|---|
| MiniLM | 630 MiB | 660 MiB | 1.272 MiB (pico 1.302) |
| jina | 714 MiB | 859 MiB | 1.356 MiB (pico 1.501), con 35 MiB de margen |
| potion | 1.092 MiB | 1.250 MiB | 1.734 MiB: no cabe |

El pico (`memory.peak`) del reindexado con 1536 MiB fue de 0,86-0,92 GB con MiniLM, 1,42-1,43 GB con potion y 1,50-1,51 GB con jina, con la caché de página del fichero del modelo incluida.

## 13. Modelo de Whisper y `kapataz-voz`

El dictado (ADR-011, Bloque 9) se transcribe en nuestro servidor con faster-whisper, en un contenedor propio, `kapataz-voz`, con la misma imagen (D1 de la propuesta 03): un worker de procrastinate que solo atiende la cola «transcripcion», de una tarea en una, con el modelo cargado al arrancar.

### 13.1 El modelo va dentro de la imagen

- **Igual que los embeddings (sección 12.1).** `backend/src/kapataz/infrastructure/speech/pinned_models.toml` fija cada candidato con su repositorio, la revisión, los ficheros, su tamaño y su SHA-256. El Dockerfile tiene una etapa `speech-<nombre>` por candidato, que descarga cada fichero con `ADD --checksum=sha256:…`, y el argumento de construcción `VOICE_MODEL` elige cuál: BuildKit solo construye, y solo descarga, esa.
- **Las etapas las genera `deploy/speech_dockerfile.py`** desde el fichero de fijado: `python3 deploy/speech_dockerfile.py --write` (en Windows, `uv run --no-project --python 3.12 python deploy/speech_dockerfile.py --write`). El job `lint · plataforma` lo comprueba con `--check`.
- **Dónde queda.** La etapa final copia de la elegida `/opt/kapataz/models/speech/` (`VOICE_MODEL_DIR`), de root, con ficheros `0644` y directorios `0755`, debajo de las capas de la app. La misma clave se queda en `ENV VOICE_MODEL`: la imagen nunca anuncia un modelo que no lleva. El build comprueba la huella como el usuario 10001, y `FasterWhisper` la vuelve a comprobar al arrancar.
- **Todos los contenedores llevan el modelo**, porque la imagen es una, pero solo lo carga `kapataz-voz` (`VOICE_BACKEND=whisper`); la api y el worker se quedan en `fake` y no importan faster-whisper.
- **Sin red.** `kapataz-voz` solo está en `kapataz-internal`, que no sale a internet, y lleva `HF_HUB_OFFLINE=1` y el resto de variables sin red de la sección 12.1. Si algo intentara descargar, fallaría.
- **El job `imagen` del CI** construye el modelo por defecto y pasa dentro de la imagen, sin red y con 1 CPU y el límite de `kapataz-voz`, las pruebas LLM03 de Whisper: carga el modelo, el vocabulario de oficio cabe en su prompt y el silencio no da texto.

| `VOICE_MODEL` | Repositorio | Ficheros |
|---|---|---|
| `base` (por defecto, provisional) | `Systran/faster-whisper-base` | 148 MB |
| `small` | `Systran/faster-whisper-small` | 486 MB |
| `large-v3-turbo` | `dropbox-dash/faster-whisper-large-v3-turbo` | 1.622 MB |

`base` es el valor por defecto mientras no se midan los tres con las grabaciones (D10; Borja, 22/12/2026). Borja cerró el Bloque 9 sin la medida, que se hace antes de la 1.0.0 (excepción aprobada el 23/12/2026, `docs/pendientes.md`). `base` es el que menos engorda la imagen y el CI. El definitivo lo elige Borja con las cifras de WER y de tiempo.

### 13.2 Cambiar de modelo

1. PR que cambia `ARG VOICE_MODEL` en el Dockerfile y, si hace falta, el límite de memoria de `kapataz-voz` en `docker-compose.yml` y `--memory` en el paso de Whisper del job `imagen` (sección 13.5).
2. Despliegue normal (sección 5).

No hay nada que reindexar: el texto transcrito no guarda el modelo y el audio no se conserva.

### 13.3 Construir con otro candidato en local

```sh
VOICE_MODEL=small KAPATAZ_IMAGE_TAG=medir-voz-small sh deploy/local-up.sh
# o solo la imagen:
docker build --build-arg VOICE_MODEL=small -t kapataz:medir-voz-small .
```

`docker-compose.local.yml` pasa `VOICE_MODEL` al build solo si tiene valor (en la terminal o en `.env.local`); si no, vale el del Dockerfile. Borra las imágenes de medida al terminar.

### 13.4 Configuración y audio en memoria

- **`kapataz-voz` no recibe el `.env`** (sección 1): solo `APP_ENV`, `DATABASE_URL`, `VOICE_BACKEND=whisper`, `VOICE_AUDIO_DIR`, `VOICE_MODEL_DIR`, `VOICE_CPU_THREADS` y las variables sin red. Su configuración (`VoiceWorkerSettings`) no pide nada más.
- **Hilos.** `VOICE_CPU_THREADS` igual a las CPU del contenedor (1): con más, CTranslate2 se frena solo.
- **Audio.** El volumen `kapataz-audio` es un tmpfs de 64 MiB, del usuario 10001 y con modo `0700`, que solo montan la api (que escribe el audio subido) y `kapataz-voz` (que lo lee y lo borra), en `/run/kapataz-audio` (`VOICE_AUDIO_DIR`). Caben unas 33 grabaciones de 60 s en cola. Si tras el audio quedarían menos de 2 MiB libres (lo que ocupa el más largo), o la escritura da `ENOSPC`, la subida responde 503 `voz-ocupada` con `Retry-After: 30` y no se crea nada (S9-02); cancelar borra el audio al momento. Como mucho se leen 4 subidas a la vez, 2 por cuenta (S9-07). Lo que ocupa cuenta en la memoria de la api, que tiene unos 530 MiB de margen. Docker lo monta al arrancar el primer contenedor que lo usa y se vacía al parar el último.
- **Swap.** Un tmpfs puede ir a la swap del anfitrión si falta memoria. En el servidor de referencia se comprueba en el Bloque 12 que no hay swap o que va cifrada.
- `deploy/check-compose-env.sh` comprueba todo lo de esta sección en el CI, en cada despliegue y en cada vuelta atrás: lo que recibe `kapataz-voz`, su red, que la api y `kapataz-voz` montan el mismo tmpfs en la misma ruta y que nadie más lo monta.

### 13.5 Memoria y CPU

`kapataz-voz` tiene 1 CPU (la de la medida provisional de RNF-14, D10) y 1024 MiB, con una reserva de 128 MiB.

**Medida de la fase 2.3** (22/12/2026, portátil). Contenedor con 1 CPU, sin red, de solo lectura y sin límite de memoria efectivo (3 GiB), que importa el arranque de la app, carga el modelo con su huella y transcribe, con el vocabulario de oficio, dos audios de 59,5 s y uno de 30 s de voz sintética (la voz en español de Windows leyendo las frases de `evals/speech/`). La voz sintética no sirve para el WER ni para RNF-14, que se miden en la fase 2.2b con las grabaciones; sí para la memoria y como orientación del tiempo:

| Modelo | Carga | En reposo, cargado (contenedor) | Pico del contenedor (`memory.peak`) | Pico del proceso (VmHWM) | 30 s de audio | 59,5 s de audio |
|---|---|---|---|---|---|---|
| `base` | 0,6 s | 257 MiB | 460 MiB | 526 MiB | 3,8 s | 7,6 s |
| `small` | 3,0 s | 1.115 MiB | 1.493 MiB | 911 MiB | 12,2-12,8 s | 18,2-21,0 s |
| `large-v3-turbo` | 5,8 s | 2.422 MiB | 3.114 MiB | 1.766 MiB | 17,9 s | 46,4-48,3 s |

El contenedor cuenta la caché de página del fichero del modelo, que el kernel devuelve cuando falta memoria; lo que manda es el pico del proceso. Con `small` y el límite de 1024 MiB, la misma prueba terminó sin OOM, pero el contenedor estuvo en el límite (pico del proceso, 921 MiB): no deja margen. Límite que corresponde a cada modelo, con unos 500 MiB sobre el pico del proceso:

| Modelo | Límite de `kapataz-voz` |
|---|---|
| `base` | 1024 MiB (el actual) |
| `small` | 1536 MiB |
| `large-v3-turbo` | 2304 MiB; con 1 CPU, 30 s de voz sintética tardan 17,9 s, por encima de los 15 s de RNF-14 |

De punta a punta con la pila local y `base` (subida por la api, tmpfs, cola, `kapataz-voz` y consulta cada segundo), 59,5 s de audio dieron el texto en 10,3 s, con 9,2 s de tarea; el tmpfs quedó vacío y el log no lleva el texto. En marcha, tras transcribir, `kapataz-voz` ocupaba 411 MiB.
