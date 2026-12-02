# Despliegue de Kapataz

Procedimiento de despliegue en producción (`https://kapataz.kodigolab.es`) y en local, según ADR-014. Hasta cerrar el Bloque 12 solo se usa en local: el primer despliegue en el servidor se hace en ese bloque (plan maestro, §1.5). Este documento es la única guía para desplegar: la Fase 0 del plan de verificación exige poder montar un servidor vacío siguiendo solo `docs/operacion/`.

## 1. Qué se despliega

| Pieza | Qué es | Redes | Puertos publicados |
|---|---|---|---|
| `kapataz` | api (FastAPI + build de Vue), `uvicorn` en `0.0.0.0:8000` | `kapataz-internal`, `kapataz-egress`, `kronoqr-app` | ninguno |
| `kapataz-worker` | `python -m kapataz.worker` | `kapataz-internal`, `kapataz-egress` | ninguno |
| `kapataz-db` | `pgvector/pgvector:pg16`, fijada por digest | `kapataz-internal` | ninguno |
| `kapataz-tools` | misma imagen; solo con `run --rm`: `kapataz-admin`, con el rol de la app y los límites del worker | `kapataz-internal` | ninguno |
| `kapataz-migrate` | misma imagen; solo con `run --rm` desde `deploy.sh` y `local-up.sh`: `alembic upgrade head` con el rol propietario | `kapataz-internal` | ninguno |

- **Redes:**
  - `kapataz-internal` es `internal: true`: no tiene salida a internet y solo la ven nuestros servicios.
  - `kapataz-egress` da salida a internet a la api y al worker (API de Claude, SMTP).
  - `kronoqr-app` es la red del nginx de KronoQR. Es externa: la crea KronoQR, y solo se une `kapataz`.
- **Volúmenes:** `kapataz-db-data` (PostgreSQL) y `kapataz-uploads` (ficheros, en `/data/uploads`). Tienen nombre fijo y no dependen del nombre del proyecto.
- **Imagen:** `kapataz:<commit>` hasta la 1.0.0 y `kapataz:<versión>` después (ADR-032). Se construye en el propio servidor y nunca se descarga de un registro (`pull_policy: never`). Nunca se usa `latest`. Lleva dentro un modelo de embeddings, de solo lectura, que se carga sin red (sección 12).
- **Roles de PostgreSQL** (`deploy/postgres-init/10-roles.sh`, se ejecuta al crear el volumen):
  - `kapataz_owner` es propietario de la base de datos y del esquema; ejecuta las migraciones.
  - `kapataz_app` es el rol de la aplicación, sin `BYPASSRLS`, sin propiedad de tablas y sin permiso para crear objetos.
- **Secretos:** solo en `/opt/kapataz/.env`, con permisos 600. Compose lo usa para interpolar `docker-compose.yml` y lo pasa a los contenedores de la app, con estas diferencias:
  - `kapataz`, `kapataz-worker` y `kapataz-tools` reciben `DATABASE_URL` (rol `kapataz_app`) y el resto de la configuración de la app. Las tres contraseñas de PostgreSQL y `DATABASE_MIGRATION_URL` les llegan vacías: nunca tienen credenciales de `kapataz_owner`, que no está sujeto a RLS (ADR-024).
  - `kapataz-migrate` no recibe `.env` ni el volumen de ficheros: solo `DATABASE_MIGRATION_URL`, la URL de `kapataz_owner`, que `docker-compose.yml` compone con `KAPATAZ_OWNER_DB_PASSWORD` y que Alembic lee del entorno. Esa URL no va en `.env`. Ni la clave de sesión ni la de la API de Claude llegan al contenedor que tiene el rol propietario.
  - `kapataz-db` no recibe `.env`: solo sus tres contraseñas.
  - Lo comprueba `sh deploy/check-compose-env.sh` (reglas en `deploy/check_compose_env.py`) en el CI, en modo local y en modo producción; `deploy.sh` en cada despliegue, con el `.env` real, antes de la copia y de las migraciones, y `rollback.sh` antes de cada vuelta atrás. Los scripts de `deploy/` usan siempre `/opt/kapataz/.env`, tanto para la comprobación como para `docker compose`: un `KAPATAZ_ENV_FILE` o un `COMPOSE_ENV_FILES` que traiga la terminal no tiene efecto. Del mismo modo, el proyecto de Compose es siempre `kapataz` (`--project-name`), en producción y en local: un `COMPOSE_PROJECT_NAME` en la terminal o en el `.env` no crea una segunda pila sobre los mismos volúmenes. En el servidor no hace falta jq ni python3: con `KAPATAZ_CHECK_IMAGE=kapataz:<etiqueta>` usa el Python de la imagen, en un contenedor sin red. Nunca imprime ningún valor. A mano: `KAPATAZ_CHECK_IMAGE=kapataz:"$(cat .deploy/current)" sh deploy/check-compose-env.sh production .env`.

