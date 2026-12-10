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
  - Criterio de terminado: RNF-04, RNF-07 y RNF-17 cumplidos; recall@5 ≥ 0,85 de extremo a extremo en la búsqueda de trabajos parecidos; coste medio por consulta medido; escenario de inyección en verde; ADR-005, 018, 019, 028 y 030 cerrados. Lo que necesita la API de pago pasa a la excepción aprobada del 09/12/2026 (`docs/pendientes.md`).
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

**Fase 2.1 del Bloque 6: hecha (commit `dcc424d`, 05/12/2026; sin push).** La sesión de los agentes se cortó sin registrarla; el hilo principal la verificó y la cerró después.

- **`backend-fastapi`:** puerto `BillingQueries` y `SqlBillingQueries` (emitidas + histórico), casos de uso de lectura en `application/use_cases/queries/`, migración 0018 (`ai_usage.agent_run_id` e índices de las consultas) y pruebas de ADR-017.
- **`ingeniero-ia`:** orquestador (`application/agent/`), prompt v2 con herramientas, seudonimización y restitución del chat, marcadores de cifras, lista blanca, trazas (`PostgresAgentStore`), S5-04, S5-07 y la búsqueda de trabajos parecidos.
- **Además:** secreto de las propuestas en la configuración, `MeteredLlm` en el chat, tarea periódica de retención de 90 días, regla de Semgrep contra `==` en firmas, `pending_action.py` al 100 %, `docs/pendientes.md` y tabla de puertos de `docs/02`.
- **Cierre del hilo principal:** fuera un fichero de depuración de un agente (`test_zz_tmp_explain.py`, borraba índices para ver planes); 7 errores de ruff; la prueba de columnas de `ai_usage` sin `agent_run_id`; mensaje de la SPA para `conversacion-no-encontrada`.
- **Verificación:** 3547 pruebas con PostgreSQL (14 saltadas por Windows o Tesseract), cobertura de `domain/` del 99 %, ruff, mypy, contratos de importación y trazabilidad en verde; frontend: type-check, 166 pruebas y `schema.d.ts` al día.

**Fase 2.2: hecha (08/12/2026; commit en la rama, sin push).** Engram: `bloque-6/decisiones-fase-2-2`, `bloque-6/diseno-chat`, `bloque-6/backend-fase-2-2` y `bloque-6/frontend-fase-2-2`.

- **`backend-fastapi`:**
  - `PendingAction` de punta a punta sin escrituras: `POST /api/pending-actions/{id}/confirm|discard` y registro de ejecutores vacío.
  - Eventos SSE `step`, `sources` y `usage`, y `error` con `code`.
  - `docs/api/openapi.json` y `schema.d.ts` regenerados.
- **`ui-ux`:** `docs/06-diseno-chat.md`, con 41 criterios CA-CH y las decisiones D1 a D5 de Borja en su §15.
- **`arquitecto-vue`:** el chat de la SPA, con conversación continua, estados, avisos, fuentes y el panel «Cómo lo he calculado».
- **Decisiones de Borja:**
  - sin `GET` de la traza;
  - conversación en `sessionStorage` y sin listado;
  - solo los documentos enlazan como fuentes;
  - `GET /api/usage` y el botón «Parar» pasan al Bloque 10.

  Lo aplazado está en `docs/pendientes.md`.
- **Verificación del hilo principal:**
  - backend: ruff, mypy, contratos de importación y trazabilidad en verde; 3617 pruebas con PostgreSQL (14 saltadas por Windows o Tesseract);
  - frontend: type-check, 275 pruebas y build;
  - Prettier solo falla en los 9 ficheros de configuración de la trampa conocida.
- 44 ficheros de `frontend/src` aparecen modificados solo por finales de línea (un `prettier --write` del agente). `git diff` está vacío y no entran en un commit.
- **ADR-018 y `audit_events`:** el registro de la confirmación pasa a los Bloques 7 y 8, con el primer ejecutor (Borja, 08/12/2026). Está anotado en el ADR y en `docs/pendientes.md`.

**Fase 2.3: hecha (08/12/2026; commit en la rama, sin push).** Engram: `bloque-6/decisiones-fase-2-3`, `bloque-6/qa-fase-2-3`, `bloque-6/qa-demo-facturacion`, `bloque-6/ia-fase-2-3` y `bloque-6/ia-tope-global-y-trampas`.

- **`qa-testing`:**
  - `evals/agent/` con 84 preguntas (reparto 20/12/12/10/10/10/10) y `tools/agent_dataset.py`; sus cifras se comprueban contra PostgreSQL;
  - 40 consultas de recuperación de extremo a extremo, escritas a ciegas (`queries-e2e-test.json`);
  - la demo emite 4 facturas en la serie `FK` y registra sus cobros, y envía 2 presupuestos por profesional (`tools/demo_billing.py`).
