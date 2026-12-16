# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo.

## Estado y objetivo actual

- **Bloques 0 a 6 y PR de limpieza:** cerrados e integrados en `main`.
  - Bloque 5: PR #10 (`e9aae77`, 04/12/2026). Búsqueda híbrida con `jina-embeddings-v2-base-es`; recall@5 de 0,793 con la búsqueda sola (ADR-007, «Cierre en el Bloque 5»).
  - Bloque 6: PR #12 (`0bd455c`, 10/12/2026). Agente con consultas de lectura, cifras por marcadores, seudonimización del chat, `PendingAction` sin escrituras y límites de uso. ADR-018 y 019 cerrados en su parte; ADR-005, 028 y 030 «Aceptado», con confirmación en la campaña de pago. Al integrar: 4189 pruebas con PostgreSQL, 291 del frontend y cobertura de `domain/` del 99 %.
  - El detalle de los bloques anteriores está en git, en los ADR y en Engram (`bloque-6/*`).
- **Excepciones aprobadas, abiertas** (en `docs/pendientes.md`):
  - Prueba del Bloque 1 con un móvil real, antes de la 1.0.0.
  - Evaluaciones de pago: la fase 6 del Bloque 4 y la fase 3 del Bloque 6 (recall@5 ≥ 0,85 de extremo a extremo, coste medio por consulta, latencia, inyección con el modelo real), juntas en una campaña, antes de la 1.0.0 y con el presupuesto aprobado por Borja. Al prepararla, decidir el tope común y R6-03 a R6-05.
  - Reindexado < 2 min en el servidor de referencia: Bloque 12.
- **`main`:** protegida desde el 17/11/2026: check `ci` obligatorio, rama al día, conversaciones resueltas, también para administradores y sin force push.
- **Demo de portafolio sin despliegue hasta el Bloque 12** (Borja, 17/11/2026; plan maestro §1.5, ADR-014): todo se construye y se prueba en local. La 1.0.0 es la demo que supera la Parte II, y publicarla no abre el registro mientras quede algún pendiente legal (RN-13).
- **README para reclutadores:** su tabla de estado se actualiza al cerrar cada bloque, en un PR de documentación aparte desde `main`. El del Bloque 6 va en la rama `docs-cierre-bloque-06` (10/12/2026), junto con este HANDOFF.
- **Bloque en curso: Bloque 7, presupuestos.** Rama `bloque-07-presupuestos`, desde `main` (`a86bbf4`).
  - Alcance: plan maestro, «Bloque 7» (RF-PR-01 a 06 y 08, RF-CF-02, RN-06, `PdfRenderPort`, cierre de ADR-023); `docs/pendientes.md`, sección «Bloques 7 y 8».
  - Criterio de terminado: escenario «presupuesto por voz con precios del histórico» en verde, con texto en lugar de voz hasta el Bloque 9.

## Siguiente acción

- PR #14 (README y HANDOFF del cierre del Bloque 6) integrada (`a86bbf4`, 10/12/2026). Rama `bloque-07-presupuestos` creada desde ahí.
- **Fase 1 del Bloque 7: aprobada por Borja (10/12/2026).** Propuesta de `arquitecto-python` aprobada entera, con el cambio de invariante de D2 y las diez recomendaciones (P1 a P10). Engram: `bloque-7/propuesta-fase-1` y `bloque-7/decisiones-fase-1`.
  - Al Bloque 7 van M-5, la tarjeta y el primer ejecutor de `PendingAction`, `audit_events` (ADR-035 nuevo), el resultado del ejecutor, S6-15 con S6-06, el indexado de los presupuestos de la app, schemathesis con caminos felices y R6-06, 07, 08 y 16. Al Bloque 8, cobros, emisión, SQLSTATE `KZF*` y R6-09.
  - Sin gasto en la API de pago: el escenario de terminado pasa con `FakeLlm`.