## 2. Entorno local

Requisitos: Docker Desktop (o Docker Engine con Compose v2) y Git Bash en Windows.

```sh
cp .env.local.example .env.local   # la primera vez; solo datos sintéticos
sh deploy/local-up.sh              # construye, migra y arranca; espera a los health checks
```

La app queda en `http://localhost:8000`. `deploy/local-up.sh` crea la red `kronoqr-app` vacía si no existe, para que el Compose sea el mismo que en el servidor.

`docker-compose.local.yml` se usa siempre de forma explícita, nunca con el nombre de override automático de Compose:

```sh
docker compose --env-file .env.local -f docker-compose.yml -f docker-compose.local.yml ps
docker compose --env-file .env.local -f docker-compose.yml -f docker-compose.local.yml logs -f kapataz
docker compose --env-file .env.local -f docker-compose.yml -f docker-compose.local.yml down      # -v borra los datos
```

En local, la api publica `127.0.0.1:8000` y usa `APP_ENV=local`, `COOKIE_SECURE=false` y `EMAIL_BACKEND=fake`. Los contenedores reciben lo mismo que en producción (sección 1): solo `kapataz-migrate` tiene la URL de `kapataz_owner`. Un `.env.local` copiado de una plantilla anterior aún lleva la línea `DATABASE_MIGRATION_URL`; se puede borrar, y mientras tanto `kapataz`, `kapataz-worker` y `kapataz-tools` la reciben vacía, y `kapataz-migrate` no lee el `.env.local`.

### 2.1 HTTPS en la red local

Para entrar desde un móvil real por HTTPS (criterio de terminado del Bloque 1), usa `sh deploy/local-up.sh --https <IP del portátil>`. Añade el proxy `kapataz-local-tls`, un nginx sin root con la configuración de la sección 10 y un certificado de mkcert, en `https://<IP>:8443`. La guía completa, con la instalación de mkcert, el certificado en Android y en iPhone y el cortafuegos de Windows, está en [https-local.md](https-local.md).

Ese modo usa el perfil `https` de Compose: para pararlo todo, añade `--profile https` a `down`.

> En Windows, los `.sh` deben tener finales de línea LF. Con `core.autocrlf=true`, Git los convierte a CRLF al hacer checkout y PostgreSQL no puede ejecutar el script de inicio. Lo evita un `.gitattributes` con `*.sh text eol=lf`.

## 3. Requisitos del servidor

- VPS de la UE con KronoQR. Su nginx (`kronoqr-nginx-1`) ocupa los puertos 80 y 443 y está en la red `kronoqr-app`.
- Docker Engine con el plugin Compose v2 (2.24 o posterior), `git` y `age` (`apt install age`), para las copias cifradas.
- Un usuario de despliegue con acceso por clave SSH y en el grupo `docker`. No se despliega como root.
- Cortafuegos con solo 22, 80 y 443 abiertos. Kapataz no publica ningún puerto.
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

- Cada contraseña y la `SECRET_KEY` con `openssl rand -hex 32`. Solo letras y números: van dentro de URL, y Compose interpreta el carácter `$`.
- `FORWARDED_ALLOW_IPS` con la subred real de `kronoqr-app` (se espera `172.18.0.0/16`). Se comprueba con:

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

En el primer despliegue no hay copia, porque la base de datos aún no existe. `kapataz-db` se crea, `10-roles.sh` crea los roles y después se aplican las migraciones.

### 4.4 nginx

El administrador añade el bloque de la sección 10. Hasta entonces, el health check de `deploy.sh` ya comprueba la app desde `kronoqr-app`, pero no por HTTPS.

### 4.5 Cuenta de cortesía

