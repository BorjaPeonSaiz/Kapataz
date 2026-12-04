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

**Fase 2.0 del Bloque 6: hecha (04/12/2026).** Engram: `bloque-6/dominio-fase-2-0`, `bloque-6/ia-fase-2-0` y `bloque-6/decisiones-fase-2-0`.

- **`arquitecto-python`:**
  - precisiones en ADR-018, 019 y 030;
  - `domain/assistant`: catálogo, lista blanca por turno, `PendingAction` y el puerto `PendingActionSigner`;
  - firma HMAC en `infrastructure/security/`;
  - migración 0017: conversaciones, `agent_runs`, `agent_steps` y `pending_actions` con RLS, y la función `global_ai_usage`;
  - glosario y `docs/02` al día.
- **`ingeniero-ia`:**
  - `LlmPort` nuevo, que solo acepta `SanitizedPrompt`, más `ModelTurn` opaco;
  - `ClaudeLlm` (`infrastructure/llm/claude_chat.py`, comprobado contra el SDK 2.13.0);
  - `FakeLlm` guionizable y `RecordingChatLlm`;
  - `/api/chat` seudonimiza y restituye.
- **Aprobado por Borja (04/12/2026):**
  - el puerto de firma va en el dominio;
  - clave foránea compuesta hacia `users`;
  - el prompt de sistema no pasa por el seudonimizador;
  - el modelo y el `effort` salen de `platform_settings`;
  - el tope global solo admite meses completos.
- **Verificación:** 3339 pruebas con PostgreSQL y cobertura de `domain/` del 99 %.

**Siguiente: fase 2.1.**

- `backend-fastapi`: puerto y adaptador de consultas (emitidas + histórico), casos de uso de lectura y las pruebas de ADR-017.
- `ingeniero-ia`, a la vez: orquestador, prompt v2 con herramientas, seudonimización y restitución del chat, marcadores de cifras, lista blanca, trazas, S5-04, S5-07 y la búsqueda con las puntuaciones del hueco 22.
- Además, en la 2.1:
  - el secreto de las propuestas en `settings.py`, `bootstrap.py` y `.env.example`;
  - `ai_usage.agent_run_id`;
  - la contabilidad del chat (`MeteredLlm`): hoy, con `LLM_BACKEND=claude`, el chat no cuenta el uso;
  - la tarea de retención de 90 días;
  - la regla de Semgrep contra comparar firmas con `==` (ADR-018);
  - cubrir las 7 líneas de `pending_action.py`;
  - quitar de `docs/pendientes.md` el punto de `LlmPort`, ya resuelto;
  - poner al día la tabla de puertos de `docs/02`.

Después, las fases 2.1 a 2.3, la revisión de seguridad intermedia, la fase 3 (la única de pago) y la fase 4 (cierre de ADR y PR). Propuesta completa en Engram, `bloque-6/propuesta-fase-1`.

**Decisiones de Borja (04/12/2026; Engram `bloque-6/decisiones-fase-1`):**

1. Presupuesto de las evaluaciones de pago del agente: 45 $, con un tope duro de 70 $ en el espacio de trabajo de evaluación.
2. ADR-005, 028 y 030 se cierran a medias con los datos del chat. La extracción y la clasificación esperan a la evaluación del Bloque 4 (fase 6), antes de la 1.0.0.
3. Cuota de referencia para el hueco 11: 29 €/mes, con 150 consultas y 20 documentos al mes por cuenta.
4. Aprobadas las demás recomendaciones de la propuesta:
   - **Alcance:** solo herramientas de lectura y la infraestructura de `PendingAction`. La tarjeta de confirmación va en el Bloque 7.
   - **Conversaciones:** guardadas 90 días. La tabla de equivalencias es por petición y nunca se guarda.
   - **Cifras:** con marcadores que sustituye el servidor, más una comprobación posterior.
   - **`PendingAction`:** caduca a los 30 min.
   - **Límite de uso:** por coste ponderado, y la ingesta cuenta contra el mismo límite.
   - **Memoria:** la api sube a 2 GiB si no cabe en 1,5.
   - **Dataset del agente:** 100 preguntas, 84 en este bloque.
   - **Recuperación de extremo a extremo:** el umbral se mide con 40 consultas nuevas escritas a ciegas.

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