- **Diseño aprobado (10/12/2026):** `docs/07-diseno-presupuestos.md` (`ui-ux`, CA-PR-01 a 120). Borja aprobó sus decisiones D1 a D5 (Engram `bloque-7/decisiones-diseno`): la validez cuenta desde el envío, el envío no se revierte, el IVA sale de la regla y no hay selector, con una versión nueva en borrador no se acepta ni se rechaza la enviada, y una línea sin precio impide enviar. En la v1 no se borra ningún presupuesto; solo se descarta una versión nueva sin enviar. El cliente no cambia tras crear el borrador.
- **Fase 2.0, dominio: hecha (10/12/2026).** Engram `bloque-7/dominio-fase-2-0`. `arquitecto-python`: `quote.py` reescrito, `price_proposal.py`, `domain/audit/`, `spain_time.py` (R6-06), puertos de auditoría y de PDF, ADR-034 y 035 «Propuesto», precisión en ADR-023, `docs/02` y glosario. El hilo principal lo verificó: estáticas en verde y 3201 pruebas unitarias; la integración espera a la migración 0019.
- **Fases 2.0b y 2.1: hechas (10/12/2026, `backend-fastapi`).** Engram `bloque-7/backend-fase-2-1`. Migración 0019, repositorios con `next_number`, `audit_events`, resultado de las propuestas, doble en memoria, casos de uso de presupuestos, catálogo y clientes, API y contrato regenerado; `seed_demo` envía con `SendQuote`.
  - Desviaciones aceptadas por el hilo principal: clave foránea simple de `audit_events.user_id` a `users`, porque en la demo actúa el usuario de la cuenta padre (repasarla en la revisión de seguridad); `reference_price` obligatorio en la API del catálogo; `POST /revise` explícito; las demos no caducan presupuestos.
  - **Verificación del hilo principal:** backend con estáticas en verde, 4381 pruebas con PostgreSQL (14 saltadas por Windows o Tesseract) y cobertura de `domain/` del 99 %; frontend con type-check, eslint y build, pero falla `problem.test.ts` porque los 19 slugs nuevos no tienen mensaje en la SPA (lo arregla la 2.3).
- **Fases 2.2 y 2.3: hechas (15/12/2026).** Todo el bloque hasta aquí está en un commit local, sin push. Se cortaron el 10/12/2026 sin informe; las terminó el hilo principal.
  - 2.2: propuesta de líneas calculada en el servidor, mediana sin atípicos (3,5 y margen mínimo del 15 %), sugerencias del catálogo con descarte permanente por cuenta (tabla `catalog_suggestion_dismissals`, en la 0019) y evaluación 4.7 local (`docs/04` §7.8).
  - 2.3: SPA de presupuestos, catálogo y sugerencias. El editor pide el precio al terminar el concepto o cambiar la unidad de una línea sin precio. Sin PDF (2.4) ni tarjeta del chat (2.5).
  - **Verificación del hilo principal:** backend con estáticas y trazabilidad en verde, 4453 pruebas con PostgreSQL (14 saltadas por Windows o Tesseract) y cobertura de `domain/` del 99 %; frontend con type-check, eslint, 528 pruebas y build. Sin probar a mano en el navegador.
- **ADR-023 «Aceptado» (Borja, 15/12/2026),** con la regla nueva del margen del 15 %.
- **Modelo de los agentes:** `arquitecto-vue` pasa a Opus (Borja, 15/12/2026), en su definición y en los dos planes.
- **Forma de trabajo (Borja, 15/12/2026; `CLAUDE.md` y plan maestro §6.3):** desarrolla el hilo principal; agentes solo para la revisión de seguridad y la de cierre, o para dos tareas grandes que no compartan ficheros; una fase por sesión, con `/clear` al cerrarla. Al cerrar cada fase, con la verificación en verde, se hace un commit local sin volver a pedir permiso; el push sigue necesitándolo. Medición: Engram `proceso/agentes-y-sesiones`.
- **Fase 2.4: hecha (15/12/2026), en un commit local, sin push.** Detalle: ADR-010, «Precisiones del Bloque 7», y Engram `bloque-7/pdf-fase-2-4`.
  - Backend: `ReportLabRenderer` con fuentes incrustadas, `RenderQuotePdf` y `GetQuoteSendSummary`, `GET /api/quotes/{id}/pdf` y `/send-summary`. ReportLab y Pillow pasan a ejecución (P7).
  - SPA: vista previa con compartir y descargar, hoja «Pasar a «Enviado»», y los mismos botones en la ficha.
  - Tres dudas del PDF apuntadas en `docs/pendientes.md`: datos del profesional sin rellenar, copia de lo enviado y logotipo.
  - **Verificación del hilo principal:** backend con estáticas y trazabilidad en verde; con PostgreSQL, 4500 pruebas pasan, 14 saltadas por Windows o Tesseract y 1 fallo, ya arreglado (el `repr` de `QuotePdf` enseñaba el nombre del fichero); tras el arreglo se repitieron las estáticas y las 3869 pruebas que no usan PostgreSQL, en verde, pero no las 646 restantes. Cobertura de `domain/` del 99 % y `pip-audit` limpio. Frontend con type-check, eslint, 553 pruebas y build.
  - **Recorrido en navegador (Chromium, 390 y 320 px y escritorio, con PostgreSQL y datos sintéticos):** vista previa, hoja de envío, compartir, cancelar, toque caducado con el servidor lento, datos que faltan, PDF de tres páginas y descarga, bien. El menú de compartir se sustituyó por uno de prueba; en Edge solo se comprobó que admite PDF. **Queda probar el menú real en un móvil** (`sh deploy/local-up.sh --https <IP>`, `docs/operacion/https-local.md`), junto con la prueba en móvil real pendiente del Bloque 1.