Mientras queden pendientes legales, el registro está cerrado (RN-13). Las cuentas de demostración se crean con `kapataz-admin`:

```sh
cd /opt/kapataz
sh deploy/compose.sh run --rm kapataz-tools kapataz-admin create-user --email persona@example.com
```

`kapataz-tools` solo está en `kapataz-internal`: llega a la base de datos, pero no a internet ni a `kronoqr-app`. Usa el rol de la app (`kapataz_app`), como la api; sin argumentos, muestra la ayuda de `kapataz-admin`. No ejecuta migraciones: eso es `kapataz-migrate`.

## 5. Despliegue normal

Antes de desplegar, en local:

1. El PR está integrado en `main` con el CI en verde.
2. Ese mismo commit se ha probado con `sh deploy/local-up.sh`.
3. Desde la 1.0.0, además, la migración se ha probado sobre una copia de producción restaurada en local (sección 7.3).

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
5. Ejecuta `alembic upgrade head` con `kapataz-migrate`. Si falla, no despliega y la versión anterior sigue en marcha.
6. `up -d` de `kapataz` y `kapataz-worker` con la nueva etiqueta, y espera a sus health checks.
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

`rollback.sh` deja el árbol en el commit de esa etiqueta y, antes de parar nada, pasa `deploy/check-compose-env.sh` sobre su `docker-compose.yml` y el `.env` real. Usa la comprobación del commit en marcha, copiada antes del checkout, y no la de la etiqueta destino, que puede ser más laxa o no existir. Si `kapataz_owner` llegara a otro servicio que no sea `kapataz-db` o `kapataz-migrate`, vuelve al commit anterior, apunta `rollback-rechazado` en `.deploy/history` y no toca la versión en marcha. Si pasa, recrea solo `kapataz` y `kapataz-worker`, con la misma espera de health checks y la comprobación desde `kronoqr-app`. La base de datos no se toca. Si la etiqueta destino no queda sana, vuelve a la que estaba.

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
sh deploy/compose.sh stop kapataz kapataz-worker
# Copia el .dump.age al portátil, descífralo allí y súbelo por un canal seguro;
# la clave privada nunca va al servidor.
sh deploy/compose.sh exec -T kapataz-db \
  pg_restore --username=postgres --dbname=kapataz --clean --if-exists --exit-on-error < kapataz.dump
sh deploy/compose.sh up -d --wait kapataz kapataz-worker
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
| IP real del cliente | `tests/e2e_api/test_transporte.py` contra producción (ADR-014, `qa-testing`) | La api ve la IP pública del portátil, no `172.18.x.x`. Los logs no registran la IP, porque es un dato personal |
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
- **`502` en nginx:** `kapataz` no está sano o no está en `kronoqr-app`. Revisa `sh deploy/compose.sh ps` y `docker network inspect kronoqr-app`.
- **La búsqueda va solo por texto** (log `embeddings_modelo_no_disponible`, con el modelo y el tipo de error): el modelo de la imagen no carga. Si el motivo es `EmbeddingModelUnavailableError`, falta un fichero o su huella no es la del fijado; la imagen está dañada o `EMBEDDINGS_MODEL_DIR` apunta a otro sitio, y se reconstruye. Si es otro, suele ser memoria: compara `docker stats` con el límite (sección 12.5). El fallo se recuerda hasta reiniciar el contenedor.
- **`deploy/check-compose-env.sh`: «EMBEDDINGS_MODEL lo fija la imagen»:** el `.env` tiene una línea `EMBEDDINGS_MODEL=`. Bórrala: el modelo se elige al construir la imagen (sección 12).
- **La IP de todos los clientes es `172.18.x.x`:** `FORWARDED_ALLOW_IPS` no coincide con la subred de `kronoqr-app`, o nginx no envía `X-Forwarded-For`. uvicorn 0.54.0, fijado en `backend/pyproject.toml`, admite rangos CIDR en esa opción.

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
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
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
- **Sin red.** La imagen fija `HF_HUB_OFFLINE=1`, `TOKENIZERS_PARALLELISM=false` y `ORT_DISABLE_TELEMETRY=1` (onnxruntime 1.32 trae telemetría hacia Microsoft, y la api y el worker tienen salida a internet; RNF-01), y `docker-compose.yml` los repite para la api, el worker y `kapataz-tools`. Nada se descarga al arrancar. `LocalEmbeddings` vuelve a comprobar la huella antes de cargar el modelo.
- **`EMBEDDINGS_MODEL` lo fija la imagen**, en la etapa del modelo que lleva, y no se pone en Compose ni en el `.env`: así la imagen nunca anuncia un modelo que no tiene. Solo se admite `EMBEDDINGS_MODEL=` vacío en el `.env`, que apaga los embeddings: la búsqueda va solo por texto. `deploy/check-compose-env.sh` lo comprueba en el CI y en cada despliegue y vuelta atrás, junto con el modo sin red.
- **Capas.** Las del modelo van debajo de las de la app: una versión nueva de Kapataz con el mismo modelo no repite sus cientos de MB en el disco del servidor.

