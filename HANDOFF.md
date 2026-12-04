# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo.

## Estado y objetivo actual

- **Bloques 0 a 5 y PR de limpieza:** cerrados e integrados en `main`.
  - Bloque 4: PR #8 (`e4b32c0`, 30/11/2026).
  - PR de limpieza: PR #9 (`3bcde5c`, 01/12/2026).
  - Bloque 5: PR #10 (`e9aae77`, 04/12/2026). Búsqueda híbrida con `jina-embeddings-v2-base-es`; recall@5 de 0,793 con la búsqueda sola (ADR-007, «Cierre en el Bloque 5»).
  - El detalle de los bloques anteriores está en git, en los ADR y en Engram.
- **Excepciones aprobadas, abiertas** (en `docs/pendientes.md`):
  - Prueba del Bloque 1 con un móvil real, antes de la 1.0.0.
  - Evaluación con Claude real del Bloque 4 (fase 6), aplazada por presupuesto hasta que avise Borja; antes de la 1.0.0.
  - recall@5 ≥ 0,85 de extremo a extremo: pasa al Bloque 6 y es criterio de terminado suyo.
  - Reindexado < 2 min en el servidor de referencia: Bloque 12.
- **`main`:** protegida desde el 17/11/2026: check `ci` obligatorio, rama al día, conversaciones resueltas, también para administradores y sin force push.
- **Demo de portafolio sin despliegue hasta el Bloque 12** (Borja, 17/11/2026; plan maestro §1.5, ADR-014): todo se construye y se prueba en local. La 1.0.0 es la demo que supera la Parte II, y publicarla no abre el registro mientras quede algún pendiente legal (RN-13).
- **README para reclutadores** (04/12/2026): rama `readme-reclutadores`, PR aparte desde `main` (Borja, 04/12/2026). Su tabla de estado se actualiza al cerrar cada bloque.
- **Trabajo en curso: Bloque 6, agente y consultas.** Rama `bloque-06-agente`, desde el 04/12/2026.
  - Alcance: plan maestro, «Bloque 6»; `docs/pendientes.md`, sección «Bloque 6»; ADR-005, 006, 018, 019, 028 y 030.
  - Criterio de terminado: RNF-04, RNF-07 y RNF-17 cumplidos; recall@5 ≥ 0,85 de extremo a extremo en la búsqueda de trabajos parecidos; coste medio por consulta medido; escenario de inyección en verde; ADR-005, 018, 019, 028 y 030 cerrados.
  - Las evaluaciones con Claude real usan la API de pago: cada una con el presupuesto aprobado antes por Borja.

## Siguiente acción

Fase 1 del Bloque 6: propuesta de diseño de `ingeniero-ia` (bucle del agente, herramientas de lectura, `PendingAction`, seudonimización en el chat, límites de uso, datasets y presupuesto de las evaluaciones, orden de las fases), para que Borja apruebe las decisiones antes de implementar, como en el Bloque 5.

## Pendiente

Solo lo del bloque en curso. Lo de bloques futuros y lo que depende de terceros está en `docs/pendientes.md` (Borja, 24/11/2026). Lo nuevo que no sea de este bloque se apunta allí.

- CI, job `imagen`: el paso «Logs de Compose si algo falla» usa `--env-file .env.local`, que no existe en el CI, y falla sin mostrar los logs (visto el 04/12/2026).

## Trampas del entorno

- **Python en Windows:** no hay `python` en el PATH (el de `WindowsApps` es el acceso directo a la Microsoft Store). En `backend/`, todo va con `uv run …`; fuera, con `uv run --no-project --python 3.12 python …`.
- **Docker Desktop:** hay que arrancarlo a mano antes de las pruebas de integración o de `deploy/local-up.sh`.
- **HTTPS local:** entrar por `https://localhost:8443` deja HSTS fijado para `localhost` y rompe `http://localhost:8000`; se entra por la IP o por `127.0.0.1`. Mezclar órdenes de Compose a mano con `local-up.sh` recrea `kapataz-db` sin perder datos (la ruta del proyecto llega escrita de dos formas).
- **psycopg y el worker en Windows:** psycopg no funciona con el bucle de eventos por defecto de Windows. Las pruebas de la cola usan `SelectorEventLoop`; el worker solo corre en el contenedor Linux.
- **Logs de procrastinate:** escribe los argumentos de cada tarea. Hoy solo son identificadores y así debe seguir (nada de datos personales en logs).
- **Red `kronoqr-app` en el portátil:** existe y es la del entorno de desarrollo de KronoQR (`kronoqr-nginx`, `kronoqr-postgres`). Kapataz se une a ella en local igual que en el servidor. No hay que borrarla nunca.
- **PostgreSQL de pruebas:** las de integración necesitan `TEST_DATABASE_URL` (y `TEST_DATABASE_MIGRATION_URL` si se separan los roles). Sin ella, se saltan con su motivo.
- **Finales de línea:** `.gitattributes` fuerza LF en `*.sh`, `Dockerfile` y `*.yml`. Con CRLF fallan el init de PostgreSQL y los scripts de despliegue.
- **vitest en Windows:** desde Git Bash con `cd /d/...`, todas las suites fallan con `Cannot read properties of undefined (reading 'config')`, porque el módulo `vitest` se resuelve dos veces. Hay que lanzarlo desde una ruta con la unidad en mayúscula (`cd 'D:\Trabajo\...'`). En el CI de Linux no pasa.
- **Prettier en Windows:** con `core.autocrlf=true`, `npm run lint` falla en local en 9 ficheros de configuración de `frontend/` (CRLF en la copia de trabajo y LF en el índice). En el CI de Linux pasa; no es un error del código.
- **Escapes Unicode con Write y Edit:** las herramientas convierten `\u00a0`, `\u2028` y otros escapes del contenido en el carácter literal (también en Markdown). En ficheros con expresiones regulares, usa `\N{NO-BREAK SPACE}` o escribe esas partes con un script de Python, y comprueba después que no han entrado caracteres invisibles.
- **Puertos reservados en Windows:** los rangos 55458-55657 están reservados por el sistema; un contenedor publicado en, por ejemplo, el 55471 no arranca. Usa puertos fuera de ese rango (55440 o 56481, por ejemplo).
- **ShellCheck en PowerShell:** no expande `deploy/*.sh`; hay que lanzarlo desde Bash.
- `docs/consultas/` está en `.gitignore`: las consultas a profesionales son privadas y solo existen en local.
- `docs/01-especificacion.md` se genera desde §1 y §3 del plan: si cambia un RF, RN o RNF, se cambia en el plan y se regenera, o se editan los dos a la vez.
- Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado; solo se ha revisado la sintaxis a mano.
- markdownlint avisa de MD060 en todas las tablas (estilo compacto `|---|`, el mismo del plan). No es un error.