- **Fase 2.5: hecha (15/12/2026), en un commit local, sin push.** Detalle: ADR-018 y ADR-019, «Precisiones del Bloque 7 (fase 2.5)», y Engram `bloque-7/agente-fase-2-5`.
  - Backend: `proponer_presupuesto` en la ruta del chat (prompt versión 3), `QuoteProposalDrafter` y `ProposalDesk` (`application/agent/`), ejecutor `CreateQuoteFromProposal`, evento SSE `proposal`, `GET /api/pending-actions/{id}` con la carga completa y límite de 10 decisiones por usuario y minuto (`api/rate_limit.py`). Sin migración nueva ni dependencias nuevas. Contrato regenerado.
  - Al confirmar se calculan otra vez los precios; si algo difiere de lo firmado, 409 `propuesta-desactualizada` y no se guarda nada.
  - SPA: `ProposalCard.vue`, `useProposal.ts` y `proposal.ts` (`features/chat/`). `sessionStorage` solo guarda el identificador.
  - El criterio de terminado del bloque ya tiene prueba, con `FakeLlm`: `test_escenario_presupuesto_por_voz_con_precios_del_historico`.
  - Resueltos y quitados de `docs/pendientes.md`: R6-06, R6-07, R6-08, R6-16, M-5 y casi todo S6-15.
  - **Verificación del hilo principal:** backend con estáticas y trazabilidad en verde; con PostgreSQL, 4554 pruebas pasan, 14 saltadas por Windows o Tesseract y 1 fallo, ya arreglado (`test_openapi_export.py` no esperaba el evento `proposal`). Tras el arreglo, que solo toca esa prueba, se repitieron las de contrato, en verde, no la suite entera. Cobertura de `domain/` del 99 %. Frontend con type-check, eslint, 588 pruebas y build.
  - **Recorrido en navegador (Chromium, 390 y 1280 px, servidor en memoria con `FakeLlm` y datos sintéticos):** confirmar, recargar, descartar, cliente nuevo, propuesta de siete líneas y 409, bien. Con Claude real no se ha probado: va en la campaña de pago.
- **Fase 2.6: hecha (15/12/2026), en un commit local, sin push.** Detalle: ADR-007, «Bloque 7», `docs/02`, y Engram `bloque-7/indexado-fase-2-6`.
  - Los presupuestos enviados con la app salen al buscar trabajos parecidos: migración 0020 (`chunks.quote_version_id`), `IndexQuote`, tarea `kapataz.index_quote`. Solo se indexa la última versión enviada. `SendQuote` encola el indexado y `kapataz-admin reindex` los incluye. Sin dependencias nuevas ni cambios en la SPA o en el prompt.
  - Las cuentas con presupuestos enviados antes de la 0020 necesitan un `kapataz-admin reindex`.
  - Los arneses de evaluación siguen midiendo solo el histórico: la búsqueda con los dos orígenes juntos no está medida.
  - Ficheros nuevos: la migración 0020, `application/use_cases/search/index_quote.py`, `tests/integration/search/test_presupuestos_de_la_app.py` y `tests/unit/application/search/test_indexado_presupuesto.py`. Los demás, en `git status`.
  - **Verificación del hilo principal:** estáticas y trazabilidad en verde; con PostgreSQL, 4580 pruebas pasan, 14 saltadas y 2 fallos, ya arreglados (`test_seed_demo.py` no contaba las tareas de los presupuestos). Tras el arreglo, que solo toca esa prueba, se repitieron ese fichero y los de búsqueda (118, en verde), no la suite entera. Cobertura de `domain/` del 99 %. El frontend no cambia y no se ha vuelto a ejecutar.