- **`ingeniero-ia`:**
  - `tools/measure_agent.py`, con piloto de 5 $ como máximo; la ejecución completa exige un piloto real antes. El modo de pago nunca corre en CI y tiene un tope de 70 $;
  - umbral 0,13, interruptor tras 5 fallos, la demo comparte el límite con su cuenta padre y tope global de 25 M (al alcanzarlo, `unavailable`);
  - las trampas pasan por la detección de la ingesta;
  - precisiones en ADR-028.
- **Decisiones de Borja (08/12/2026):** aprobadas las once recomendaciones. Playwright de CA-CH-35 y 38, al Bloque 11; límite de gasto en la consola de Anthropic, al Bloque 12 (`docs/pendientes.md`).
- **Hilo principal:** 11 errores de `mypy tests` corregidos, tres de ellos en ficheros del commit de la fase 2.2.
- **Verificación del hilo principal:**
  - backend: ruff, format, mypy (código y pruebas), contratos de importación, trazabilidad y `--check` de los datasets en verde; 3827 pruebas con PostgreSQL (14 saltadas por Windows o Tesseract);
  - frontend: type-check y 276 pruebas.

**Revisión de seguridad intermedia: hecha (08/12/2026, `seguridad-ia`, sobre `7c90eb7`).** Hallazgos S6-01 a S6-15 en Engram, `bloque-6/seguridad-intermedia`. Nada crítico.

**Decisiones de Borja (09/12/2026):**

- Aprobado el reparto de los arreglos: S6-01 a S6-11 y S6-14 en la fase 2.4; S6-12 al Bloque 12, S6-13 al Bloque 10 y S6-15 al Bloque 7 (`docs/pendientes.md`).
- **Todo lo que gaste dinero queda aplazado.** La fase 3 sale del Bloque 6 como excepción aprobada y se junta con la fase 6 del Bloque 4, antes de la 1.0.0 (`docs/pendientes.md`). El bloque se cierra sin recall@5 de extremo a extremo, sin coste medido, sin el escenario de inyección con el modelo real y con ADR-005, 028 y 030 a medias en la parte del chat.

**Fase 2.4: hecha (09/12/2026; commit y push de la rama).** Arreglos de la revisión, sin llamadas de pago. Engram: `bloque-6/ia-fase-2-4` y `bloque-6/backend-fase-2-4`.

- `ingeniero-ia`:
  - S6-01: `tools/eval_spend.py`, con el registro acumulado `backend/runs/gasto-evaluaciones.jsonl`, que se versiona. La clave de evaluación solo entra por `KAPATAZ_EVAL_ANTHROPIC_API_KEY`.
  - S6-02, 03 y 07.
  - S6-06: `SuspiciousSourcesPort`. La restricción dura toda la conversación.
  - S6-08 y S6-09: `application/data_tags.py`.
  - Las dos consultas acotadas llegan al agente como `TOO_MANY_DOCUMENTS` y `QUERY_TIMEOUT`.
- `backend-fastapi`:
  - S6-04: `ChatLimitsMiddleware` (1 turno en curso y 10 por minuto por cuenta), `ChatAdmissionGate` antes de escribir y seudonimizar, y seudonimización en su propio hilo (10 s).
  - S6-05: `exception_summary`.
  - S6-10: `no-store`.
  - S6-14: `statement_timeout` de 2 s y tope de 5000 documentos sumados.
- `arquitecto-vue`: S6-11, `session.onClear`.
- PR #11 (README) integrada en `main` (`2e6781f`, 09/12/2026).
- PR #13 integrada en `main` (`827f0a5`, 09/12/2026): vue-i18n 11.4.27 y filelock 4.4.1 por CVE, `DEBIAN_SECURITY_REFRESH` a 2026-12-09 por glibc y `.gitleaksignore` con un falso positivo de `dcc424d`. `main` está combinada con esta rama (`7e91713`) y el CI de la PR #12 (borrador) pasa en verde.
- **Verificación del hilo principal:**
  - backend: ruff, format, mypy (código, herramientas y pruebas), contratos de importación y trazabilidad en verde; 3934 pruebas con PostgreSQL (14 saltadas por Windows o Tesseract) y cobertura de `domain/` del 99 %;
  - frontend: type-check y 280 pruebas.