Claves (la tabla completa, con tamaño y licencia, está en el bloque generado del Dockerfile):

| `EMBEDDINGS_MODEL_KEY` | `EMBEDDINGS_MODEL` | Dimensión | Ficheros |
|---|---|---|---|
| `paraphrase-multilingual-minilm-l12-v2` (por defecto, provisional) | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | 384 | 252 MB |
| `jina-embeddings-v2-base-es` | `jinaai/jina-embeddings-v2-base-es` | 768 | 644 MB |
| `potion-multilingual-128m` | `minishlab/potion-multilingual-128M` | 256 | 531 MB |

El modelo por defecto es provisional hasta la fase 3 del Bloque 5, que elige uno midiendo los tres (`docs/04-evaluacion-ia.md` §4.3). El de producción es siempre el valor por defecto del Dockerfile (`ARG EMBEDDINGS_MODEL_KEY`): `deploy.sh` no pasa otro, y se cambia en un PR.

### 12.2 Cambiar de modelo

Cambiar de modelo, o de revisión, es reindexar, no migrar: cada vector guarda el modelo que lo calculó (`<nombre>@<revisión>`), y la búsqueda solo usa los del modelo en uso. Hasta reindexar, la búsqueda de una cuenta sigue solo por texto.

1. PR que cambia `ARG EMBEDDINGS_MODEL_KEY` en el Dockerfile.
2. Despliegue normal (sección 5).
3. Reindexado de cada cuenta con `kapataz-admin`, desde `kapataz-tools` (que tiene los mismos límites que el worker): `sh deploy/compose.sh run --rm kapataz-tools kapataz-admin reindex --account-id <uuid>`.

Una vuelta atrás a una imagen con otro modelo deja la búsqueda solo por texto hasta reindexar con ese modelo.

### 12.3 Construir con otro candidato en local

```sh
EMBEDDINGS_MODEL_KEY=jina-embeddings-v2-base-es KAPATAZ_IMAGE_TAG=medir-jina sh deploy/local-up.sh
# o solo la imagen:
docker build --build-arg EMBEDDINGS_MODEL_KEY=jina-embeddings-v2-base-es -t kapataz:medir-jina .
```

`docker-compose.local.yml` pasa `EMBEDDINGS_MODEL_KEY` al build solo si tiene valor (en `.env.local` o en la terminal); si no, vale el del Dockerfile. Borra las imágenes de medida al terminar (`docker image rm kapataz:medir-…`).

### 12.4 Medir el reindexado con los límites del worker

Decisión 9 del Bloque 5 (provisional hasta tener el servidor de referencia, Bloque 12): el reindexado completo de la demo se mide en el portátil, dentro del contenedor y con los límites de CPU y memoria del worker.

```sh
sh deploy/local-up.sh                       # imagen, base de datos, migraciones; después, la demo
sh deploy/measure-reindex.sh -- kapataz-admin reindex --account-id <uuid de la cuenta de la demo>
# con otro candidato, cada uno con su imagen:
KAPATAZ_IMAGE_TAG=medir-jina sh deploy/measure-reindex.sh -- kapataz-admin reindex --account-id <uuid>
```

`measure-reindex.sh` ejecuta la orden en `kapataz-tools` con `run --rm`. Ese servicio tiene en `docker-compose.yml` los mismos límites que `kapataz-worker` (`x-kapataz-worker-resources`: 1 CPU, 1536 MiB y 256 procesos), la misma imagen y el rol de la app, sujeto a RLS. Dentro del contenedor:

- lee los límites del cgroup (`cpu.max` y `memory.max`) y se niega a medir si no están;
- escribe el modelo de embeddings de la imagen;
- mide el tiempo de la orden, con la carga del modelo incluida, como en un reindexado desde cero;
- escribe la memoria máxima del contenedor (`memory.peak` del cgroup v2).

No usa una imagen que no exista: si falta, pide `local-up.sh`, para no medir una construida con otro modelo. El resultado se anota en la tabla de `docs/04-evaluacion-ia.md` (fase 3) y se repite en el servidor de referencia antes de la 1.0.0 (`docs/pendientes.md`).

### 12.5 Tamaño y memoria

Medido en local el 02/12/2026, con MiniLM (el modelo por defecto) y Docker Desktop 29.7 (WSL2).

**Imagen** (suma de capas sin comprimir; entre paréntesis, comprimida):

| Imagen | Tamaño | Diferencia |
|---|---|---|
| Antes: `main` tras el Bloque 4, sin embeddings | 0,92 GB (302 MB) | |
| Ahora, con MiniLM | 1,29 GB (565 MB) | +252 MB del modelo, en capas propias y compartidas entre versiones; +122 MB de dependencias (fastembed, onnxruntime, tokenizers) en la capa de la app |
| Etapa `ocr-test` (solo CI) | unos 1,6 GB | las dependencias de desarrollo |

Docker Desktop con el almacén de containerd muestra «1,86 GB» en `docker image ls` porque suma la imagen comprimida y la descomprimida. Con jina (644 MB) o potion (531 MB) el modelo pesa entre 2 y 2,5 veces más.

**Memoria del modelo cargado** (`LocalEmbeddings`, en la imagen, sin red y de solo lectura):

| Medida | Con los límites de la api (1,5 CPU, 1 GiB; hoy 1,5 GiB) | Con los del worker (1 CPU, 1,5 GiB) |
|---|---|---|
| RSS de Python antes de cargar | 31 MiB | 31 MiB |
| RSS con el modelo cargado | 662 MiB | 661 MiB |
| Pico (VmHWM) tras calcular | 689 MiB | 689 MiB |
| Carga (huella + ONNX) | 2,0 s | 1,7 s |
| Consulta, p50 y máximo de 20 | 9 y 15 ms | 9 y 11 ms |
| 64 fragmentos cortos | 0,4 s | 0,4 s |

El modelo ocupa en memoria unos 630 MiB, casi el triple que en disco. Para comparar:

- la api en reposo usa unos 130 MiB (`docker stats`);
- el modelo de spaCy de la seudonimización (`es_core_news_md`) añade unos 256 MiB;
- los tmpfs de subida de la api (`/tmp` 64 MiB y `/var/tmp` 192 MiB) cuentan en su límite cuando se llenan.

**Presupuesto de la api (límite: 1,5 GiB desde el 02/12/2026; antes, 1 GiB).**

- **Con MiniLM:** 130 MiB en reposo, más 630 MiB del modelo, más hasta 256 MiB de tmpfs, son unos 1.016 MiB. Con el límite anterior de 1 GiB cabía solo con lo justo, en el peor caso de 4 subidas a la vez.
- **Desde el Bloque 6:** cuando la api seudonimice el chat con spaCy, se suman 256 MiB más, unos 1.270 MiB: no cabría en 1 GiB y sí en 1,5 GiB.
- **Decisión:** límite de la api en 1536 MiB, como el del worker (Borja, 02/12/2026).

**Presupuesto del worker (límite: 1,5 GiB).** 130 MiB en reposo, más spaCy (256 MiB), el modelo (630 MiB), y Tesseract y el análisis de PDF: entre 1,2 y 1,3 GiB. Cabe con MiniLM; se revisa con la medida del reindexado (sección 12.4) y con Whisper (Bloque 9).

**Para la fase 3:** con jina, ONNX sin cuantizar de 641 MB, el modelo cargado pasará previsiblemente de 1,3 GiB y puede no caber en la api. La memoria se mide con el mismo método (`LocalEmbeddings.load()` y VmHWM dentro de la imagen), y un modelo que no cabe en el límite de la api se descarta (`docs/04-evaluacion-ia.md` §4.3; Borja, 02/12/2026).