- **Fase 2.7, QA: hecha (15/12/2026).** Engram `bloque-7/qa-fase-2-7`.
  - Backend, solo pruebas: caminos felices de schemathesis para los documentos, el rechazo y la lectura de una propuesta; recorrido de presupuestos por la API contra PostgreSQL, con el acceso desde otra cuenta; y seis carreras entre transiciones, que fallan si se quita el bloqueo optimista (comprobado).
  - SPA, fallos encontrados en el navegador y corregidos: un concepto largo sin espacios desbordaba la ficha; con un cliente largo, la hoja «Pasar a «Enviado»» dejaba fuera el total y la validez; la pantalla de 404 no tenía `h1`; la lista del chat perdía su papel de lista; y el icono de éxito de `BaseAlert`. `QuoteView` y `QuoteVersionView` ya tienen pruebas.
  - **Auditoría en navegador (Chromium con axe-core; 360 px, 320 px oscuro con movimiento reducido y 1280 px; servidor en memoria y datos sintéticos):** presupuestos, vista previa, hojas, catálogo y sugerencias, sin infracciones ni desbordes. Es un guion suelto, no una prueba del repositorio. Lo que queda del chat y pasarla a Playwright, en `docs/pendientes.md`, Bloque 11.
  - Ficheros nuevos: `backend/tests/integration/test_api_presupuestos.py`, `backend/tests/integration/persistence/test_presupuestos_a_la_vez.py` y `frontend/src/features/quotes/QuoteView.test.ts`.
  - **Verificación del hilo principal:** backend con estáticas y trazabilidad en verde; con PostgreSQL, 4591 pruebas pasan y 14 saltadas por Windows o Tesseract, en una sola pasada; cobertura de `domain/` del 99 % y total del 96 %. Frontend con type-check, eslint, 606 pruebas y build. Trivy, Semgrep, bandit, `pip-audit` y `npm audit` (nivel alto) sin hallazgos.
- **PR #15, en borrador contra `main`:** abierta, con el CI en verde sobre `4731e8d`, con la fase 3 incluida (15/12/2026). Sacarla de borrador e integrarla necesita el permiso de Borja.
- **Fase 3, revisión de seguridad: hecha (15/12/2026), en `4731e8d`, con push.** Tres pasadas de `seguridad-ia`; ningún cruce entre cuentas. Detalle: ADR-030, «Precisiones del Bloque 7», y Engram `bloque-7/seguridad-fase-3`.
  - Corregido: S7-01 (nombres ya tapados que volvían en claro a Claude en el resultado de `proponer_presupuesto`; con Presidio real, de 71 de 97 a 0), S7-02 (la tarjeta enseña el asunto y la marca de material), 503 `consulta-sin-tiempo` y el tiempo límite de las consultas, que seguía puesto durante el guardado.
  - Corregido también, de antes del bloque: en el chat, datos tras un salto de línea o con comillas dentro de un JSON; y, también en la ingesta, nombres con tildes que no son del español («ă», «ę», «ő»), aunque estuvieran registrados.
  - La última pasada no ha vuelto a mirar los arreglos de S7-R-04 y S7-R-05. El revisor no lo pedía si las pruebas nuevas y la medida con Presidio salían bien, y así ha sido.
  - Aplazados por Borja a `docs/pendientes.md`: S7-03, S7-04, S7-05 y S7-06. También está allí S7-R-03 (nombres en el historial).
  - Sin leer por `seguridad-ia`: `QuotePdfView.vue`, `QuoteLineCard.vue`, `SaveCatalogSheet.vue`, el esquema de entrada de clientes y el proxy de producción (`QuoteListView` pone la búsqueda en `?q=`: comprobar que el proxy no la registra).
  - Sin migraciones ni dependencias nuevas. Contrato regenerado. Código principal en `infrastructure/privacy/rules.py`; los demás ficheros, en el commit.
  - **Verificación del hilo principal:** backend con estáticas y trazabilidad en verde; con PostgreSQL, 4660 pruebas pasan y 14 saltadas, en una sola pasada; cobertura de `domain/` del 99 % y total del 96 %. Frontend con type-check, eslint, 608 pruebas y build. La tarjeta no se ha vuelto a mirar en el navegador. Trivy, Semgrep y gitleaks no se han repetido en local: los pasa el CI tras el push.