**Revisión de los arreglos: hecha (09/12/2026, `seguridad-ia`, sobre `57a60ff`).** S6-01 a S6-11 y S6-14 están arreglados; S6-11, a medias. Hallazgos nuevos S6-R-01 a S6-R-07, ninguno alto (Engram `bloque-6/seguridad-arreglos`). S6-R-02 va al Bloque 10 y S6-15 está reconstruido en `docs/pendientes.md`. **Fase 2.5: hecha (09/12/2026; commit en la rama; aprobada por Borja).**

- `arquitecto-vue`: S6-R-03. Época y `AbortController` en `runTurn`, y `readSse` con señal. El hilo principal comprobó que las 5 pruebas fallan sin el arreglo.
- `ingeniero-ia`:
  - S6-R-01 en su parte barata: `backend/runs/gasto-evaluaciones.jsonl` vacío y versionado; si falta, rechazo con instrucciones de recuperación; `merge=union eol=lf` en `.gitattributes`.
  - S6-R-05: importes en formato inglés y con un decimal, sin moneda.
  - S6-R-06: `READ ONLY` y `statement_timeout` en `suspicious_sources`.
  - S6-R-07: cruce entre cuentas en la rama de clientes.
- `backend-fastapi`:
  - S6-R-04: el renderizador global usa `traceback_without_messages` para cualquier excepción, también la de uvicorn.
  - S6-R-07: admisión sin seudonimizar ni `agent_runs`, y documentado el hilo de spaCy colgado.
- La copia del registro fuera del repositorio se hace al preparar la campaña de pago (`docs/pendientes.md`).
- **Verificación del hilo principal:**
  - backend: ruff, format, mypy (código, herramientas y pruebas), contratos de importación y trazabilidad en verde; 3992 pruebas con PostgreSQL (14 saltadas por Windows o Tesseract) y cobertura de `domain/` del 99 %;
  - frontend: type-check, eslint, 290 pruebas y build.

**Fase 4: en curso (09/12/2026). La 4.1 tiene commit y está subida.**

- 4.1, en paralelo:
  - `plataforma-entrega`, hecho: D10 medido. El pico llega a 1.518 MiB con los tmpfs llenos, a 18 MiB del límite, así que la api sube a 2 GiB (`docker-compose.yml`, unos 530 MiB de margen). Recogido en ADR-007 («Medida del Bloque 6») y en `despliegue.md` §3 y §12.5;
  - `arquitecto-python`, hecho: ADR-018 y 019 cerrados en su parte; ADR-005, 028 y 030 «Aceptado», con confirmación en la campaña de pago (Borja, 09/12/2026); tabla de `docs/adr/README.md` y cabecera de ADR-017 al día; `docs/02` al día; la sección «Bloque 6» de `docs/pendientes.md` desaparece (S4-05 a la excepción del Bloque 4, S3-04 y S3-R-09 a la de la fase 3, schemathesis a los Bloques 7 y 8, S5-01 al Bloque 10); `docs/03`: P-06, P-15, R-15 y el hueco 3 resueltos, y S4-14 como R-17;
  - `ingeniero-ia`, hecho: SL2-03 (`domain/compatible_text.py`: lista explícita de invisibles que no son Cf y caracteres de etiqueta traducidos a ASCII; 141 casos nuevos) y la prueba de LLM07 del prompt del chat y de `tool_specs` (`tests/prompt_support.py`, criterio común);
  - `documentacion-portafolio`, hecho: README con el Bloque 6 «en revisión»; pasa a «Integrado» al integrar la PR.
- 4.2, hecha (09/12/2026, `revisor-codigo`, sobre `0211a32`): nada bloquea la PR y la Definición de Terminado se cumple, con la excepción de lo de pago. Hallazgos R6-01 a R6-19 en Engram, `bloque-6/revision-cierre`.
- **Reparto aprobado por Borja (09/12/2026):**
  - en la 4.3: R6-01 (formato de euros), R6-02 (cálculo de cobrable, pendiente y neto de rectificativas fuera de `domain/billing`), R6-11 (comentarios desfasados), R6-12 (código muerto), R6-14 (`percent_used >= 100` en la SPA), R6-15 (import-linter sin las herramientas nuevas) y R6-18 (huecos en pruebas);
  - R6-03 a R6-05 (`measure_agent`) a la preparación de la campaña de pago; los demás menores, a su bloque (`docs/pendientes.md`).
