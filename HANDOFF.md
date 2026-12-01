# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo.

## Estado y objetivo actual

- **Bloques 0 a 3:** cerrados. PR #3 integrado el 12/11/2026 (`12e5edb`), PR #4 el 17/11/2026 (`c4a95c0`), PR #5 el 19/11/2026 (`7ce0758`) y PR #7 el 21/11/2026 (`ace2caf`). La prueba del Bloque 1 con un móvil real queda pendiente como excepción aprobada (ver `docs/pendientes.md`).
- **Bloque 4:** cerrado. PR #8 integrado el 30/11/2026 (`e4b32c0`), con la evaluación con Claude real (fase 6) aplazada por presupuesto como excepción aprobada (`docs/pendientes.md`); Borja avisará cuando se pueda lanzar.
- **Trabajo en curso: PR de limpieza** (rama `limpieza-post-bloque-4`, PR #9 en borrador, desde el 30/11/2026). Alcance: `docs/pendientes.md` → «PR de limpieza». Después, el Bloque 5.
  - Hecho y subido hasta `75ea405` (01/12/2026, CI en verde): plataforma (F-01, `kapataz-migrate`), autenticación (F-02, F-04, F-07, F-08, revocación de sesiones), ingesta y seudonimización, dominio y glosario, CCC de los IBAN españoles, y calidad de las pruebas: marcador `infra("motivo")`, `PARTIAL_COVERAGE`, `CI_COVERAGE` (ADR-021, Borja, 01/12/2026: A03 y parte de A02 y A06 cubiertas por jobs de `ci.yml`), schemathesis, mypy de las pruebas, mutmut en el lock y M-06 a M-08.
  - Revisión de seguridad de cierre (01/12/2026, sin bloqueantes; detalle en Engram `limpieza/revision-seguridad`) y correcciones aprobadas por Borja: SL-01 (proceso aislado y Tesseract sin procesos ni hilos, grupo propio y `killpg`; `env -i` en el healthcheck del worker; verificado en Linux con el uid 10001 y RNF-17 idéntica a `docs/04` §7.2), SL-02 (`rollback.sh` comprueba el Compose destino con las reglas de hoy; `.env` fijo), SL-03 (`repr` sin datos personales en `domain/` y `application/`, también `filename` y `ChatTurn.text`), SL-04 (ADR-021 y `CI_COVERAGE`) y SL-05 (caracteres Cf en la seudonimización). Segunda pasada: todo cerrado; SL2-02 (`--project-name kapataz`) en este PR; SL2-01, SL2-03 y el seudónimo con invisible, a `docs/pendientes.md`. Verificado en local: ruff, format, mypy, 12 contratos, trazabilidad y 2367 pruebas sin PostgreSQL. La pila local se reconstruyó el 01/12/2026 (imagen `kapataz:local` con el árbol de trabajo; migraciones 0012 y 0013 aplicadas a la base local).
- **Bloque 4 (histórico)** (rama `bloque-04-ingesta`, del 23 al 30/11/2026). Decisiones de Borja del 23/11/2026:
  - RF-IN-05 se amplía: además de lo que no cuadra, van a revisión con motivo legible las facturas sin NIF del cliente (`falta_nif_cliente`, RN-F-06) y los documentos con contenido sospechoso (`contenido_sospechoso`, S3-03). Cambiado en la especificación, el plan, `docs/04` y el README.
  - F-03 (enumeración de cuentas en el registro) pasa al Bloque 10. El 24/11/2026, F-02, F-04, F-07, la revocación de sesiones y F-08 se adelantan al PR de limpieza (`docs/pendientes.md`).
- **Reparto del Bloque 4 por fases:** (1) `ingeniero-ia`: lectura de PDF (`PdfTextPort`, `OcrPort`) y seudonimización (`PseudonymizerPort`, `SanitizedPrompt`), sin llamar a Claude; (2) modelo de datos `documents` e histórico (ADR-017), `FileStoragePort`, deduplicación y cola (ADR-026); (3) clasificación, extracción y validación aritmética con `LlmPort` exigiendo `SanitizedPrompt`; (4) casos de uso, endpoints y SSE; (5) pantalla de revisión; (6) evaluación con Claude real (presupuesto a aprobar por Borja); (7) revisiones de cierre.
- **Calidad de la mutación:** PR #6 integrado el 19/11/2026 (`60e4c6f`). `domain/billing` está al 90,76 % (2392 mutantes, 2171 muertos, 221 supervivientes) solo con pruebas. En `invoice`, `billing_record` y `numbering` las pruebas comprueban el principio del mensaje con `match=` anclado (decisión de Borja: solo en las reglas fiscales); en el resto de módulos, no.
- **Bloque 3, datos sintéticos (histórico; decisiones de Borja del 20/11/2026 que siguen vigentes):**
  - `seed_demo.py` crea el espacio demo (`tenants.kind = 'demo'` con `parent_tenant_id`) y carga el profesional, los clientes, el catálogo y los presupuestos con el dominio. No emite facturas: el histórico son documentos importados (RF-IN-09) y sus PDF se cargan como documentos aprobados en el Bloque 4.
  - Hueco 1 de `docs/04-evaluacion-ia.md`: el 15 % de los PDF son escaneados, y todos llevan su JSON esperado.
  - Un `README.md` en la raíz que documente los documentos sintéticos. El README de portafolio completo sigue en el Bloque 11.
  - Los PDF van solo en `samples/`; `evals/extraction/` guarda los JSON emparejados por nombre y `manifest.json`.
  - El `total` de la verdad de referencia es el total impreso (base + cuota − IRPF); el Bloque 4 lo traduce al `total_amount` del dominio.
  - El NIF ausente sembrado tiene el motivo esperado `falta_nif_cliente` (RN-F-06; RF-IN-05 ampliado el 23/11/2026).
  - Los PDF del histórico no llevan marca visible de demostración; lo sintético consta en sus metadatos.
- **Hecho en el Bloque 3:** generador (`backend/tools/gen_synthetic.py` y `backend/tools/synthetic/`) con 156 PDF (23 escaneados, 18 con error sembrado, 8 «otros» y 5 trampas) y sus JSON. `gen_synthetic.py --check` regenera y compara. Los PDF se comparan por `content_sha256` y no byte a byte, porque zlib y libjpeg cambian entre plataformas.
  - `seed_demo.py` (`--account <email> --trade electricista|albanil`) con el caso de uso `LoadDemoSpace`, el rol de la app y una sola transacción. El id del espacio demo se deriva con `uuid5` a partir del de la cuenta, porque RLS no deja ver la fila desde la cuenta padre; pendiente de validar en la revisión. 884 pruebas pasan con PostgreSQL.
  - ADR-020 cerrado; el hueco 1 de `docs/04` está resuelto y el árbol del plan, al día.
  - Reparto: `qa-testing` hace el generador, los PDF, la verdad de referencia y la trampa; después `backend-fastapi` hace `seed_demo.py` y `arquitecto-python` cierra ADR-020 y el hueco 1; por último, el README y las revisiones.
- **`main`:** protegida desde el 17/11/2026, con el check `ci` obligatorio, la rama al día, conversaciones resueltas y también para administradores; sin force push.
- **Demo de portafolio y sin despliegue hasta el Bloque 12** (Borja, 17/11/2026; plan maestro §1.5, ADR-014): todo se construye y se prueba en local. La 1.0.0 es la demo que supera la Parte II, y publicarla no abre el registro mientras quede algún pendiente legal (RN-13).
- **Decisiones de Borja del 18/11/2026:**
  - `billing_chain_heads` guarda solo el enlace al último registro (`last_record_id`, nulo con la cadena vacía), con la clave foránea compuesta `(tenant_id, last_record_id)`. Recogido en §4.5 del plan y en la arquitectura §5.2.
  - La cuenta no lleva el email como nombre: `tenants.name` admite nulos y se rellena con los datos del profesional.
  - La factura guarda una copia de nombre, NIF y domicilio del emisor y del destinatario (§4.5 y arquitectura §5.2).
  - La huella del `BillingRecord` sigue desde ya el algoritmo oficial de la AEAT (especificación v0.1.2; ADR-012 modificado).
  - ADR-009 recoge el cálculo con `Fraction` y un solo redondeo, y el tope de `Money` (21.474.836,47 €), comprobado al crear el borrador.
  - RN-F-06 exige el domicilio del emisor y del destinatario (art. 6 del RD 1619/2012), en el plan y en la especificación.
  - Las dudas fiscales del cálculo quedan provisionales y van a la lista del asesor (más abajo).
- **Hecho en el Bloque 2:**
  - F-05 y M-03 de las revisiones del Bloque 1: fábrica común `add_account` para el registro y la cortesía, migración `0002_nombre_de_cuenta` (vacía los nombres existentes) y prueba A09 con un error de base de datos forzado contra PostgreSQL.
  - El fixture `captured_logs` pasa a `tests/conftest.py`.
  - **Dominio puro** (`arquitecto-python`; commit de la fase 2):
    - objetos de valor, `TaxId` con dígito de control, clientes, catálogo, presupuestos con versiones, facturas, rectificativas, cobros y `BillingRecord` con la huella oficial (los tres ejemplos de la AEAT como pruebas);
    - cálculo de importes, IVA de la obra, regla del 40 %, fases y rectificativa por exceso, en `domain/billing`.
  - **Pruebas de propiedades** (`qa-testing`): `test_totales_propiedades.py` y `test_fases_propiedades.py`, con un perfil de hypothesis `ci` (200 ejemplos, se activa con `CI`) y otro `exhaustivo` para lanzarlo a mano.
  - **Persistencia** (`backend-fastapi`; commit de la fase 3):
    - migración `0003_facturacion` con 13 tablas, RLS en todas, FK compuestas `(tenant_id, …)`, céntimos `INTEGER` con un único conversor (`persistence/money.py`) y permisos mínimos;
    - triggers `KZF02` (factura emitida, sus líneas y correcciones inmutables) y `KZF07` (registros solo actualizables en las columnas de envío; la cabeza solo avanza al registro siguiente; `UNIQUE (tenant_id, previous_record_id) NULLS NOT DISTINCT` impide bifurcar la cadena);
    - repositorios, unidad de trabajo ampliada, `Professional` en `domain/settings` e `IssueInvoice` (factura → cabeza → contador, en una transacción) con `NullBillingRecordSubmission`;
    - datos de partida para pruebas en `tests/billing_support.py` y fixtures en `tests/integration/persistence/conftest.py`.
  - **Concurrencia, inmutabilidad y aislamiento** (`qa-testing`; commit de la fase 4):
    - 20 emisiones en procesos separados (`spawn` y barrera) con una y con tres cuentas, F y R a la vez, la misma factura desde 10 procesos y relojes desfasados para RN-F-04; 10 de 10 repeticiones con cada configuración de roles;
    - inmutabilidad columna a columna con los dos roles;
    - recorrido del catálogo: toda tabla fuera de la lista cerrada tiene RLS y la política `tenant_isolation`, y toda FK entre tablas de negocio es compuesta. Una tabla de negocio nueva también hay que añadirla a `_seed_every_table`.
  - **Cierre (fase 4):** `TRUNCATE` rechazado también en `series_counters`, `billing_chain_heads` y `payments` (Borja, 19/11/2026; migración 0003, aún sin integrar). §4.5, la arquitectura §5.2 y las rutas de ADR-012 recogen lo construido.
  - **Correcciones de las revisiones de cierre** (aprobadas por Borja el 19/11/2026; commit de la fase 5):
    - S2-01: las funciones de la migración 0003 fijan `search_path` y nombran sus tablas con esquema; TEMPORARY retirado a PUBLIC y a `kapataz_app` (la migración falla si no lo consigue);
    - S2-02: la base de datos ata la emisión al contador y a la cadena (solo se inserta en borrador; el contador sube de uno en uno con su factura emitida; el alta coincide con emisor, número y fecha; un solo alta por factura; las rectificadas y fases anteriores citadas están emitidas); SQLSTATE nuevos KZF00, KZF01, KZF03, KZF04 y KZF12;
    - S2-04/I-02/I-01: la factura que sale de un presupuesto copia al emitir el destinatario y la vivienda y se le aplica RN-F-13; reglas del destinatario solo en `works_vat`; CHECK `ck_invoices_works_recipient`;
    - M-10: TRUNCATE con código neutro KZF00; I-03 e I-06 documentados en ADR-009, ADR-012 y la arquitectura §7;
    - I-05: cada puerto de §4.3 llega con el bloque que lo usa; ADR-017 se cierra en el Bloque 4;
    - CI: cobertura de `domain/` ≥ 90 %, regla de Semgrep contra `float` en `domain/billing` (`.semgrep/`) y `mutacion.yml` manual.
  - Segunda revisión de `seguridad-ia`: sin bloqueantes.
  - 787 pruebas con PostgreSQL y cobertura de `domain/` del 100 %.

### Bloque 0 (histórico)

- **Objetivo:** que el repositorio contenga todo el conocimiento del proyecto antes de la primera línea de código.
- **Estado:** cerrado. Condiciones de Anthropic (ADR-029) aceptadas por Borja el 12/11/2026.
- **Hecho:**
  - `CLAUDE.md` y los 10 agentes de `.claude/agents/`, copiados del plan.
  - `docs/01-especificacion.md`, generado del plan: 141 identificadores y 33 escenarios.
  - `docs/02-arquitectura.md`, con §Diseño alineada con la marca de kodigolab.es.
  - `docs/03-modelo-amenazas.md` y `docs/04-evaluacion-ia.md`.
  - ADR-001 a ADR-033 con su índice en `docs/adr/README.md`.
  - `.engram/` añadido a `.gitignore`.
- **Decisiones aprobadas por Borja el 12/11/2026** (aplicadas al plan, la especificación, la arquitectura, el modelo de amenazas y los ADR):
  1. Se bloquea la cabeza de la cadena (`billing_chain_heads`) antes que el contador.
  2. RN-F-04 se comprueba con el contador ya bloqueado.
  3. Excepción de RN-03 para importes con IVA incluido: la cuota es la diferencia.
  4. Los esquemas Pydantic de las herramientas van en `application/agent`.
  5. Clases en inglés; las herramientas del agente, en español.
  6. Tablas nuevas: `tenants.kind`, `platform_admins`, `platform_audit_events` y `submission_authorizations`.
  7. Tablas globales sin RLS en una lista cerrada, y agregados del superadministrador con `SECURITY DEFINER`.
- **Arreglos menores aprobados y aplicados:**
  - gemelos `Fake` que faltaban;
  - marcador `owasp`;
  - ADR-030 se cierra en el Bloque 6;
  - RNF-01 incluye los datos del profesional;
  - `static/` y `docs/api/` en el árbol;
  - Semgrep y gitleaks en el stack;
  - `Payment` en el glosario.
- **Diseño:** paleta y tipografía de kodigolab.es (terracota, crema y marrón; Poppins e Inter), con el botón y los enlaces en `#B04E24` para cumplir AA. Los contrastes están en §Diseño.

## Siguiente acción

1. Bloque 4, fase 1 hecha (23/11/2026, en `5b084ff`): lectura de PDF en proceso aislado, seudonimización en tres capas y `SanitizedPrompt`; Tesseract, Presidio y spaCy en la imagen (+209 MB comprimida) y en el CI. Sobre los 156 PDF: 23 al OCR, máximo 1,98 s por documento, 0 fugas y 100 % de nombres no registrados (optimista: reglas ajustadas sobre el mismo conjunto). Verificado en local: ruff, mypy, 9 contratos, trazabilidad, `uv lock --check` y 886 pruebas (las de PostgreSQL y Tesseract, en el CI). Propuestas que esperan a Borja al cerrar el bloque: límites de PDF en ADR-010 (20 MiB, 50 páginas, 512 MiB, 30/60 s), metodología de RNF-17 (identificadores deformados por el OCR, conjunto no usado para ajustar), custodia de la tabla de equivalencias (ADR-030), huella de los modelos locales (LLM03) y el texto invisible de los PDF para `seguridad-ia`.
2. Dominio hecho (23/11/2026, `arquitecto-python`, ya en la rama): `domain/documents` con estados, motivos de revisión de RF-IN-05 ampliado, validación aritmética pura (coincide con los motivos esperados de los 148 documentos con extracción) e histórico. ADR-017 cerrado en diseño; Borja aprobó ese día las propuestas A (`historical_quotes`) y B (el histórico comparte `Money`, `Quantity` y `Percentage`, no `LineItem`). Con la fase 1, 1285 pruebas en local y todo en verde. Commit local `5b084ff` (sin push), con el visto bueno de Borja.
3. Fase 2 hecha (24/11/2026, `backend-fastapi`, en commit con el visto bueno de Borja): migraciones 0005 (documentos, ADR-017) y 0006 (procrastinate 3.12 en su propio esquema), `FileStoragePort` local con `UPLOADS_DIR`, deduplicación por hash, `ImportDocument`/`IngestDocument`, worker con reintentos, recuperación de tareas atascadas y latido para el healthcheck. Corregida una carrera del almacenamiento en Windows (`Path.resolve()` con `\\?\` mientras se crea la carpeta). Verificado: ruff, format, mypy, 9 contratos, trazabilidad, `uv lock --check`; 1740 pruebas con PostgreSQL desechable (5 saltadas: Tesseract y RLIMIT_AS) y 1496 sin él. Borja aprobó el 24/11/2026: la clave del fichero se deriva (`source_file_key`) y ADR-017 se ajusta; la alerta de cola atascada pasa al Bloque 10.
4. Fase 3 hecha (24/11/2026, `ingeniero-ia`, en commit con el visto bueno de Borja): `StructuredLlmPort` (solo páginas de `SanitizedPrompt`; `LlmPort` del chat sigue igual hasta el Bloque 6), `ClaudeStructuredLlm` con salida `json_schema` y `effort` explícito, prompts versionados en `application/interpretation/prompts/`, importes como cadenas pasadas a `Decimal` por el dominio, reidentificación por documento, contenido sospechoso por reglas locales y por el modelo, y contrato de import-linter que aísla `anthropic` en `infrastructure/llm`. Migración 0007 `platform_settings` (una fila, modelo y `effort` por ruta, todo NULL al nacer, solo `SELECT` para la app); sin clave o sin modelo, el documento falla con «IA no disponible». Sin `ANTHROPIC_API_KEY`, el worker usa `PendingInterpreter`. `anthropic` instala `httpx2` y cambió el manejo de cookies del `TestClient` (ajustada `test_login_renueva_la_sesion_y_revoca_la_anterior`). Verificado: ruff, format, mypy, 10 contratos, trazabilidad, `uv lock --check`; 1837 pruebas con PostgreSQL desechable y 1584 sin él. Estimación: ≈8 k tokens de entrada y ≈$0,08 por documento con dos llamadas; fase 6 ≈$50-75 por nivel de `effort`. Falta de la fase: `ai_usage` y el límite por cuenta (ADR-028), `RecordingLlm` (docs/04 §3.3), posiciones de los campos (`FieldLocation`) para la revisión y la lectura de los metadatos del PDF. En las trampas, las reglas locales no detectan `texto_oculto`.
5. Decisiones de Borja del 24/11/2026 sobre la fase 3: `platform_settings` aprobada tal cual (el modelo se fija por SQL con el rol propietario hasta el Bloque 10); `INVALID_EXTRACTION` no se reintenta en la cola, pero sí a mano (`FailureReason.is_retried_automatically`); una llamada frente a dos se mide en la fase 6; el texto invisible y los metadatos del PDF van a la revisión de cierre de `seguridad-ia`. Abierto: qué NIF es campo crítico en RNF-06 (el arnés mide emisor y cliente).
6. Orden aprobado por Borja el 24/11/2026: ronda de decisiones → fase 3b (ver «Pendiente») → fases 4 a 7 → PR del Bloque 4 → PR de limpieza (`docs/pendientes.md`) → Bloque 5.
7. Decisiones de Borja del 24/11/2026: commit de la fase 3b hasta aquí; para RNF-17, los cuatro arreglos de `ingeniero-ia` (mayúsculas y vecinos con mayúscula, entidades parcialmente sustituidas, líneas de una celda unidas, diccionario tolerante al OCR en escaneados), ajustados sobre el lote de ajuste y medidos sobre un lote de reserva nuevo; cuatro campos opcionales en `Professional` (nombre comercial, teléfono, email e IBAN) con la migración 0009; se mantienen las reglas locales sobre los metadatos.
8. `Professional` ampliado (24/11/2026, `backend-fastapi`, sin commit): `trade_name`, `phone` (`PhoneNumber`, E.164), `email` (`EmailAddress`) e `iban` (`Iban`, mod-97, `repr` oculto), migración 0009 con CHECK de forma normalizada; 2094 pruebas con PostgreSQL según el agente.
9. RNF-17 hecho (25/11/2026, `ingeniero-ia`, sin commit): los cuatro arreglos, el lote de reserva regenerado (semilla 20261127, `docs/04` §4.2) y los campos del profesional en el diccionario. Con Tesseract 5.5.0 en Linux (imagen `kapataz-pruebas-linux:bloque4b`), en la reserva: 331/336 nombres no registrados (98,51 %; 5 fallos con 6 admitidos, todos en textos) y 0 fugas; en la primera importación, 393/398 y 0 fugas; el lote de ajuste, con 0 fugas. La reserva ya se ha medido dos veces con el mismo código: arreglar cualquiera de los 5 fallos obliga a otra semilla.
10. Fase 4 hecha (25/11/2026, `backend-fastapi`, sin commit): 12 operaciones en `/api/documents` (importar, listar, SSE de progreso, ver, fichero, corregir, aprobar, candidatos de cliente, excluir, reabrir, reintentar y reclasificar) con un caso de uso por fichero, migración 0010 (índice del listado), avisos por `NOTIFY` repartidos por cuenta con `resync` si se pierden, y pruebas de contrato, de integración y de logs. Verificado por el hilo principal: ruff, format, mypy, 11 contratos, trazabilidad y 1873 pruebas sin PostgreSQL; según el agente, 2174 con PostgreSQL desechable.
11. Commit `f283a72` (25/11/2026) con la 3b, RNF-17 y la fase 4, aprobado por Borja. Medición oficial de RNF-17 sobre ese commit registrada en `docs/04` §7.1 y §7.2 (`rnf17-2026-11-25`): se cumple en los dos lotes y en los dos escenarios, con las mismas cifras; conceptos tapados en la reserva, 0/40 con el medidor corregido.
12. Fase 5 hecha (25 y 28/11/2026; commit con el visto bueno de Borja del 28/11/2026):
    - `ui-ux`: especificación en `docs/05-diseno-importacion.md`, `BaseBadge`, `BaseAlert` y los tokens de marca del PDF.
    - `arquitecto-vue`: cliente de las 12 operaciones, store `documents` con SSE y reconexión, visor `pdfjs-dist` 6.5.438 sin scripts ni anotaciones (worker empaquetado, bajo demanda), rutas `/documentos` y `/documentos/:id` según `docs/05`, con pestañas en el móvil y el aviso de envío a Claude (P5).
    - `backend-fastapi`: P1 (excluir desde `needs_review`, `ready`, `approved`, `failed` y `discarded`; migración 0011, ADR-017 ajustado), P2 (`review_reason_count`), P8, P9 y P10 (`ApprovalBlockedProblem`).
    - Decisiones de Borja del 25/11/2026: pestañas en el móvil; P1, P2 y P5 en este bloque; P3, P4, P6 y P7 a `docs/pendientes.md`.
    - Desviaciones menores de `docs/05`: las líneas van como tarjetas también en escritorio y, entre 640 y 1023 px, PDF y datos apilados. «Solo lectura» (RN-12) solo se activa con `suscripcion-inactiva`.
    - Prueba manual en el navegador (parte 1, sin clave de la API) superada por Borja el 28/11/2026. Salieron y se arreglaron: el visor en blanco y «vibrando» en Chrome (bucle de `ResizeObserver` con la barra de scroll; `scrollbar-gutter: stable`, solo repinta si cambia el ancho, «Ajustar al ancho» desactivado con zoom 1); encabezados «Documento original» y «Datos extraídos» en los paneles (Borja: sin cambiar anchos); `id="contenido"` en los `main` de Documentos para «Saltar al contenido».
    - Cabecera mínima con «Kapataz» y los enlaces Chat y Documentos (Borja, 28/11/2026); el menú completo sigue en el Bloque 10 (RF-CF-03), anotado en §Diseño de `docs/02`.
    - Verificado el 28/11/2026: type-check, eslint, 98 pruebas de vitest y build; ruff, format, mypy, 11 contratos, trazabilidad y 1944 pruebas del backend sin PostgreSQL (las de PostgreSQL y Tesseract, en el CI). Comprobado en la app real con Chromium sin ventana (sesión temporal en `sessions`, borrada después).
    - Trampa: un agente hizo `git stash`/`pop` con otro trabajando en paralelo. En los encargos en paralelo se prohíben stash, checkout y reset.
13. **Siguiente: fase 6, evaluación con Claude real** (Borja dio el visto bueno en principio el 28/11/2026, con unos 50-75 $ por nivel de `effort`). Protocolo de `docs/04` §4.1; el arnés ya existe (`backend/tests/evals/test_extraccion_llm.py`, necesita `ANTHROPIC_API_KEY`, `KAPATAZ_EVAL_DATABASE_URL`, `KAPATAZ_EVAL_APPROVED` y `KAPATAZ_EVAL_OUTPUT`). Antes de gastar: completar el arnés según §4.1 (3 repeticiones, estabilidad, variante sin seudónimos, coste desde `ai_usage`), estimar el coste con los precios del día y proponer modelo y `effort` (los fija Borja como superadministrador en `platform_settings`), y que Borja confirme la cifra y el número de niveles. La clave la pone Borja en su máquina; nunca pasa por el chat. Ahí se ve también lo que no se pudo probar sin clave: campos, marcas, motivos, el 409 y el cliente.
    - Después: fase 7 (revisiones de cierre de `seguridad-ia` y `revisor-codigo`) → PR del Bloque 4 (aprobado por Borja el 28/11/2026).
14. **Fase 7 adelantada (28/11/2026) y plan aprobado por Borja el 29/11/2026.** Revisiones sobre `77d0fe8`, sin bloqueantes. Hallazgos R4-01 a R4-15 y S4-01 a S4-12, con el detalle en Engram (`bloque-4/revisiones-cierre`). Fase 6 preparada por `ingeniero-ia` sin gasto: arnés completo en `backend/tests/evals/` (README, `evaluar.sh`, `.env.eval` ignorado por git) y estimación en `docs/04` §4.1. Decisiones (Engram `bloque-4/decisiones-cierre-plan`; el tope de 60.000 caracteres por documento, aprobado el 29/11/2026, en `bloque-4/decisiones-cierre`):
    - R4-01: una casilla por código de aviso. R4-06/S4-09: RN-12 se aplica ya en corregir, aprobar, excluir y reabrir. R4-07: prueba estructural de solo lectura ahora; las dos de consultas, al bloque de las consultas.
    - Fase 6: opción A en dos tramos (prueba corta de 5 documentos y barrido low/medium/high; después la confirmación ×2 y la variante sin seudónimos, también aprobada). 67 $ estimados, 87 $ con +30 %; se enseñan los datos reales antes del tramo 2.
    - Umbrales: clasificación ≥ 97 % y los 8 «otro» bien; confianza ≥ 50 % de los críticos erróneos (si hay 10 o más); RNF-05 con p95 < 30 s y máximo < 60 s, provisional en el portátil.
15. **Correcciones hechas (29/11/2026; commit con el visto bueno de Borja):**
    - Frontend (`arquitecto-vue`): R4-01 (una casilla por código, «Lo dejo así (los N avisos de este tipo)»), R4-02 (lote y avisos de IA desde el SSE y `?status=…`, con cualquier filtro), RN-12 en la revisión (solo lectura tras `suscripcion-inactiva`), R4-03 (58 pruebas nuevas), parte de R4-15 (`status.ts`) y tandas de 2 con reintento ante 429.
    - Backend: R4-04 (`normalize_printed_tax_id` y `TaxId.from_printed`, un solo criterio), R4-07 (prueba de solo lectura del histórico; las dos de consultas al Bloque 6), R4-06 (RN-12 en corregir, aprobar, excluir y reabrir), R4-11 (un 400 da `INVALID_EXTRACTION`, sin reintento automático).
    - S4-01: 2 ficheros por petición (41 MiB, cabe en el nginx de 50m), `TMPDIR=/var/tmp` en un tmpfs de 192m. S4-13: `UploadSlotsMiddleware` pide sesión antes del hueco, con 4 huecos en total y 2 por cuenta.
    - S4-02: `MAX_DOCUMENT_CHARS` = 60.000 (aprobado), la reserva cuenta la entrada estimada (1,5 caracteres por token + 500) y la ingesta tiene un tope de 900 s.
    - S4-03 y S4-16: reglas en singular, de ocultar algo al usuario y sin caracteres Cf. S4-14: NIF con barra o espacio duro, también en `verify`; el lote de ajuste de RNF-17 sale idéntico. S4-15: `ai_usage` se cierra ante la cancelación.
    - S4-04: casilla de pdf.js en el plan, `docs/03` y `docs/05`. S4-17 y S4-18: arnés sin `.env*`, montajes de solo lectura, clave solo en la terminal y fallo cerrado sin precio.
    - Umbrales, variante sin seudónimos y presupuesto anotados en `docs/04` §4.1. Lo aplazado (R4-05, R4-08 a R4-10, R4-12 a R4-15, S4-05 a S4-08, S4-10, S4-11, S4-19, S4-20 y residuos de S4-14), en `docs/pendientes.md`.
    - Tres pasadas de `seguridad-ia`; la última no ve nada que impida el commit ni la evaluación. Verificado: ruff, format, mypy, 11 contratos, trazabilidad, OpenAPI al día, 2120 pruebas del backend sin PostgreSQL; 148 de vitest, type-check, eslint y build.
16. **Fase 6 aplazada (Borja, 30/11/2026):** sin presupuesto por ahora; él avisará cuando se pueda lanzar. Queda como excepción aprobada en `docs/pendientes.md` y en el criterio de terminado del Bloque 4 del plan maestro; debe hacerse antes de la 1.0.0. Lo que sigue describe cómo lanzarla cuando toque.
17. PR #8 integrado el 30/11/2026 (`e4b32c0`). El primer CI de la rama sacó dos fallos, ya arreglados: Semgrep (`text(f"…")` en `platform_settings.py`, ahora una consulta literal por ruta) y Trivy (falsos positivos de secretos en los docstrings de `anthropic`, con una excepción por ruta en `.trivy/secret-allow.yaml`). Pasada corta de `seguridad-ia` sin bloqueantes; S4-R-01 y S4-R-02 van al PR de limpieza.
    - **Siguiente: cerrar el PR de limpieza** (rama `limpieza-post-bloque-4`, PR #9) → Bloque 5. Correcciones de la revisión de seguridad en `75ea405`, subidas, con el CI entero en verde (01/12/2026). Prueba de Borja en un navegador real de las cookies `__Host-` y el registro (F-02), superada el 01/12/2026, y restos manuales (`DATABASE_MIGRATION_URL` del `.env.local`, `backend/src/kapataz/static/`), hechos. Queda: sacar el PR de borrador e integrarlo.
18. Tramo 1 de la fase 6, cuando Borja lo lance ( guía paso a paso para él en `docs/pruebas_IA_coste/README.md`, con el script `prueba-corta.ps1`). Prueba corta de 5 documentos (≈0,35 $) y, tras comparar los tokens con la estimación, barrido de low, medium y high ×1 (≈35 $). Total estimado ≈60 € (87 $ con margen). Detalle técnico en `backend/tests/evals/README.md`: base de datos desechable, modelo y `effort` en `platform_settings`, y la clave solo en la terminal (`Read-Host -AsSecureString` en PowerShell 5.1). Después, el tramo 2 con el visto bueno de Borja sobre los datos reales, el registro en `docs/04` §6 y §7, la condición de S4-07 (¿marca el modelo `texto_oculto`?) y el PR.

## Pendiente

Solo lo del bloque en curso. Lo de bloques futuros, el PR de limpieza que va justo después del Bloque 4 y lo que depende de terceros está en `docs/pendientes.md` (Borja, 24/11/2026). Lo nuevo que no sea de este bloque se apunta allí.

### Bloque 4: fase 3b de cierre (antes de la fase 4; orden aprobado por Borja el 24/11/2026)

Hecho el 24/11/2026 (sin commit): `ai_usage` y límite mensual por cuenta con reserva y bloqueo de la fila de la cuenta (migración 0008, `MeteredInterpreter`, `AI_MONTHLY_TOKEN_LIMIT` provisional); S2-03 (traza segura sin `DETAIL` de PostgreSQL) y S2-09 (NIF con K, L o M); histórico de la demo en `seed_demo.py` (84 facturas que cuadran, sin trampas; `--without-history`); lote de reserva de RNF-17 (`samples/holdout/`, `evals/privacy/holdout/`: 12 PDF, 6 escaneados, 300 textos, 336 nombres no registrados); `holder`/`registered`/`common_words` en la verdad de referencia (esquema 1.1.0); S3-R-07 (`_INK_DELTA` 96 → 40); Tesseract fijado con huella y `test_llm03_huella_modelos_locales`. Ya estaban hechos los motivos `contenido_sospechoso` y `falta_nif_cliente` y la traducción del total impreso. Verificado: 1930 pruebas con PostgreSQL desechable y 1666 sin él; `--check` de los dos lotes.

Queda:

- **Decisiones de Borja del 25/11/2026:**
  - El criterio de RNF-17 no cambia.
  - El medidor de «conceptos tapados» deja de contar los nombres bien sustituidos.
  - ADR-020 pasa a la semilla 20261127 (hecho).
  - Las poblaciones y «Bizum» se quedan como están.
  - schemathesis va al PR de limpieza (`docs/pendientes.md`).
  - Se acepta el `resync` del SSE tras un corte.
  - Commit de la fase 3b y de la fase 4, y medición oficial de RNF-17 sobre el commit limpio.
- **Para la revisión de cierre:**
  - `api/errors.py` importa `infrastructure/persistence/sql_errors.py` para traducir KZF08 y KZF02; lint-imports lo acepta.
  - Para `seguridad-ia`:
    - el NIF de un cliente no registrado que el OCR deforma llega visible a Claude, y RNF-17 no lo cuenta (riesgo anotado);
    - el texto invisible de los PDF: las reglas locales no detectan la trampa `texto_oculto`;
    - si bastan las reglas locales sobre los metadatos del PDF.
- **Para la fase 5:** pdf.js desde `/file` (siempre `attachment`), `DocumentProgressOut` en `components` para tipar el SSE, releer el listado con `ready` y `resync`, y mostrar `pending_reasons` del 409 al aprobar (enviar `acknowledged` y `customer_id`).

Hecho además (24/11/2026, sin commit): `RecordingLlm`/`ReplayingLlm` en `tests/evals/`; posiciones de los campos desde pdfplumber y Tesseract (cobertura 87,8 % con capa de texto y 73,0 % con OCR, sin migración); metadatos del PDF acotados, nunca enviados; histórico de la demo con 84 aprobadas, 11 en revisión y 8 descartados entre los dos profesionales (los 3 presupuestos con errores quedan fuera); `AI_LIMIT_REACHED` sin reintento automático. Verificado: 1734 pruebas en Windows; 2009 en Linux con Tesseract y PostgreSQL (según el agente); `--check` de los dos lotes.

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
- **ShellCheck en PowerShell:** no expande `deploy/*.sh`; hay que lanzarlo desde Bash.
- `docs/consultas/` está en `.gitignore`: las consultas a profesionales son privadas y solo existen en local.
- `docs/01-especificacion.md` se genera desde §1 y §3 del plan: si cambia un RF, RN o RNF, se cambia en el plan y se regenera, o se editan los dos a la vez.
- Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado; solo se ha revisado la sintaxis a mano.
- markdownlint avisa de MD060 en todas las tablas (estilo compacto `|---|`, el mismo del plan). No es un error.