- **Fase 4, revisión de cierre: hecha (15/12/2026), con push autorizado por Borja.** Dos pasadas de `revisor-codigo` (backend y SPA). Detalle: Engram `bloque-7/revision-cierre-fase-4` y `bloque-7/revision-cierre-reparto`.
  - SPA, 2 bloqueantes corregidos: tras descartar la versión nueva seguía abierto el editor, y deshacer el borrado de una línea ya guardada bloqueaba el guardado.
  - SPA, el resto: cambios que se perdían al salir, duplicar o recargar; reintento del guardado tras un corte; «1.500» vale 1500 en todos los formularios (`lib/decimal.ts`); y menores. `ConfirmSheet`, `useShortViewport` y `decimal` pasan a `components/base` y `lib`.
  - Backend: `listar_presupuestos` usa la fecha del último envío, no la del alta; una línea o una consulta de precio sin texto visible da 422 y no 500; topes, errores y nombres repetidos, unificados. Sin migraciones ni dependencias nuevas. Contrato regenerado.
  - **ADR-034 y ADR-035, «Aceptado»; ADR-018, cerrado en la parte del Bloque 7** (Borja, 15/12/2026).
  - CA-PR-113 cambia (Borja, 15/12/2026): la tabla de líneas se exige solo en la ficha; el editor lleva tarjetas a cualquier ancho.
  - Aplazados por Borja a `docs/pendientes.md`: R7-B-03, R7-B-04, clientes duplicados al confirmar dos propuestas a la vez y las dos reglas que repite la SPA.
  - `docs/plan-verificacion-kapataz.md` lleva OWASP Top 10:2025 y OWASP GenAI LLM Top 10 2026. Los marcadores `owasp("LLM0X")` siguen con la numeración de 2025; migrarlos está apuntado allí.
  - Proxy: la configuración de nginx de `docs/operacion/despliegue.md` no registra la query en ninguno de los dos puertos.
  - **Verificación del hilo principal:** backend con estáticas y trazabilidad en verde; con PostgreSQL, 4671 pruebas pasan y 14 saltadas por Windows o Tesseract, en una sola pasada; cobertura de `domain/` del 99 % y total del 96 %. Frontend con type-check, eslint, 631 pruebas y build. Deshaciendo uno a uno 18 arreglos de la SPA, alguna prueba falla siempre.
  - **Recorrido en navegador (Chromium, 390 y 1280 px, servidor en memoria y datos sintéticos):** deshacer, descartar la versión nueva, corte de red, duplicar, búsqueda y precio, bien; axe sin infracciones y sin desbordes en las pantallas recorridas. Los arreglos no los ha vuelto a mirar `revisor-codigo`.
- **Siguiente acción:** comprobar el CI de la PR #15 sobre el último commit y, con permiso de Borja, sacarla de borrador e integrarla. Después, en un PR aparte desde `main`, el README del cierre del Bloque 7; y, en una sesión nueva, el Bloque 8.

## Pendiente

Solo lo del bloque en curso. Lo de bloques futuros y lo que depende de terceros está en `docs/pendientes.md` (Borja, 24/11/2026). Lo nuevo que no sea de este bloque se apunta allí.

- README, al cerrar el bloque: su párrafo sobre los agentes dice que el hilo principal delega el desarrollo; ya no es así desde el 15/12/2026.
- Fuentes del chat: los presupuestos ya tienen vista, pero se citan sin enlace (RF-CO-03, CA-CH-25; `docs/pendientes.md`). Decidir con Borja si entra en este bloque.
- CI, job `imagen`: el paso «Logs de Compose si algo falla» ya no falla si el job cae antes del arranque (en `main` desde `0bd455c`). Aún no se ha visto en una ejecución fallida con el arreglo; el fallo del 09/12/2026 fue en `deps-vue-i18n`, que no lo tenía.

## Trampas del entorno