- 4.3, arreglos hechos (09-10/12/2026, sin commit). Engram: `bloque-6/ia-fase-4-3` y `bloque-6/arquitectura-fase-4-3`.
  - `ingeniero-ia`: R6-01, con `domain/money_format.py::format_euros` (criterio CLDR es-ES de Intl), y R6-11, R6-12 y R6-18. Sin tocar el ejemplo del prompt v2 ni las respuestas de referencia del dataset, que leen igual.
  - `arquitecto-python`: R6-02. Cobrable, pendiente y neto de rectificativas viven en `domain/billing` (`invoiced.py` nuevo). Dos piezas siguen en SQL por rendimiento; las cubre `test_reglas_del_dominio_en_sql`. R6-15: contratos de import-linter para todos los módulos de `tools/`, que obliga `test_contratos_de_tools`.
  - R6-14: `chat.ts` ya lo trataba; se añade su prueba.
  - Queda: commit, push, CI y la PR #12 fuera de borrador.
- **Verificación de la 4.3 (hilo principal, 10/12/2026):**
  - backend: estáticas en verde; 4189 pruebas con PostgreSQL (14 saltadas por Windows o Tesseract) y cobertura de `domain/` del 99 %;
  - frontend: type-check, eslint, 291 pruebas y build.
- Skill nueva del proyecto: `.claude/skills/kapataz-verificar/` (Borja, 09/12/2026), la verificación completa del hilo principal.
- **Verificación de la 4.1 (hilo principal):**
  - backend: estáticas en verde; 4144 pruebas con PostgreSQL (14 saltadas por Windows o Tesseract) y cobertura de `domain/` del 99 %; `check-compose-env.sh` en verde;
  - frontend: type-check, eslint, 290 pruebas y build.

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

- Confirmado por Borja (08/12/2026), tras el commit de la fase 2.3:
  - serie `FK` para la demo; el NIF de su sistema de facturación sale del generador sintético (`SYSTEM_PRODUCER_TAX_ID`);
  - con el tope global alcanzado, la ingesta deja el documento en `ai_unavailable`, como el chat;
  - el piloto se queda en unos 1,2 $;
  - la medida de pago se prepara en `kapataz-tools`, que trae Tesseract (lo necesita la trampa escaneada `albanil/doc-053`).
  - Hecho y verificado por el hilo principal: estáticas en verde y 3833 pruebas con PostgreSQL (14 saltadas).
- **Decidido por Borja (09/12/2026), tras la fase 2.4:**
  - límites del chat sin cambios y sin tope global; se miden en la prueba de carga de RNF-16 (Bloque 10, `docs/pendientes.md`);
  - precisión en ADR-019: hecha;
  - hecho y verificado (commit en la rama):
    - aviso propio para el 429 del chat en la SPA, `busy`, con `Retry-After` (`arquitecto-vue`);
    - `check-compose-env.sh` y `check_compose_env.py` rechazan `KAPATAZ_EVAL_ANTHROPIC_API_KEY` en el `.env` y en cualquier servicio (`plataforma-entrega`); una línea en `docs/operacion/despliegue.md`;
    - las evaluaciones del Bloque 4 usan el mismo registro de gasto y la misma clave (`ingeniero-ia`).
  - Al preparar la campaña de pago queda por decidir el tope común: 70 $ frente a unos 132 $ de presupuestos aprobados (`docs/pendientes.md`).
  - **Verificación:** backend con ruff, format, mypy (código, herramientas y pruebas), contratos de importación y trazabilidad en verde, y 3377 pruebas sin PostgreSQL (este cambio no toca `src/`); `check-compose-env.sh` pasa en los dos modos; frontend con type-check, eslint, 285 pruebas y build.
- CI, job `imagen`: arreglado sin commit (04/12/2026) el paso «Logs de Compose si algo falla», que fallaba si el job caía antes del arranque y aún no existía `.env.local`. Comprobarlo en el próximo CI.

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
- **mypy de las pruebas:** el CI pasa `uv run mypy --strict` y además `uv run mypy tests`, con la configuración propia de `pyproject.toml`. La orden de `CLAUDE.md` (`mypy src`) no cubre las pruebas, así que hay que pedir las dos en cada encargo.
- **gitleaks en el CI:** el checkout trae todas las ramas y gitleaks las revisa todas. Un falso positivo en una rama de trabajo bloquea cualquier PR hasta que su huella esté en el `.gitleaksignore` de `main`.
- **ShellCheck en PowerShell:** no expande `deploy/*.sh`; hay que lanzarlo desde Bash.
- `docs/consultas/` está en `.gitignore`: las consultas a profesionales son privadas y solo existen en local.
- `docs/01-especificacion.md` se genera desde §1 y §3 del plan: si cambia un RF, RN o RNF, se cambia en el plan y se regenera, o se editan los dos a la vez.
- Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado; solo se ha revisado la sintaxis a mano.
- markdownlint avisa de MD060 en todas las tablas (estilo compacto `|---|`, el mismo del plan). No es un error.