- **Python en Windows:** no hay `python` en el PATH (el de `WindowsApps` es el acceso directo a la Microsoft Store), y `python3` desde Bash se queda colgado esperando. En `backend/`, todo va con `uv run …`; fuera, con `uv run --no-project --python 3.12 python …`.
- **Docker Desktop:** hay que arrancarlo a mano antes de las pruebas de integración o de `deploy/local-up.sh`.
- **HTTPS local:** entrar por `https://localhost:8443` deja HSTS fijado para `localhost` y rompe `http://localhost:8000`; se entra por la IP o por `127.0.0.1`. Mezclar órdenes de Compose a mano con `local-up.sh` recrea `kapataz-db` sin perder datos (la ruta del proyecto llega escrita de dos formas).
- **psycopg y el worker en Windows:** psycopg no funciona con el bucle de eventos por defecto de Windows. Las pruebas de la cola usan `SelectorEventLoop`; el worker solo corre en el contenedor Linux.
- **Logs de procrastinate:** escribe los argumentos de cada tarea. Hoy solo son identificadores y así debe seguir (nada de datos personales en logs).
- **Red `kronoqr-app` en el portátil:** existe y es la del entorno de desarrollo de KronoQR (`kronoqr-nginx`, `kronoqr-postgres`). Kapataz se une a ella en local igual que en el servidor. No hay que borrarla nunca.
- **PostgreSQL de pruebas:** las de integración necesitan `TEST_DATABASE_URL` (y `TEST_DATABASE_MIGRATION_URL` si se separan los roles). Sin ella, se saltan con su motivo. La skill `kapataz-verificar` monta uno desechable con los roles del CI.
- **Finales de línea:** `.gitattributes` fuerza LF en `*.sh`, `Dockerfile` y `*.yml`. Con CRLF fallan el init de PostgreSQL y los scripts de despliegue.
- **vitest en Windows:** desde Git Bash con `cd /d/...`, todas las suites fallan con `Cannot read properties of undefined (reading 'config')`, porque el módulo `vitest` se resuelve dos veces. Hay que lanzarlo desde una ruta con la unidad en mayúscula (`cd 'D:\Trabajo\...'`). En el CI de Linux no pasa.
- **Prettier en Windows:** con `core.autocrlf=true`, `npm run lint` falla en local en 9 ficheros de configuración de `frontend/` (CRLF en la copia de trabajo y LF en el índice). En el CI de Linux pasa; no es un error del código.
- **Escapes Unicode con Write y Edit:** las herramientas convierten `\u00a0`, `\u2028` y otros escapes del contenido en el carácter literal (también en Markdown). En ficheros con expresiones regulares, usa `\N{NO-BREAK SPACE}` o escribe esas partes con un script de Python, y comprueba después que no han entrado caracteres invisibles.
- **Puertos reservados en Windows:** los rangos 55458-55657 están reservados por el sistema; un contenedor publicado en, por ejemplo, el 55471 no arranca. Usa puertos fuera de ese rango (55440 o 56481, por ejemplo).
- **mypy de las pruebas:** el CI pasa `uv run mypy --strict` y además `uv run mypy tests`, con la configuración propia de `pyproject.toml`. La orden de `CLAUDE.md` (`mypy src`) no cubre las pruebas, así que hay que pedir las dos en cada encargo.
- **gitleaks en el CI:** el checkout trae todas las ramas y gitleaks las revisa todas. Un falso positivo en una rama de trabajo bloquea cualquier PR hasta que su huella esté en el `.gitleaksignore` de `main`.
- **Trivy en local:** sobre la carpeta de trabajo montada desde Windows agota el tiempo (5 minutos). Pasarlo sobre una exportación de `git ls-files -co --exclude-standard`, que además es lo que ve el CI.
- **ShellCheck en PowerShell:** no expande `deploy/*.sh`; hay que lanzarlo desde Bash.
- **`git show rama:ruta` en Git Bash:** convierte la ruta a formato Windows y falla; hay que exportar `MSYS_NO_PATHCONV=1`.
- `docs/consultas/` está en `.gitignore`: las consultas a profesionales son privadas y solo existen en local.
- `docs/01-especificacion.md` se genera desde §1 y §3 del plan: si cambia un RF, RN o RNF, se cambia en el plan y se regenera, o se editan los dos a la vez.
- Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado; solo se ha revisado la sintaxis a mano.
- markdownlint avisa de MD060 en todas las tablas (estilo compacto `|---|`, el mismo del plan). No es un error.
