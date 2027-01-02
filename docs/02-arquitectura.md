# Kapataz — Arquitectura

## 1. Introducción

Este documento describe cómo se construye Kapataz: contexto, contenedores, componentes, capas, puertos, modelo de datos y los dos flujos críticos (agente y emisión de factura). Cierra con la Definición de Terminado que aplica a todos los bloques.

- Qué hace el sistema y con qué reglas: [`01-especificacion.md`](./01-especificacion.md).
- Por qué se decidió cada cosa: los ADR de [`adr/`](./adr/), citados aquí como «ADR-NNN».
- Plan de construcción por bloques: [`00-plan-maestro.md`](./00-plan-maestro.md).
- Amenazas y controles: [`03-modelo-amenazas.md`](./03-modelo-amenazas.md).

Si este documento contradice la especificación o un ADR, mandan ellos. Se corrige este documento.

> **Aviso legal.** Las facturas son válidas y legales y el sistema es VERI\*FACTU. Aun así, ningún cliente real emite facturas hasta cerrar el Bloque 12, con la declaración responsable firmada y la validación de un asesor fiscal. Mientras quede algún pendiente legal, el registro está cerrado, también después de publicar la 1.0.0 (RN-13), y las cuentas existentes solo trabajan en el espacio de demostración (RN-F-09).

Los diagramas usan Mermaid. Los de C4 se dibujan como `flowchart` para que se vean en GitHub sin extensiones.

---

## 2. C4

### 2.1 Nivel 1 — Contexto

```mermaid
flowchart TB
    autonomo["Autónomo de oficio<br/>navegador del portátil o PWA en el móvil"]
    superadmin["Superadministrador<br/>dueño de la plataforma, TOTP obligatorio"]

    kapataz["Kapataz<br/>presupuestos, facturas, consultas<br/>e ingesta del histórico con IA"]

    claude["API de Claude<br/>Anthropic, solo texto seudonimizado"]
    proveedor["Proveedor de Verifactu<br/>envío por API, desde el Bloque 12"]
    aeat["AEAT<br/>sistema VERI*FACTU"]
    stripe["Stripe<br/>Checkout y Billing, tarjeta y PayPal"]
    smtp["Proveedor SMTP en la UE<br/>email transaccional"]
    copias["Copias fuera del servidor<br/>cifradas y en la UE"]

    autonomo -->|"HTTPS: chat, voz, PDF, presupuestos y facturas"| kapataz
    autonomo -->|"Paga la cuota en la página de pago"| stripe
    superadmin -->|"HTTPS: modelo, límites, costes y suscripciones"| kapataz

    kapataz -->|"Mensajes seudonimizados y herramientas"| claude
    kapataz -->|"Registros de alta y anulación"| proveedor
    proveedor -->|"Envío de registros"| aeat
    kapataz -->|"Crea sesiones de pago y gestiona suscripciones"| stripe
    stripe -->|"Webhooks firmados"| kapataz
    kapataz -->|"Verificación y recuperación de contraseña"| smtp
    kapataz -->|"Copia cifrada de BD y ficheros"| copias
```

Fronteras que importan:

- A Claude solo llega texto seudonimizado. Nunca un PDF, una imagen ni un audio (RN-11, ADR-030, ADR-029).
- Los datos de tarjeta no pasan por Kapataz: el pago se hace en la página de Stripe (ADR-016).
- El envío a la AEAT va por el proveedor detrás de `BillingRecordSubmissionPort`. Hasta el Bloque 12 el adaptador es nulo y no sale nada (ADR-012).

### 2.2 Nivel 2 — Contenedores

```mermaid
flowchart TB
    autonomo["Autónomo"]
    superadmin["Superadministrador"]

    subgraph navegador["Navegador o PWA"]
        spa["SPA Vue 3<br/>Vite, TypeScript, Tailwind, Pinia"]
    end

    proxy["Proxy del proveedor del VPS<br/>termina TLS y enruta al puerto 8000"]

    subgraph vps["VPS en la UE - Docker Compose"]
        api["api :8000<br/>FastAPI: API REST, SSE del chat,<br/>build estático de la SPA y HSTS"]
        worker["worker<br/>procrastinate: ingesta y embeddings"]
        voz["kapataz-voz<br/>procrastinate: transcripción<br/>sin salida a internet"]
        audio[("Audio en memoria<br/>tmpfs, nunca en disco")]
        db[("PostgreSQL<br/>datos con RLS, pgvector<br/>y cola de procrastinate")]
        files[("Almacenamiento de ficheros<br/>disco del servidor en v1,<br/>separado por cuenta")]
    end

    claude["API de Claude"]
    proveedor["Proveedor de Verifactu"]
    stripe["Stripe"]
    smtp["SMTP en la UE"]
    copias["Copias fuera del servidor"]

    autonomo --> spa
    superadmin --> spa
    spa -->|"HTTPS, mismo origen, cookie de sesión"| proxy
    proxy -->|"HTTP interno con X-Forwarded-For y X-Forwarded-Proto"| api
    api -->|"SQL con la cuenta fijada"| db
    worker -->|"SQL con la cuenta fijada"| db
    voz -->|"SQL con la cuenta fijada"| db
    api -->|"WAV de 16 kHz"| audio
    voz -->|"Lee y borra"| audio
    api -->|"Encola tareas con tenant_id"| db
    api --> files
    worker --> files
    api -->|"Chat con herramientas"| claude
    worker -->|"Clasificación y extracción"| claude
    api -->|"Registros, desde el Bloque 12"| proveedor
    api <-->|"Checkout y webhooks"| stripe
    api --> smtp
    db -.->|"Copia cifrada"| copias
    files -.->|"Copia cifrada"| copias
```

| Contenedor | Responsabilidad | ADR |
|---|---|---|
| Proxy del proveedor (fuera de nuestro Compose) | Única entrada desde internet. Termina TLS, redirige HTTP a HTTPS y enruta al puerto 8000 de la api. La BD y los servicios internos no se exponen (RNF-12). Las condiciones que debe cumplir están en ADR-014. | ADR-014 |
| api | FastAPI con uvicorn en el puerto 8000. Sirve la API, el SSE del chat y el build de Vue en el mismo origen: sin CORS y con cookies sencillas. Pone HSTS y las cabeceras de seguridad. Ejecuta el agente. | ADR-002, ADR-013, ADR-014 |
| worker | Proceso aparte con procrastinate. Ingesta y embeddings. Cada tarea lleva su `tenant_id`. Colas en §8, «Colas del worker». | ADR-026, ADR-007 |
| kapataz-voz | Worker de procrastinate con la misma imagen que solo atiende la cola `transcripcion`, una tarea a la vez, con Whisper cargado al arrancar (`python -m kapataz.voice_worker`). El modelo va en la imagen, fijado con su huella (`VOICE_MODEL`; `base` mientras no haya medida). Sin salida a internet y sin el `.env`: solo `APP_ENV`, `DATABASE_URL` y sus `VOICE_*`, ni la clave de sesión, ni la firma de las propuestas, ni la de Claude, ni la del SMTP (`VoiceWorkerSettings`; Bloque 9). 1 CPU y 1 GiB (`docs/operacion/despliegue.md` §13). | ADR-011, ADR-026 |
| Audio en memoria | Volumen `kapataz-audio`, un tmpfs de 64 MiB que solo montan la api y `kapataz-voz`, del usuario 10001 y con modo 0700. El audio dictado espera ahí hasta que se transcribe y se borra; nunca toca el disco ni entra en las copias (RF-VO-03). | ADR-011 |
| PostgreSQL | Datos de negocio con RLS, búsqueda de texto, pgvector y la cola de tareas. Sin Redis. | ADR-004, ADR-007, ADR-024 |
| Almacenamiento de ficheros | PDFs separados por cuenta, detrás de `FileStoragePort`. Disco del servidor en v1; S3 compatible en la UE después. | — |

### 2.3 Nivel 3 — Componentes del contenedor api

```mermaid
flowchart TB
    spa["SPA Vue"]

    subgraph cont_api["Contenedor api"]
        bootstrap["bootstrap.py y main.py<br/>composición de dependencias"]

        subgraph capa_api["api/"]
            routers["Routers FastAPI<br/>esquemas de entrada y salida"]
            auth["Autenticación y contexto de cuenta<br/>sesión en cookie, CSRF"]
            errores["Errores RFC 9457<br/>application/problem+json"]
            sse["SSE del chat"]
        end

        subgraph capa_app["application/"]
            casos["Casos de uso<br/>uno por transacción"]
            orquestador["Orquestador del agente<br/>bucle propio con tool use"]
            dto["DTO"]
            puertos["Puertos en application/ports<br/>LlmPort, PseudonymizerPort, SearchPort,<br/>EmbeddingPort, BillingRecordSubmissionPort..."]
        end

        subgraph capa_dom["domain/"]
            modulos["Módulos: billing, customers, catalog,<br/>documents, assistant, settings, accounts"]
            reloj["Puerto Clock"]
        end

        subgraph capa_inf["infrastructure/"]
            persistencia["persistence<br/>SQLAlchemy, repositorios, unidad de trabajo"]
            llm["llm: ClaudeLlm"]
            privacidad["privacy: PresidioPseudonymizer"]
            busqueda["search: HybridPostgresSearch"]
            otros["embeddings, speech, pdf, storage,<br/>email, jobs, fiscal, payments, logging"]
        end
    end

    db[("PostgreSQL")]
    claude["API de Claude"]

    spa -->|"HTTPS"| routers
    routers --> auth
    routers --> casos
    routers --> orquestador
    orquestador --> sse
    routers --> errores
    orquestador --> casos
    casos --> modulos
    casos --> puertos
    orquestador --> puertos
    casos --> dto
    casos --> reloj
    persistencia -.->|"implementa"| puertos
    llm -.->|"implementa"| puertos
    privacidad -.->|"implementa"| puertos
    busqueda -.->|"implementa"| puertos
    otros -.->|"implementa"| puertos
    bootstrap -.->|"conecta adaptadores con puertos"| capa_inf
    persistencia --> db
    busqueda --> db
    llm --> claude
```

| Componente | Qué hace |
|---|---|
| Routers | Reciben la petición, validan el esquema y llaman a un caso de uso o al orquestador. Sin reglas de negocio. No exponen entidades del dominio. |
| Autenticación y contexto de cuenta | Resuelve la sesión de la cookie y entrega al caso de uso la cuenta y el usuario. |
| Casos de uso | Uno por fichero y una transacción por caso de uso. Las herramientas de lectura del agente son casos de uso que devuelven DTO. |
| Orquestador del agente | Construye el contexto, seudonimiza, llama a `LlmPort`, ejecuta herramientas, crea `PendingAction` y emite por SSE (§6). |
| Puertos | Los de los adaptadores, en `application/ports` (§4.2). |
| Dominio | Entidades, objetos de valor, reglas RN y RN-F, y el puerto `Clock`. Python puro. |
| Adaptadores | Implementan los puertos. `bootstrap.py` los conecta. |

---

## 3. Capas y reglas de dependencia

Arquitectura hexagonal ligera en cuatro capas (ADR-001).

```mermaid
flowchart LR
    api["api/"] --> application["application/"]
    application --> domain["domain/"]
    api --> infrastructure["infrastructure/"]
    infrastructure -->|"implementa los puertos"| domain
    infrastructure -->|"implementa los puertos"| application
```

| Capa | Contiene | Puede importar | No puede importar |
|---|---|---|---|
| `domain/` | Entidades, objetos de valor, reglas RN, el puerto `Clock` | Biblioteca estándar | `application`, `infrastructure`, `api`, FastAPI, SQLAlchemy, SDK `anthropic`, librerías de E/S |
| `application/` | Casos de uso, orquestador del agente, DTO, puertos de los adaptadores (`application/ports`) y funciones puras que no son reglas de negocio, como el troceado y la fusión RRF de la búsqueda (`application/search`) | `domain` | `infrastructure`, `api` |
| `infrastructure/` | PostgreSQL y SQLAlchemy, búsqueda (texto de PostgreSQL y pgvector), Claude, seudonimización, embeddings (fastembed), Whisper, pdfplumber, Tesseract, ReportLab, XlsxWriter, ficheros, email, pagos, cola de tareas, Verifactu | `domain`, `application` (puertos) | `api` |
| `api/` | Routers, autenticación y contexto de cuenta, esquemas, errores RFC 9457, SSE | `application`, `infrastructure` | — |

Reglas fijas:

- El dominio no lee la hora del sistema. El tiempo entra por el puerto `Clock`; nunca `datetime.now()`.
- Un caso de uso es una transacción. Excepción (Borja, 02/12/2026): las tareas lentas del worker (la ingesta y el indexado) y las órdenes de administración (el reindexado) pueden partirse en transacciones cortas, para no tener una transacción abierta mientras trabaja la CPU, si cada una deja un estado coherente y la que escribe vuelve a comprobar, con bloqueo, lo que leyó la anterior. Hoy son `IngestDocument`, `IndexHistoricalDocument`, `IndexQuote` y `ReindexAccount` (ADR-001).
- El dinero es `Decimal` en el dominio y céntimos enteros en BD. El LLM nunca calcula importes (RN-01, RN-02, ADR-009).
- `bootstrap.py` y `main.py` son la raíz de composición: quedan fuera del contrato y conectan cada adaptador con su puerto.

### Contrato de import-linter

import-linter hace cumplir estas fronteras en CI. La configuración está en `backend/pyproject.toml` (`[tool.importlinter]`); este es su contenido:

1. **Contrato de capas** (`layers`), de arriba abajo: `kapataz.api`, `kapataz.infrastructure`, `kapataz.application`, `kapataz.domain`. Una capa solo importa las que tiene debajo. Así `application` solo ve `domain`, y `domain` no ve a nadie.
2. **Contrato de prohibición** (`forbidden`) sobre `kapataz.domain` y `kapataz.application`: no importan FastAPI, SQLAlchemy, `anthropic` ni las librerías de los adaptadores. Requiere analizar paquetes externos.
3. **La API no usa los casos de uso de administración:** `kapataz.api` no importa `kapataz.application.use_cases.admin`. Esos casos de uso actúan sobre una cuenta elegida por quien administra; en la API la cuenta es siempre la de la sesión (ADR-024).
4. **La API carga el espacio de demostración solo de la cuenta de la sesión** (S3-R-03): `kapataz.api` no importa directamente `kapataz.application.use_cases.demo_space_loader`, el núcleo que crea el espacio de la cuenta que recibe. La API llega a él solo a través de `SetUpDemoSpace` y `LoadDemoSpace`, que toman la cuenta del `AuthenticatedUser`; por eso el contrato lleva `allow_indirect_imports = true` (ADR-024). Lo mismo con `demo_space_billing`, que emite en la cuenta que recibe.
5. **La app no importa el generador sintético:** `kapataz` no importa `synthetic`, `gen_synthetic`, `seed_demo`, `demo_history`, `demo_billing`, `demo_export`, `agent_dataset` ni `tools`, que viven en `backend/tools/` y usan dependencias solo de desarrollo (ADR-020).
6. **La app no importa las pruebas ni el arnés de evaluación:** `kapataz` no importa `tests` (también `tests/evals`), `measure_ingestion`, `measure_retrieval`, `retrieval_dataset`, `measure_agent`, `eval_spend` ni `estimate_eval_cost` (`docs/04-evaluacion-ia.md` §3.3). Las herramientas de desarrollo (`export_openapi` y `traceability`) tienen su propio contrato. `tools/` no es un paquete de `kapataz`: import-linter ve sus módulos como externos y solo vigila los que nombra un contrato, así que `tests/unit/tools/test_contratos_de_tools.py` falla si un módulo de `tools/` no está en ninguno (R6-15).
7. **La API no conoce la persistencia** (R4-08, S4-12): `kapataz.api` no importa `kapataz.infrastructure.persistence`, `sqlalchemy`, `asyncpg` ni `psycopg`.
8. **Cada librería sensible, solo en su adaptador** (contratos `protected`, que valen para todo `kapataz`, también para otros adaptadores):
   - `pdfplumber`, `pdfminer`, `pypdfium2` y `reportlab`, solo en `kapataz.infrastructure.pdf` (ADR-010, T-42);
   - `xlsxwriter`, solo en `kapataz.infrastructure.export` (RF-FA-09);
   - `anthropic`, solo en `kapataz.infrastructure.llm` (ADR-005, ADR-030);
   - `fastembed`, y lo que trae (`onnxruntime`, `huggingface_hub` y `tokenizers`, con un contrato `forbidden` aparte), solo en `kapataz.infrastructure.embeddings` (ADR-007, LLM03): el adaptador comprueba la huella del modelo antes de cargarlo y no usa la red;
   - `pgvector`, solo en `kapataz.infrastructure.persistence` (ADR-007), que declara la columna `vector` en `tables.py`. Los vectores viajan como texto en SQL (`vector_literal`), así que ni `HybridPostgresSearch` ni el repositorio del índice necesitan la librería. El contrato lo añade la fase 2.3 del Bloque 5;
   - `presidio_analyzer` y `spacy`, solo en `kapataz.infrastructure.privacy` (ADR-030);
   - `pyotp` y `cryptography`, solo en `kapataz.infrastructure.security` (ADR-025);
   - `kapataz.application.ports.sanitized_prompt`, solo desde `application.ports.pseudonymizer` y `infrastructure.privacy`: un `SanitizedPrompt` solo lo acuña el seudonimizador (RN-11, ADR-030).

import-linter no detecta las reexportaciones: `from modulo_permitido import nombre_prohibido` pasa aunque `allow_indirect_imports` sea `false`. Por eso hay dos reglas:

- un caso de uso que envuelve un núcleo peligroso lo importa con un alias privado y declara `__all__`;
- las garantías de aislamiento se sostienen también con pruebas AST (`tests/security/test_api_aislamiento_estructural.py`, S3-R-08).

Si una importación rompe el contrato, CI falla. La solución nunca es relajar el contrato sin ADR.

---

## 4. Módulos del dominio, puertos y adaptadores

### 4.1 Módulos del dominio

Cada módulo es una carpeta en `src/kapataz/domain/`. Los nombres siguen el glosario de la especificación.

| Módulo | Responsabilidad |
|---|---|
| `billing` | `Quote` (ciclo de vida, versiones, envío y totales con `quote_totals`, ADR-034), `Invoice`, `CorrectiveInvoice`, `LineItem`, `Money`, `TaxRate`, `Series`, numeración, emisión, `BillingRecord` |
| `customers` | `Customer`, deduplicación, `TaxId` (validación de NIF, NIE y CIF) |
| `catalog` | `CatalogItem` (con archivado), precio habitual (`usual_price`), propuesta de precio con su origen (`price_proposal`, ADR-023) y unidades normalizadas (`units`) |
| `documents` | `SourceDocument` y sus estados, `Extraction` con confianza por campo, `ReviewReason` y validación aritmética por código, `HistoricalInvoice`, `HistoricalQuote` y `HistoricalLine` (§5.3, ADR-017), y la comprobación del emisor por NIF (`issuer_doubt`, RN-14, ADR-036) |
| `assistant` | Catálogo de herramientas (nombre y si son de lectura o de escritura), políticas de confirmación, transcripción. Los esquemas Pydantic que validan los parámetros de cada herramienta viven en `application/agent`, porque el dominio es Python puro |
| `settings` | Perfil del profesional, perfil fiscal |
| `accounts` | `Tenant`, `User`, `Subscription`, sesiones, límites de consumo de IA |
| `platform` | `PlatformAdmin` y los ajustes de la plataforma: modelo de IA, límites, plazos, registro y dirección de soporte (ADR-031) |
| `audit` | `AuditEvent`: eventos de negocio con actor, tipo y detalles de listas cerradas (ADR-035) |
| `purchases` | `Supplier` con su `SupplierTaxId`, `PurchaseDocument` con su `PurchaseKind`, `PurchaseLine`, total comprado (`PurchaseTotals`) y precio de coste (`CostPrice`) (§5.3, ADR-036). Bloque 9b. Ningún módulo de documentos para el cliente lo importa (contrato de import-linter, RN-15) |

Las reglas RN-01 a RN-06 y RN-F-01 a RN-F-13 viven en el dominio, no en la API.

Fuera de los módulos, `domain/spain_time.py` tiene la única zona horaria de España (`SPAIN_TIMEZONE`, `Europe/Madrid`) y `spain_date`, el día en España de un instante. Lo usan la fecha fiscal, el año del número de un presupuesto, su validez, las consultas y el consumo de IA (R6-06): ningún otro módulo crea su `ZoneInfo`.

#### Módulo `assistant` (Bloque 6, fase 2.0)

Python puro, con el tiempo por `Clock` (`src/kapataz/domain/assistant/`):

- **`tools.py`, catálogo:** las quince herramientas de §6 (`ToolName`, con el nombre en español que lee el modelo), su clase (`ToolKind`: lectura o escritura) y los parámetros que se pueden guardar en la traza. Una herramienta de escritura se llama `proponer_…` y siempre pide confirmación (`requires_confirmation`, RN-04). `traced_arguments` es una función pura que se queda solo con los parámetros declarados y, de ellos, con identificadores, fechas, importes en decimal, números, sí o no y valores de lista cerrada; el texto libre (un nombre, un concepto, una descripción) nunca llega a la traza. `traced_tool_name` guarda `desconocida` si el modelo llama a algo que no está en el catálogo, en vez del nombre que escribió.
- **`policy.py`, lista blanca (ADR-019, precisiones del Bloque 6):** `offered_tools(route)` da la lista fija de la ruta, siempre en el mismo orden, para no romper el prefijo del prompt caching; el chat ofrece las ocho de lectura, las cuatro de escritura (Bloques 7 y 8) y, al final, las tres de compras (Bloque 9b). `TurnToolPolicy` es la lista blanca del turno, que se aplica en el servidor al ejecutar: `decide(nombre)` devuelve ejecutar (lectura), proponer (escritura), no permitida o escritura tras sospechoso. Es inmutable: `after_result(suspicious=True)` da otra política sin escrituras para el resto del turno. Desde S6-06, el orquestador la crea ya sin escrituras si la conversación vio antes un resultado sospechoso (§6). Desde el Bloque 7 (P10) también limita las propuestas: una por turno (`MAX_PROPOSALS_PER_TURN`) y tres vivas por conversación (`MAX_LIVE_PROPOSALS_PER_CONVERSATION`); pasado el límite, `decide` devuelve `limite_de_propuestas`, y lo sospechoso se comprueba antes.
- **`pending_action.py`, `PendingAction` (ADR-018):** la propuesta de una herramienta de escritura. Estados `pending` → `confirmed` → `executed`, y `pending` → `discarded` o `expired`; caduca a los 30 minutos y se ejecuta una sola vez. El contenido es JSON canónico (claves ordenadas, sin `float` ni `Decimal`: los importes van como texto) con su huella SHA-256. `confirm` comprueba la cuenta y el usuario, la firma, el estado y la caducidad; la cuenta, el usuario y la firma dan el mismo error, y una excepción al verificar es un rechazo (fallo cerrado). Desde el Bloque 7, `mark_executed` guarda qué creó la propuesta (`ExecutionResult`: presupuesto, factura o cobro, el que corresponde a su herramienta), para que la tarjeta enlace a él (ADR-035); y `MAX_DECISIONS_PER_MINUTE` (10) es el límite de confirmaciones y descartes por usuario y minuto que aplica la API (P10).
- **`trace.py`:** `AgentRunOutcome`, cómo acaba un turno (`ok`, `max_iteraciones`, `limite`, `no_disponible`, `seudonimizacion`, `refusal`, `cortada`).

**Firma de las propuestas.** El puerto `PendingActionSigner` está en el dominio, como `Clock`, y no en `application/ports`: la regla «solo se confirma con la firma válida, y cualquier fallo es un rechazo» es del agregado, y el dominio decide qué se firma (`signing_message`: versión del formato, propuesta, cuenta, usuario, conversación, herramienta, huella y las dos horas, una por línea). Así ningún cambio en la aplicación puede dejar fuera de la firma al usuario o la caducidad sin tocar el dominio y sus pruebas. El secreto y el HMAC-SHA256 son de la infraestructura: `HmacPendingActionSigner` (`infrastructure/security/pending_action_signer.py`) exige un secreto propio de al menos 32 bytes, no lo enseña en el `repr` y compara con `hmac.compare_digest`. `bootstrap.py` lo crea con `PENDING_ACTION_SECRET`, que en producción es obligatorio; fuera de producción, sin él se usa uno aleatorio por proceso. Una regla de Semgrep prohíbe comparar firmas con `==`.

### 4.2 Puertos y adaptadores

`Clock` se define en `domain/`; el resto de puertos, en `application/ports/`. Cada uno tiene un adaptador real y, si lo indica la tabla, uno falso para pruebas. CI usa siempre el LLM falso determinista (ADR-008).

| Puerto | Adaptador v1 | Adaptador futuro | Carpeta en `infrastructure/` |
|---|---|---|---|
| `LlmPort` (chat con herramientas; solo acepta `SanitizedPrompt`) | `ClaudeLlm`, `FakeLlm`; el uso lo cuenta `MeteredLlm` | Otro proveedor | `llm` |
| `StructuredLlmPort` (extracción y clasificación de la ingesta; solo acepta `SanitizedPrompt`) | `ClaudeStructuredLlm`, `FakeStructuredLlm`; el uso lo cuenta `MeteredStructuredLlm` | Otro proveedor | `llm` |
| `ConversationStore`, `ConversationHistory` y `AgentTraceStore` (`AgentStore`): conversaciones con su texto, la lista para volver a ellas o borrarlas y las trazas del agente sin texto | `PostgresAgentStore`; en las pruebas unitarias, `InMemoryAgentStore` | | `persistence` |
| `BillingQueries` (consultas de lectura de las herramientas: emitidas e histórico) | `SqlBillingQueries`; en las pruebas unitarias, `ScriptedBillingQueries` | | `persistence` |
| `PurchaseQueries` (consultas de compras de las herramientas, en `PurchaseUnitOfWork` y aparte de las de ventas; ADR-036) | `SqlPurchaseQueries`; en las pruebas unitarias, el doble en memoria de `tests/fakes/memory_uow.py` | | `persistence` |
| `SuspiciousSourcesPort` (si un resultado de las consultas cita un documento importado con contenido sospechoso, o un cliente o un proveedor que aparece en uno; ADR-019, S6-06) | `SqlSuspiciousSources`; en las pruebas unitarias, `InMemorySuspiciousSources` | | `persistence` |
| `PendingActionRepository` (propuestas del agente pendientes de confirmar; en la unidad de trabajo, con la cuenta fijada) | `SqlPendingActionRepository`; en las pruebas unitarias, el doble en memoria de `tests/fakes/memory_uow.py` | | `persistence` |
| `QuoteRepository` (`uow.quotes`; `next_number(series, year)` da el `MAX + 1` del año con `pg_advisory_xact_lock`, y `save` usa el bloqueo optimista `lock_version`, ADR-034) | `SqlQuoteRepository`; en las pruebas unitarias, el doble en memoria de `tests/fakes/memory_uow.py` | | `persistence` |
| `AuditEventRepository` (`uow.audit_events`: `add` y `list_for_subject`; solo inserción, ADR-035) | `SqlAuditEventRepository`; en las pruebas unitarias, el doble en memoria | | `persistence` |
| `ConversationRetention` (tarea periódica del worker que borra los mensajes y las conversaciones del chat con más de 90 días) | `SqlConversationRetention`; en las pruebas unitarias, `ScriptedConversationRetention` | | `persistence` |
| `PseudonymizerPort` | `PresidioPseudonymizer`, `FakePseudonymizer` | | `privacy` |
| `EmbeddingPort` | `LocalEmbeddings` (fastembed, modelos fijados con su huella), `FakeEmbeddings` | | `embeddings` |
| `TranscriptionPort` | `FasterWhisper`, `FakeTranscription` | | `speech` |
| `PdfTextPort` | `PdfPlumberReader`, `FakePdfText` | | `pdf` |
| `OcrPort` | `TesseractOcr`, `FakeOcr` | Fotos de tiques | `pdf` |
| `PhotoConverterPort` (fotos a PDF, Bloque 9b; ADR-010) | `PillowPhotoConverter`, `FakePhotoConverter` | Corrección de perspectiva | `pdf` |
| `PdfRenderPort` (`render(CommercialDocument) -> bytes`; presupuesto, factura y rectificativa) | `ReportLabRenderer`, `FakePdfRender` | | `pdf` |
| `InvoiceBookReader` (`uow.invoice_book`: las emitidas de un periodo, para exportarlas; RF-FA-09) | `SqlInvoiceBook`; en las pruebas unitarias, el doble en memoria | | `persistence` |
| `InvoiceBookWriter` (`write(InvoiceBook, formato) -> bytes`) | `InvoiceBookFiles` (Excel y CSV) | | `export` |
| `SearchPort` | `HybridPostgresSearch` (texto, pgvector y RRF); en las pruebas, el mismo adaptador sobre PostgreSQL con `FakeEmbeddings` | | `search` |
| `BillingRecordSubmissionPort` | `NullBillingRecordSubmission` hasta el Bloque 12; después `VerifactuProviderSubmission` | `VerifactuAeatSubmission` (envío directo como colaborador social) | `fiscal` |
| `SubscriptionPort` | `StripeSubscriptions`, `FakeSubscriptions` | Otra pasarela | `payments` |
| `FileStoragePort` | `LocalFileStorage` | Almacenamiento S3 compatible en la UE | `storage` |
| `FileSweepPort` (barrido por antigüedad de un espacio de ficheros, de todas las cuentas) | `LocalFileStorage` | Regla de caducidad del almacenamiento S3 | `storage` |
| `EmailPort`, que solo usa el worker | `SmtpEmail`, `FakeEmail` | | `email` |
| `AccountEmailQueue`, los emails de la cuenta | `SqlAccountEmailQueue` | | `queue` |
| `AuthThrottleRepository` y `ThrottleKeys`, el límite de intentos | `SqlAuthThrottleRepository`, `HmacThrottleKeys` | | `persistence`, `security` |
| `Clock` | `SystemClock`, `FrozenClock` | | — |

Además de los puertos, `infrastructure/` tiene `persistence` (repositorios SQLAlchemy y unidad de trabajo), `queue` (cola de procrastinate y worker) y `logging` (structlog JSON, ADR-015).

Puntos de diseño:

- `LlmPort` solo acepta `SanitizedPrompt`. Un texto sin seudonimizar no compila contra el puerto, y si la seudonimización falla no se envía nada (ADR-030).
- `BillingRecordSubmissionPort` existe desde el Bloque 2. La emisión ya lo llama; el adaptador nulo no hace nada hasta el Bloque 12 (ADR-012).
- Cambiar de proveedor de IA, de pasarela o de envío a la AEAT es cambiar un adaptador, no el dominio.
- `PdfRenderPort` (`application/ports/pdf_render.py`, Bloque 7) recibe un `CommercialDocument` ya calculado: partes (`DocumentParty`, sin datos personales en el `repr`), líneas, base, filas de IVA (`DocumentTaxRow`, con el tipo pendiente como `None`), total, y lo propio de cada clase (validez y versión del presupuesto; vencimiento, fase, fecha de operación, retención, garantía, importe a pagar, IBAN y lo que rectifica, en la factura; el número falta en su borrador). Lleva `is_draft` (marca «BORRADOR», P4) e `is_demo` (marca de demostración, P9). El adaptador no calcula ningún importe (RN-02): los trae el caso de uso desde `quote_totals` o la factura. `issuer` puede faltar (datos del profesional sin rellenar) y las líneas de un borrador pueden ir sin precio; `totals_notes` lleva las notas que van bajo los totales.
  - Lo usan `RenderQuotePdf` (`GET /api/quotes/{id}/pdf?version=n`, una lectura: no cambia el estado) y, para la hoja previa al envío, `GetQuoteSendSummary` (`GET /api/quotes/{id}/send-summary`). Enviar es aparte: `POST /api/quotes/{id}/send`.
  - Y `RenderInvoicePdf` (`GET /api/invoices/{id}/pdf`). Las partes de una factura emitida y de un presupuesto enviado salen siempre de su copia (`Invoice.issuer` y `recipient`, `QuoteVersion.parties`), no de los datos de hoy (ADR-010).
- El libro de facturas (`GET /api/invoices/export` y `/export/summary`) lo arma `GetInvoiceBook` con los importes guardados; los totales usan la regla de lo facturado del dominio (`net_invoiced`, ADR-017), la misma que el chat. `InvoiceBookFiles` solo escribe, y guarda los textos como texto para que no se ejecuten como fórmulas.
- `SearchPort` y `EmbeddingPort` (ADR-007, Bloque 5) se describen a continuación.

#### `SearchPort` y `EmbeddingPort` (Bloque 5)

Firmas (`application/ports/search.py` y `application/ports/embeddings.py`):

```python
class SearchPort(Protocol):
    async def search(self, tenant_id: TenantId, query: SearchQuery) -> SearchResult: ...

class EmbeddingPort(Protocol):
    @property
    def model(self) -> EmbeddingModel: ...  # id «<nombre>@<revisión>» y dimensión; no carga el modelo
    async def embed_documents(self, texts: Sequence[str]) -> tuple[Vector, ...]: ...
    async def embed_query(self, text: str) -> Vector: ...
```

- **La cuenta es explícita.** `search` recibe la cuenta como argumento, y es siempre la del usuario autenticado o la de la tarea: nunca sale de la consulta, del modelo ni del cliente (RN-10). Es un puerto de lectura sin unidad de trabajo: el adaptador abre su propia transacción.
- **`SearchQuery`:** texto de 1 a 500 caracteres, filtros opcionales (`SearchFilters`: cliente, factura o presupuesto, y fechas de emisión con los dos extremos incluidos) y `limit`, 5 por defecto y como mucho 20. El texto no sale en el `repr`, para que no llegue a un log.
- **`SearchResult`:** los documentos del histórico (`SearchHit`), del más relevante al menos, con su puntuación RRF, su posición en cada lista y los fragmentos que los han traído (`MatchedChunk`, con el importe aprobado en `Money`, nunca calculado por el modelo, RN-02). `mode` dice cómo se ha buscado: `HYBRID` o `TEXT_ONLY`.
- **No lanza porque falle el modelo.** Si el embedding de la consulta falla, o no hay modelo configurado, busca solo por texto y lo dice en `mode` (ADR-007, ajuste 1).
- **`EmbeddingPort` trata aparte documentos y consultas**, porque algunos modelos usan prefijos distintos; lo decide el adaptador. `embed_documents` devuelve un vector por texto, en orden, o lanza `EmbeddingError`: nunca una lista parcial. Ningún error lleva el texto de entrada. `EmbeddingModelUnavailableError` es el modelo que falta o cuya huella no coincide (LLM03).
- **El indexado** usa dos puertos más dentro de la unidad de trabajo: `SearchIndexRepository` (`uow.search_index`: bloquear el histórico o el presupuesto, listar lo indexable y sustituir los fragmentos de uno) e `IndexingQueue` (`uow.indexing_queue`: encolar el indexado en la transacción en curso).
- **Funciones puras** en `application/search`: `chunk_historical` (troceado del histórico, sin NIF ni importes en el texto; cada línea, con el asunto del trabajo delante, ADR-007, «Cierre en el Bloque 5»), `chunk_quote` (lo mismo con la última versión enviada de un presupuesto de la app, ADR-007, «Bloque 7») y `fuse` (RRF con k = 60, agrupado por documento, con `Fraction` para que los empates sean exactos y el orden, total).
- **`LocalEmbeddings`** carga el modelo fijado en `pinned_models.toml` desde `EMBEDDINGS_MODEL_DIR`, después de comprobar el tamaño y el SHA-256 de cada fichero, sin red, con 1 hilo de ONNX y un cálculo a la vez, fuera del bucle de eventos. Carga perezosa: en el primer cálculo. Si no carga, recuerda el fallo hasta reiniciar el proceso, en vez de volver a comprobar cientos de MB en cada búsqueda. Detalle de la imagen y del modo sin red en `docs/operacion/despliegue.md` §12.
- **`bootstrap.py`** (`build_embeddings`) construye un `LocalEmbeddings` con el modelo de `EMBEDDINGS_MODEL`, o ninguno si está vacío, en cada proceso que lo usa: `HybridPostgresSearch` en la api, `IndexHistoricalDocument` en el worker y `ReindexAccount` en `kapataz-admin`. Con el mismo valor, los tres usan el mismo modelo, que es lo que permite comparar los vectores. La api tiene `SearchPort` conectado en el contenedor desde el Bloque 5; lo usará la herramienta `buscar_trabajos_similares` en el Bloque 6.

---

## 5. Modelo de datos

El modelo completo está en §4.5 del plan maestro. Aquí van las tablas, sus relaciones principales, las claves, `tenant_id` y las columnas que usan las reglas. Los tipos del diagrama son descriptivos (`id`, `fk`, `enum`, `cents`…); los tipos físicos los fijan las migraciones del Bloque 2.

### 5.1 Cuentas y plataforma

```mermaid
erDiagram
    tenants ||--o{ users : "tiene"
    users ||--o{ sessions : "abre"
    tenants ||--o{ subscriptions : "paga"
    tenants ||--o{ payment_events : "recibe"
    tenants ||--|| professional : "datos fiscales"
    tenants ||--o{ ai_usage : "consume"
    tenants ||--o{ audit_events : "registra"
    tenants ||--o{ catalog_suggestion_dismissals : "descarta"
    tenants |o--o{ tenants : "espacio de demostración"
    platform_admins ||--o{ platform_audit_events : "registra"

    tenants {
        id id PK
        enum kind "standard, courtesy, demo"
        fk parent_tenant_id FK "solo en demo"
    }
    users {
        id id PK
        fk tenant_id FK
    }
    sessions {
        id id PK
        fk user_id FK
    }
    subscriptions {
        id id PK
        fk tenant_id FK
    }
    payment_events {
        id id PK
        fk tenant_id FK
    }
    platform_settings {
        bool registration_open "RN-13"
    }
    platform_admins {
        id id PK
    }
    platform_audit_events {
        id id PK
    }
    professional {
        fk tenant_id PK "una fila por cuenta"
    }
    ai_usage {
        id id PK
        fk tenant_id FK
    }
    audit_events {
        id id PK
        fk tenant_id FK
    }
```

- `tenants.kind` distingue la cuenta normal (`standard`), la de cortesía (`courtesy`, RF-SA-04) y el espacio de demostración (`demo`), que guarda en `parent_tenant_id` la cuenta a la que pertenece (RF-CF-04, RN-13). Las facturas de un espacio `demo` llevan la marca de RN-F-09. Cada cuenta tiene como mucho un espacio (índice único `uq_tenants_parent_tenant_id`), y su id se deriva del de la cuenta con `uuid5` (`demo_tenant_id`), porque RLS no deja a la cuenta padre ver la fila del espacio (ADR-024, «Espacio de demostración bajo RLS»).
- `platform_settings` guarda el modelo y el `effort` por ruta, los límites, el tope global, los plazos de gracia y de solo lectura, `registration_open` y la dirección de soporte. Solo escribe el superadministrador (§5.3, «Superadministración»).
- `platform_admins` guarda los superadministradores: se crean fuera del registro, con TOTP obligatorio (RF-SA-01, ADR-031).
- `platform_audit_events` guarda cada cambio hecho en la zona de superadministración, con fecha, autor y valores anterior y nuevo (RF-SA-06).
- `payment_events` no repite ningún evento de la pasarela.
- `ai_usage` guarda tokens y coste por petición y por cuenta (ADR-028).
- `audit_events` guarda emisión, rectificación, cobro y confirmaciones del agente (RF-FA-08).

### 5.2 Facturación

```mermaid
erDiagram
    customers ||--o{ quotes : "recibe"
    quotes ||--|{ quote_versions : "versiona"
    quote_versions ||--|{ quote_lines : "contiene"
    customers ||--o{ invoices : "recibe"
    quote_versions |o--o{ invoices : "se factura en"
    invoices ||--|{ invoice_lines : "contiene"
    invoices ||--o{ invoice_corrections : "rectifica"
    invoices ||--o{ invoice_corrections : "es rectificada"
    invoices ||--o{ billing_records : "genera"
    billing_records |o--o| billing_records : "encadena con el anterior"
    billing_chain_heads |o--o| billing_records : "apunta al último"
    invoices ||--o{ payments : "se cobra con"
    payments ||--o| payment_voids : "se anula con"

    professional {
        fk tenant_id PK "una fila por cuenta"
        text iban
        int payment_days "30 por defecto"
        text invoice_series "F por defecto"
        int lock_version
    }
    customers {
        id id PK
        fk tenant_id FK
        text tax_id "único por cuenta cuando existe"
        enum tax_id_type
        text tax_id_country
        int lock_version "bloqueo optimista"
    }
    catalog_items {
        id id PK
        fk tenant_id FK
        timestamptz archived_at "nulo si está activo"
    }
    quotes {
        id id PK
        fk tenant_id FK
        fk customer_id FK "fijo, KZQ01"
        text series
        int year
        int number "al crear el borrador"
        enum status
        int lock_version "bloqueo optimista"
    }
    quote_versions {
        id id PK
        fk tenant_id FK
        fk quote_id FK
        enum recipient_type "nulo en borrador"
        bool dwelling_over_two_years "RN-F-13"
        text subject
        text conditions
        int validity_days "30 por defecto"
        date valid_until "solo enviada"
        timestamptz sent_at "inmutable, KZQ02"
        text issuer_y_recipient "copia al enviar"
    }
    quote_lines {
        id id PK
        fk tenant_id FK
        fk quote_version_id FK
        text unit
        enum price_source "RN-06"
        bool is_material "límite del 40 por ciento"
        bool outside_works "segunda factura al 21"
    }
    audit_events {
        id id PK
        fk tenant_id FK
        enum actor "user, agent_confirmed, system"
        enum event_type
        enum subject_kind "quote, invoice"
        id subject_id "sin FK"
        fk user_id FK "de la cuenta o de su padre, KZA02"
        jsonb details "sin texto libre"
    }
    invoices {
        id id PK
        fk tenant_id FK
        fk customer_id FK
        fk quote_version_id FK "opcional"
        text issuer_name "copia al emitir"
        text issuer_tax_id
        text issuer_address
        text recipient_name "copia al emitir"
        text recipient_tax_id
        text recipient_address
        enum status "draft, issued"
        text series
        int number "se asigna al emitir"
        timestamptz issued_at
        enum phase_type "full, advance, progress, final"
        enum invoice_type "F1, R1 a R4"
        enum correction_type "substitution, difference"
        text correction_reason "RN-F-03"
        int issue_year "clave de la numeración"
        enum recipient_type "borrador sin presupuesto; emitida siempre"
        bool dwelling_over_two_years
        cents base_total
        cents tax_total
        cents withholding_amount "retención de IRPF"
        cents gross_amount "anticipo con IVA incluido"
        cents total_amount "base más cuota"
        cents amount_due "importe a cobrar"
        date due_date
        text issuer_contact "copia al emitir"
        int lock_version "solo el borrador"
    }
    invoice_lines {
        id id PK
        fk tenant_id FK
        fk invoice_id FK
        enum origin "quote, additional, prior_invoice"
        text unit
        bool is_material
        bool outside_works
        fk rectified_invoice_id FK "por diferencias: la línea que corrige"
        int rectified_position
    }
    invoice_corrections {
        fk tenant_id FK
        fk corrective_invoice_id FK
        fk rectified_invoice_id FK
        cents rectified_base "solo por sustitución"
        cents rectified_tax "solo por sustitución"
    }
    series_counters {
        fk tenant_id PK
        text series PK
        int year PK
    }
    billing_chain_heads {
        fk tenant_id PK "una fila por cuenta"
        fk last_record_id FK "nulo con la cadena vacía"
    }
    billing_records {
        id id PK
        fk tenant_id FK
        fk invoice_id FK
        enum record_type "registration, cancellation"
        bool is_correction "subsanación"
        bool is_first
        fk previous_record_id FK "única por cuenta"
        text prev_hash
        text hash "SHA-256"
        timestamptz generated_at
        enum submission_status "pending, accepted, accepted_with_errors, rejected"
        text external_ref
    }
    payments {
        id id PK
        fk tenant_id FK
        fk invoice_id FK
        enum kind "payment, refund"
        date paid_at
        enum method "cash, card, transfer, bizum, cheque, deposit"
    }
    payment_voids {
        fk payment_id PK "una por movimiento"
        fk tenant_id FK
        fk user_id FK
        timestamptz voided_at
    }
    submission_authorizations {
        id id PK
        fk tenant_id FK "Bloque 12"
    }
```

- `invoices` tiene un trigger que impide `UPDATE` y `DELETE` de los campos fiscales con `status='issued'` (RN-F-02).
- `series_counters` es un contador por cuenta, serie y año. Se bloquea con `SELECT … FOR UPDATE` en la misma transacción que la emisión (RN-F-01).
- `billing_chain_heads` tiene una fila por cuenta con el último registro de la cadena. Guarda solo el enlace (`last_record_id`, nulo mientras la cadena está vacía), sin copiar datos del registro: el encadenamiento se lee de `billing_records`, que no cambia, y así la cabeza no puede desfasarse. La clave foránea compuesta `(tenant_id, last_record_id)` impide apuntar a un registro de otra cuenta. Toda operación que añade un registro la bloquea con `SELECT … FOR UPDATE` antes que el contador de la serie, siempre en ese orden y en la misma transacción (RN-F-07). Así, dos emisiones simultáneas no enlazan con el mismo registro anterior aunque sean de series distintas (F y R).
- `billing_records` forma una sola cadena por cuenta con altas, subsanaciones y anulaciones. Una factura puede tener varios registros. La anulación se deduce de la cadena, sin tocar la factura (RN-F-07). El contenido canónico JSON usa los campos de `RegistroAlta` y `RegistroAnulacion` desde el Bloque 2. El encadenamiento guarda también `prev_issuer_tax_id`, `prev_series_number` y `prev_issue_date`, y el sistema que lo generó (`system_name`, `system_id`, `system_version`, `installation_number`).
- `invoices` guarda además la garantía (`guarantee_pct`, `guarantee_amount`, `guarantee_due_date`), separada de la retención de IRPF, y los datos del registro de la AEAT: `operation_date`, `description`, `regime_key`, `operation_class` y `exemption_cause`.
- `invoices` guarda una copia del nombre, el NIF y el domicilio del emisor y del destinatario tal como figuran en la factura (RN-F-02, RN-F-06). Si después cambian los datos del cliente o del profesional, la factura emitida no cambia.
- Una factura emitida se lee con sus importes guardados: el dominio comprueba su estructura y que cuadran al céntimo con las líneas, pero no le vuelve a aplicar las reglas de emisión vigentes (RN-F-02). Endurecer un objeto de valor que forma parte de una emitida (`TaxRate`, límites de `aeat_limits`) exige antes un camino de lectura que no lo aplique.
- `invoices.status` es el estado fiscal. El estado de cobro sale de `payments` (RF-FA-06, RN-F-10).

**Presupuestos y registro de eventos (migración 0019, Bloque 7; ADR-034 y ADR-035).** El dominio ya tiene estas reglas; la migración las repite donde la base de datos puede:

- `quotes`: el número sale de `QuoteRepository.next_number(series, year)`, `MAX(number) + 1` de la cuenta, la serie y el año bajo `pg_advisory_xact_lock`, sin contador (`series_counters` es solo de facturas). `lock_version integer NOT NULL DEFAULT 0 CHECK (lock_version >= 0)`: `save` actualiza con `WHERE lock_version = :leído` y lo incrementa; sin fila actualizada, `QuoteModifiedError` (409, `presupuesto-modificado`). El trigger `quotes_check_update` (`KZQ01`) impide cambiar `series`, `year`, `number` y `customer_id`. Sin `DELETE` para `kapataz_app` (P3).
- `quote_versions`:
  - `recipient_type` pasa a admitir nulo: en borrador pueden faltar el destinatario y la vivienda (D2 de la fase 1). Se exigen en la versión enviada (más abajo).
  - Columnas nuevas: `subject varchar(200)` y `conditions varchar(2000)`, nulas; `validity_days integer NOT NULL DEFAULT 30 CHECK (validity_days BETWEEN 1 AND 365)`; `sent_at timestamptz`.
  - `CHECK ((sent_at IS NULL) = (valid_until IS NULL))`, `CHECK (sent_at IS NULL OR sent_at >= created_at)` y, con la versión enviada, `recipient_type IS NOT NULL` y la vivienda si el destinatario es `private` o `community`. `CHECK (valid_until = (sent_at AT TIME ZONE 'Europe/Madrid')::date + validity_days)` cuando hay envío (la función `timezone` es inmutable).
  - El trigger `quote_versions_check_change` (`KZQ02`) rechaza `UPDATE` y `DELETE` de una versión con `sent_at`, salvo el paso de `sent_at` de nulo a un valor junto con `valid_until`. Borrar una versión sin enviar vale: es `discard_new_version`.
- `quote_lines`:
  - Columnas nuevas: `unit varchar(20)`; `price_source_min` y `price_source_max` (céntimos), `price_source_excluded integer`; `price_source_reference_kind` con `CHECK IN ('catalog_item', 'quote', 'historical_quote')`.
  - `CHECK`: las cuatro de la mediana (`price_source_samples`, `_min`, `_max`, `_excluded`) con valor si y solo si `price_source = 'history_median'`, con `samples >= 3`, `0 < min <= max`, `excluded >= 0` y `unit_price BETWEEN min AND max`; `price_source_reference_id` y `price_source_reference_kind` con valor si y solo si `price_source IN ('catalog', 'similar_quote')`, `catalog_item` con `catalog` y `quote` o `historical_quote` con `similar_quote`. Se mantiene `(unit_price IS NULL) = (price_source = 'none')`.
  - `KZQ02` rechaza también `INSERT`, `UPDATE` y `DELETE` de una línea cuya versión tenga `sent_at`.
- `catalog_items.archived_at timestamptz`: un concepto archivado no se propone (ADR-023), pero sigue citado desde los presupuestos.
- `catalog_suggestion_dismissals`: las sugerencias del histórico que el usuario descartó (`docs/07` §9.4), con clave primaria `(tenant_id, concept_key, unit_key)`. Guarda el concepto y la unidad en la forma en que se comparan (`domain/catalog/concepts.py`); `unit_key` vacía vale para cualquier unidad. RLS como el resto, y `kapataz_app` solo tiene `SELECT` e `INSERT`.
- `audit_events`: columnas, `CHECK`, RLS y el trigger de solo inserción `KZA01` en ADR-035. `kapataz_app` solo tiene `SELECT` e `INSERT`.
- `pending_actions`: `result_kind` (`CHECK IN ('quote', 'invoice', 'payment')`) y `result_id`, las dos nulas o las dos con valor, y solo con `status = 'executed'`; `KZR04` deja escribirlas solo en la transición de confirmada a ejecutada y `kapataz_app` gana `UPDATE (result_kind, result_id)`.
- **Relleno de lo que cargó `seed_demo`:** en las versiones no actuales y en la actual de un presupuesto que no está en borrador, `sent_at = created_at`; `validity_days = valid_until − created_at::date` si cabe en 1..365, y si no, 30; en los borradores, `valid_until = NULL`. `seed_demo` no carga medianas: si hubiera alguna línea con mediana, la migración falla en vez de inventar su rango, como hizo la 0004 con `KZF14`.

**Facturas, «Mis datos» y demostración (migración 0021, Bloque 8; ADR-024, ADR-033, ADR-035 y ADR-037).** Ninguna factura emitida ni versión enviada cambia: sus columnas nuevas quedan vacías.

- `professional`: `payment_days` (de 0 a 365), `invoice_series` (nunca `P` ni `R`) y `lock_version`. En las demostraciones ya cargadas, la serie pasa a `FK`. `customers` e `invoices` ganan también `lock_version`. Guardar con uno antiguo da `DataModifiedError` (409, `datos-modificados`).
- `sessions.in_demo`: en qué espacio trabaja la sesión (ADR-024, «Entrar en la demostración»).
- `recipient_type` admite `rented_dwelling`, en presupuestos y facturas (ADR-033).
- `invoices` guarda una copia del nombre comercial, el teléfono, el email y el IBAN del emisor, y `quote_versions`, de las dos partes enteras. Un `CHECK` impide rellenarlas en un borrador o en una versión sin enviar. Las rellenan las fases 2.2 y 2.5.
- `invoice_lines.unit`, con las mismas reglas que la del presupuesto.
- `payments.kind` y `payment_voids` (ADR-037): solo `SELECT` e `INSERT` para `kapataz_app`. `KZF10` rechaza un movimiento sobre una factura sin emitir.
- `audit_events`: los eventos de la facturación y `subject_kind = 'invoice'`.
- `KZA02` (`check_user_of_account`): el usuario de `conversations`, `agent_runs`, `audit_events` y `payment_voids` es de la cuenta de la fila o de su cuenta padre. Es `AFTER`, para que RLS rechace antes.
- **Vuelta atrás:** se niega con `KZF00` si hay datos que el esquema anterior no sabe guardar.

**Rectificativas (migración 0023, Bloque 8; ADR-037).** No toca ninguna fila.

- `invoice_lines.rectified_invoice_id` y `rectified_position`: la línea que corrige cada una de una rectificativa por diferencias, con clave foránea dentro de la cuenta. Sin ellas, una segunda corrección restaría otra vez lo ya corregido.
- `ck_invoices_works_recipient` deja que el borrador de una rectificativa guarde el destinatario y la vivienda de la factura que corrige, aunque cite un presupuesto.
- La vuelta atrás se niega con `KZF00` si hay alguna rectificativa que use lo anterior.

- `submission_authorizations` guarda la autorización de cada cuenta para enviar sus registros (RF-VF-07): a favor de quién, tipo de firma, documento firmado guardado con `FileStoragePort`, fecha de firma, revocación y fecha hasta la que se conserva bloqueada (RN-12). Se crea en el Bloque 12.

### 5.3 Documentos, búsqueda y agente

```mermaid
erDiagram
    source_documents ||--o{ extractions : "se extrae en"
    extractions ||--|{ extraction_fields : "contiene"
    source_documents ||--o| historical_invoices : "aprobado como"
    historical_invoices ||--|{ historical_lines : "contiene"
    historical_invoices ||--|{ historical_vat_rows : "desglosa"
    source_documents ||--o| historical_quotes : "aprobado como"
    historical_invoices ||--o{ chunks : "se trocea en"
    historical_quotes ||--o{ chunks : "se trocea en"
    quote_versions ||--o{ chunks : "se trocea en"
    chunks ||--o{ chunk_embeddings : "se vectoriza en"
    users ||--o{ conversations : "tiene"
    conversations ||--o{ conversation_messages : "contiene"
    conversations ||--o{ agent_runs : "se responde en"
    agent_runs ||--o{ agent_steps : "contiene"
    agent_runs ||--o{ conversation_messages : "produce"
    conversations ||--o{ pending_actions : "propone"
    agent_runs ||--o{ pending_actions : "propone"
    users ||--o{ transcriptions : "dicta"

    source_documents {
        id id PK
        fk tenant_id FK
    }
    extractions {
        id id PK
        fk tenant_id FK
        fk source_document_id FK
    }
    extraction_fields {
        id id PK
        fk tenant_id FK
        fk extraction_id FK
    }
    historical_invoices {
        id id PK
        fk tenant_id FK
        fk source_document_id FK
    }
    historical_lines {
        id id PK
        fk tenant_id FK
        fk historical_invoice_id FK
    }
    historical_vat_rows {
        id id PK
        fk tenant_id FK
        fk historical_invoice_id FK
    }
    historical_quotes {
        id id PK
        fk tenant_id FK
        fk source_document_id FK
    }
    chunks {
        id id PK
        fk tenant_id FK
        fk historical_invoice_id FK
        fk historical_quote_id FK
        fk quote_version_id FK
        tsvector search_vector
    }
    chunk_embeddings {
        fk chunk_id PK, FK
        text model PK
        fk tenant_id FK
        vector embedding
    }
    conversations {
        id id PK
        fk tenant_id FK
        fk user_id FK
        timestamptz last_message_at
    }
    conversation_messages {
        id id PK
        fk tenant_id FK
        fk conversation_id FK
        fk agent_run_id FK
        enum role
        text content
        timestamptz created_at
    }
    agent_runs {
        id id PK
        fk tenant_id FK
        fk user_id FK
        fk conversation_id FK
        text prompt_version
        enum outcome
    }
    agent_steps {
        id id PK
        fk tenant_id FK
        fk agent_run_id FK
        enum tool
        bool allowed
        jsonb parameters
    }
    pending_actions {
        id id PK
        fk tenant_id FK
        fk user_id FK
        fk conversation_id FK
        fk agent_run_id FK
        enum status
        text payload
        hex content_hash
        hex signature
        timestamptz expires_at
    }
    transcriptions {
        id id PK
        fk tenant_id FK
        fk user_id FK
        enum status
        int duration_ms
        text text
    }
```

- `source_documents` guarda el hash del fichero, único por cuenta (RF-IN-07), la clase del documento y su estado. `extractions` solo se insertan: la del modelo y cada corrección de la revisión son filas nuevas (RF-IN-06). `extraction_fields` guarda cada campo con su ruta, su valor, su confianza (`high`, `medium`, `low`, RF-IN-04) y su posición opcional en el PDF.
- `historical_invoices`, `historical_lines` y `historical_vat_rows` son el histórico importado y aprobado, con lo impreso: el desglose por tipos, las retenciones, el total impreso y el asunto del trabajo (`subject`, migración 0014; ADR-017, «Ajuste del Bloque 5»). Están separados de `invoices` y no se mezclan con la serie emitida (RN-F-08, ADR-017). Un trigger impide modificarlos; solo cambia `customer_id` al fusionar clientes (RF-IN-08), y excluir el documento los borra (RN-08). Columnas, restricciones y triggers, en «Cierre de diseño en el Bloque 4» de ADR-017.
- Los presupuestos importados van en `historical_quotes`, con las mismas reglas (ADR-017, propuesta A aprobada por Borja el 23/11/2026).

Estados de un documento importado (`SourceDocument`, `domain/documents`):

```mermaid
stateDiagram-v2
    [*] --> uploaded: subir (RF-IN-01)
    uploaded --> read: texto leído (pdfplumber u OCR)
    uploaded --> failed: fallo técnico
    read --> failed: fallo técnico
    failed --> uploaded: reintentar (solo si es reintentable)
    read --> discarded: clasificado como «otro» (RF-IN-02)
    discarded --> read: el usuario lo rescata con su clase
    read --> needs_review: extracción con motivos (RF-IN-04, RF-IN-05)
    read --> ready: extracción sin motivos
    needs_review --> needs_review: corregir (RF-IN-06)
    needs_review --> ready: corregir
    ready --> needs_review: corregir
    needs_review --> approved: aprobar, con los motivos corregidos o aceptados
    ready --> approved: aprobar
    needs_review --> excluded: excluir (RN-08)
    ready --> excluded: excluir
    approved --> excluded: excluir, y se borra su histórico
    excluded --> needs_review: reabrir
    excluded --> ready: reabrir
    failed --> excluded: excluir (fallo definitivo, por ejemplo)
    discarded --> excluded: excluir
    excluded --> failed: reabrir, con su motivo
    excluded --> discarded: reabrir, con su motivo
```

- Excluir un `failed` o un `discarded` lo aparta sin tocar el histórico, que no tiene (Borja, 25/11/2026; migración 0011). El excluido conserva lo que traía (su extracción, su fallo o su descarte, solo uno) y reabrirlo lo devuelve a ese estado; un aprobado vuelve a revisión, nunca a aprobado.

- Solo `approved` cuenta para consultas, precios y búsquedas (RN-08). Aprobar crea el histórico en la misma transacción.
- `needs_review` y `ready` esperan los dos al usuario: todo documento se revisa antes de contar, cuadre o no (RF-IN-06).
- Un motivo de revisión puede bloquear (falta un dato que el histórico necesita), pedir que se acepte expresamente si no se corrige (una cuenta que no cuadra, el NIF del cliente ausente o no válido, contenido sospechoso) o ser informativo (confianza baja). La validación aritmética es una función pura del dominio (RN-02).
- Búsqueda híbrida (ADR-007, «Ajustes aprobados el 01/12/2026»; migración 0015, fase 2.1 del Bloque 5):
  - `chunks`: cada fragmento de un documento aprobado del **histórico**, no de `source_documents`: es de una factura (`historical_invoice_id`) o de un presupuesto (`historical_quote_id`), nunca de los dos. Es el documento entero (`chunk_kind = 'document'`) o una de sus líneas (`'line'`, con `line_position`); `UNIQUE` con `NULLS NOT DISTINCT` deja un fragmento por documento y uno por línea. Lleva el texto (`content`, hasta 8.000 caracteres y no en blanco), los metadatos para filtrar en SQL (`customer_id`, `issue_date`, `document_kind` —`factura` o `presupuesto`, coherente con su histórico— y `amount`, la base imponible del documento o la de la línea, según el troceado, en céntimos `INTEGER` como todo importe, ADR-009) y `search_vector`, una columna `tsvector` generada con la configuración `kapataz_es`, con índice GIN. Ninguna columna guarda un NIF.
  - `kapataz_es` es `spanish` con el diccionario `unaccent` delante de `spanish_stem`: «baño» y «bano», o «tuberías» y «tuberia», dan el mismo lexema. Como `unaccent` entra como diccionario y no como función, `to_tsvector(regconfig, text)` sigue siendo `IMMUTABLE` y vale en la columna generada sin marcar nada a mano. Limitación conocida: Snowball reconoce algunos sufijos solo con tilde (`-ción`), así que «instalación» queda en `instalacion` y «instalaciones» en `instal`; lo compensa la parte vectorial. Medido en la fase 3: `docs/04-evaluacion-ia.md` §7.3 a §7.5.
  - Claves de `chunks` hacia el histórico: `(tenant_id, historical_*_id, customer_id)` contra un `UNIQUE (tenant_id, id, customer_id)` del histórico, con `ON DELETE CASCADE` y `ON UPDATE CASCADE`. Excluir el documento borra su histórico (RN-08) y, en la misma transacción, sus fragmentos y vectores; borrar el documento también. La fusión de clientes (RF-IN-08) reasigna el histórico y la cascada cambia el cliente de sus fragmentos. Fecha e importe no necesitan cascada: el histórico no cambia.
  - `chunk_embeddings`: el vector de un fragmento con un modelo, con `tenant_id` y RLS, y clave `(tenant_id, chunk_id)` hacia `chunks` con `ON DELETE CASCADE`. La columna es `vector` de pgvector **sin dimensión fija** y cada fila guarda el **modelo** que la calculó: cambiar de modelo es reindexar, no migrar, y la búsqueda filtra por el modelo en uso (LLM08). La clave primaria `(chunk_id, model)` deja un vector por modelo y fragmento; un `CHECK` rechaza el vector nulo, que daría `NaN` con la distancia coseno.
  - Las dos tablas llevan la política `tenant_isolation`, como todas las de negocio (sin `FORCE`). `kapataz_app` solo tiene `SELECT`, `INSERT` y `DELETE`: reindexar es borrar e insertar.
  - pgvector no es una extensión de confianza: la crea el superusuario (`deploy/postgres-init/10-roles.sh` y, en la base de pruebas local, `tests/integration/conftest.py`) y la migración solo comprueba que existe.
  - Búsqueda exacta, sin índice HNSW: se revisa si una cuenta pasa de 20.000 fragmentos o la búsqueda de 200 ms en p95.
  - **Cómo busca `HybridPostgresSearch`** (fase 2.2 del Bloque 5):
    1. Calcula el vector de la consulta **antes** de abrir la transacción, para no tener una conexión ocupada mientras trabaja la CPU. Si falla, o no hay modelo, sigue solo por texto (`TEXT_ONLY`) y lo registra con la cuenta, el modelo y el tipo de error, nunca con el texto.
    2. Abre una transacción `REPEATABLE READ, READ ONLY` (S5-03): las dos listas y el detalle de los fragmentos son tres consultas y tienen que ver una sola instantánea; en `READ COMMITTED`, un reindexado confirmado entre medias (borra e inserta los fragmentos con ids nuevos) dejaba en las listas ids que el detalle ya no encontraba. Al ser de solo lectura, no hay conflictos de serialización que reintentar. Fija la cuenta (`app.tenant_id`, como la unidad de trabajo) y, además de RLS, filtra cada consulta por `tenant_id` (defensa en profundidad, RN-10). Los filtros de `SearchFilters` van en SQL, como parámetros, antes de ordenar.
    3. **Texto:** `search_vector @@` la consulta en «O», que es la de `plainto_tsquery('public.kapataz_es', …)` con sus `&` cambiados por `|`, ordenada por `ts_rank`. Con «Y» (`plainto_tsquery` o `websearch_to_tsquery` tal cual), una consulta de cuatro palabras dejaría fuera casi todo. Una consulta hecha solo de palabras vacías no trae nada por texto.
    4. **Vectores:** distancia coseno exacta (`<=>`) contra los vectores de `chunk_embeddings` del **modelo en uso** y de su dimensión (`model = …` y `vector_dims(embedding) = …`, LLM08). Los de otro modelo no se comparan nunca.
    5. Cada lista trae como mucho 3 fragmentos por documento y 100 en total, para que un documento de muchas líneas parecidas no tape a los demás. A igual puntuación, va primero el trabajo más reciente (fecha y, el mismo día, número) y después la posición del fragmento: así la misma búsqueda da el mismo orden después de reindexar (fase 3 del Bloque 5).
    6. `fuse` agrupa cada lista por documento y aplica RRF con k = 60; el detalle de los fragmentos elegidos se lee en la misma transacción.
  - **Cómo se indexa** (`IndexHistoricalDocument`): dos transacciones con el cálculo de los vectores en medio, para no tener una transacción abierta mientras trabaja la CPU.
    1. Lee el histórico del documento; sin histórico (no aprobado o excluido), no hay nada que hacer.
    2. Lo trocea y calcula los vectores, fuera de toda transacción. Si el modelo no está o falla, indexa solo el texto y el resultado lo dice; la búsqueda de texto ya lo encuentra, y el reindexado le pone los vectores cuando el modelo vuelva.
    3. Bloquea el histórico con `FOR SHARE` y sustituye sus fragmentos (borra los anteriores, con sus vectores en cascada, e inserta los nuevos). Si el histórico ya no existe o es otro (se excluyó, o se excluyó y se volvió a aprobar, que encola su propio indexado), no escribe nada.
  - **Indexado frente a exclusión:** la exclusión borra el histórico con el documento bloqueado `FOR UPDATE`: su `DELETE` espera al `FOR SHARE` del paso 3 y se lleva los fragmentos en cascada, o llega antes y el paso 3 ya no encuentra el histórico. En ningún orden quedan fragmentos de un documento excluido (RN-08).
  - **Quién indexa:** `ApproveDocument` encola el indexado (cola «indexado», §8) en su misma transacción, igual que la carga del espacio de demostración por cada aprobado; si la aprobación no se confirma, no queda tarea. Entre la aprobación y el indexado el documento ya cuenta, pero la búsqueda aún no lo encuentra. `seed_demo` indexa además en el momento, con `ReindexAccount`, para dejar la demo lista; si el worker procesa después las tareas encoladas, escribe lo mismo.
  - **Reindexar** (`ReindexAccount`, `kapataz-admin reindex --account-id <uuid>`) indexa uno detrás de otro, con el modelo en uso, todos los documentos de la cuenta que tienen histórico, cada uno en sus transacciones: lo que se aprueba o se excluye mientras tanto queda bien. Sustituir los fragmentos borra en cascada los vectores **de cualquier modelo**, así que tras reindexar solo quedan los del modelo en uso: la tabla admite vectores de dos modelos, pero el reindexado no los deja convivir (ADR-007, «Implementación, fase 2»).
  - **Presupuestos de la app** (ADR-007, «Bloque 7»; migración 0020, fase 2.6 del Bloque 7):
    - `chunks.quote_version_id` es el tercer origen posible, y `ck_chunks_one_document` exige exactamente uno de los tres. La clave `(tenant_id, quote_version_id)` va a `quote_versions` con `ON DELETE CASCADE`.
    - `IndexQuote` sigue los pasos de `IndexHistoricalDocument` con la última versión enviada. Bloquea el presupuesto con `FOR SHARE` y lee la versión en otra sentencia, para ver la que acabe de confirmar un envío al que ha esperado. Si ya no es la que troceó, no escribe nada.
    - Encolan el indexado `SendQuote` y la carga del espacio de demostración, en su transacción. `ReindexAccount` los recorre después del histórico.
    - `SearchHit` lleva `origin` (`HISTORICAL` o `APP_QUOTE`) y, en los de la app, el número y el estado actual.
  - **El histórico se lee con SQL de texto** fuera de su repositorio, solo para leer: `SqlSearchIndexRepository` lo bloquea con `FOR SHARE` y lista los documentos indexables, y `HybridPostgresSearch` lo une con `chunks` para obtener el documento de origen. Nunca lo escriben (ADR-017; la guarda estructural rechaza escrituras de texto sobre `historical_*` fuera de su repositorio).
- Agente (migración 0017, Bloque 6; ADR-018, ADR-019, ADR-028 y ADR-030 con sus precisiones del 04/12/2026):
  - `conversations` y `conversation_messages`: el **texto real** de la conversación, con RLS, para enseñarla y para reconstruir en cada turno la tabla de equivalencias de la seudonimización, que nunca se guarda (ADR-030). Una conversación es de un usuario: clave `user_id` hacia `users`, con `ON DELETE CASCADE`. Desde la migración 0021 no lleva la cuenta, porque en la demostración actúa el usuario de la cuenta padre; el trigger `check_user_of_account` (`KZA02`) exige que el usuario sea de la cuenta de la fila o de su padre. No es la única clave de una tabla de negocio hacia `users`: también la tienen `transcriptions` (`ON DELETE CASCADE` y el mismo trigger), `agent_runs` (`ON DELETE SET NULL`), `audit_events` y `payment_voids` (sin `ON DELETE`). Cada mensaje tiene `position`, `role` (`user` o `assistant`), `content` (hasta 4.000 caracteres el del usuario, el tope de la API del chat, y 20.000 el del asistente) y `created_at`, con índice `(tenant_id, created_at)` para la **retención de 90 días**. La respuesta del asistente apunta a la traza de su turno (`agent_run_id`, para el panel «cómo lo he calculado», RF-CO-07).
  - `agent_runs`: un turno del agente. Cuenta, usuario, conversación, ruta, horas, versión y huella SHA-256 del prompt de sistema, modelo, `effort`, iteraciones (hasta 50 en la tabla; 6 por defecto en el bucle) y resultado (`AgentRunOutcome`; nulo mientras el turno sigue). **Ningún texto.** La traza sobrevive a la conversación y al usuario: si se borran, se sueltan (`SET NULL` solo de esa columna) y sigue sirviendo para medir coste y calidad.
  - `agent_steps`: cada llamada a una herramienta, con posición e iteración, la herramienta (una del catálogo o `desconocida`), si se permitió (lista blanca del turno), si los parámetros eran válidos, si el resultado fue sospechoso, los parámetros sin texto libre (`traced_arguments`), las filas y la duración. **Ningún texto, ningún resultado y ninguna tabla de equivalencias.** Tres `CHECK` lo vigilan en la base de datos: la herramienta es del catálogo, los parámetros son un objeto plano de escalares con claves en minúsculas, y sus cadenas solo pueden ser un UUID, una fecha, un número decimal o un valor de lista cerrada en minúsculas (el mismo patrón que `TRACEABLE_STRING` del dominio; una prueba de integración comprueba que coinciden). Una llamada no permitida o no válida no guarda parámetros.
  - `pending_actions`: la propuesta de una de las cuatro herramientas de escritura (ADR-018), ligada a la conversación y a su usuario con la clave `(tenant_id, conversation_id, user_id)`. El contenido es el JSON canónico que firma el dominio, en `text` y no en `jsonb` para que no cambie ni un byte; un `CHECK` exige que `content_hash` sea su SHA-256 y otro, que la caducidad no pase de 30 minutos. Estados y horas se atan con `CHECK` (pendiente sin resolución; caducada si y solo si se resolvió a partir de la caducidad; ejecutada con hora de ejecución), y el trigger `pending_actions_check_update` (`KZR04`, también para el propietario) deja el contenido inmutable y solo permite pendiente → confirmada → ejecutada y pendiente → descartada o caducada. El ejecutor pasa a ejecutada con `WHERE status = 'confirmed'`: dos ejecutores a la vez no ejecutan dos veces.
  - Permisos de `kapataz_app`: `conversations`, `SELECT`, `INSERT`, `DELETE` y `UPDATE (last_message_at)`; `conversation_messages`, `SELECT`, `INSERT` y `DELETE` (retención); `agent_runs`, `SELECT`, `INSERT` y `UPDATE` de las columnas que cierran el turno; `agent_steps`, `SELECT` e `INSERT`; `pending_actions`, `SELECT`, `INSERT` y `UPDATE (status, resolved_at, executed_at)`. Sin `DELETE` en trazas ni propuestas: se van en cascada con su conversación.
- Voz (migración 0026, fase 2.1 del Bloque 9; ADR-011 y `docs/09-diseno-voz.md`):
  - `transcriptions`: una fila por audio dictado. Cuenta, usuario (de la cuenta o de su padre, trigger `check_user_of_account`, `KZA02`; `ON DELETE CASCADE` hacia `users`), estado (`queued`, `running`, `done`, `failed` o `cancelled`), duración del audio en milisegundos (de 500 a 60.000), texto, motivo del fallo (`no-se-ha-entendido` o `fallo-de-transcripcion`) y horas de creación, de fin y de entrega. **El audio nunca entra en la base de datos**: espera en un tmpfs compartido por la API y `kapataz-voz`, y se borra al terminar el trabajo, pase lo que pase (D3).
  - Los `CHECK` atan estados, texto y horas: solo una `done` tiene texto, una `failed` y solo ella lleva motivo, y una terminada tiene hora de fin. El texto se entrega una sola vez: al leerlo se borra y queda `delivered_at` (RF-VO-03). A los 15 minutos de crearla, una transcripción deja de verse; la limpieza periódica (cola «mantenimiento», cada 5 minutos) da por fallida la que siga en curso, borra el texto que no se recogió y borra las filas creadas antes del día anterior (hora de Madrid), que ya no cuentan para el tope diario.
  - **Una en curso por usuario** (D7): índice único parcial `(tenant_id, user_id) WHERE status IN ('queued', 'running')`; la app lo comprueba antes, y el índice cierra la carrera de dos pestañas. El índice `(tenant_id, created_at)` sirve al tope diario de segundos de audio por cuenta y a la limpieza. El tope es de la cuenta que paga y suma su espacio de demostración, cada uno con el suyo fijado; antes de sumar, `pg_advisory_xact_lock` sobre la cuenta que paga, para que dos subidas a la vez no pasen las dos (S9-03).
  - Permisos de `kapataz_app`: `SELECT`, `INSERT`, `DELETE` (la limpieza) y `UPDATE (status, text, failure, finished_at, delivered_at)`. Política `tenant_isolation`, sin `FORCE`.
  - **`kapataz-voz` tiene su propio rol, `kapataz_voice`** (migración 0027, S9-01), sin `BYPASSRLS`: `SELECT` de todas las columnas de `transcriptions` menos `text`, y `UPDATE (status, text, failure, finished_at)`. Aunque un fallo nativo de Whisper lo comprometiera y fijara otra cuenta, no podría leer lo que otros han dictado ni ninguna otra tabla. En `procrastinate`, solo tomar y terminar tareas, registrarse y latir: no encola nada, porque su app de procrastinate (`build_voice_procrastinate_app`) no tiene periódicas y el barrido del audio lo encola el worker general.
  - **La tabla es `UNLOGGED`** (0027, S9-04): el texto dictado no pasa por el WAL, ni por su archivado ni por una réplica, y `deploy/backup-db.sh` copia sin los datos de las tablas `UNLOGGED`. Si PostgreSQL se cae, la tabla queda vacía: se pierden las transcripciones en curso y el recuento del tope diario de ese día.

#### Compras a proveedores (Bloque 9b)

Migración 0028 (fase 2 del bloque); el detalle, en ADR-036.

- `suppliers`: proveedores de la cuenta, aparte de `customers` (el mismo NIF puede estar en las dos). NIF opcional y que puede ser extranjero: `tax_id_type` es `nif` (de España, `tax_id_country = 'ES'`), `nif_iva` (otro país de la UE, con su código ISO; Grecia imprime «EL» y se guarda `GR`) u `otro` (sin país: un NIF mal impreso o de fuera de la UE). El NIF-IVA español se guarda sin su «ES» (`domestic_tax_id`). Único por cuenta cuando existe. Índice de trigramas sobre `customer_name_key(name)`, como el de clientes, para la fusión y la búsqueda. `lock_version`, bloqueo optimista al editarlo, fusionarlo o borrarlo (migración 0041).
- `purchase_documents`: una por documento fuente confirmado como compra (`source_document_id` único). Clase (`invoice`, `delivery_note`, `offer`), proveedor, número, fecha, retención y total impreso en céntimos, que pueden ser negativos en un abono. Una factura lleva número, total y al menos una fila de IVA (`CHECK`); un albarán o una oferta pueden no llevarlos. Base y cuota se derivan del desglose, como en el histórico. Índices `(tenant_id, supplier_id, issue_date, id)` y `(tenant_id, issue_date, id)` (migración 0031) para el listado por páginas, sus filtros y el total comprado.
- `purchase_lines` (concepto, referencia del artículo, cantidad, unidad, precio, descuento, importe y tipo; precio e importe opcionales) y `purchase_vat_rows` (base y cuota por tipo, sin repetir tipo). Índice GIN de texto en español sin acentos sobre el concepto y otro parcial `(tenant_id, item_reference)`, para el precio de coste (RF-CM-04).
- Las cuatro con `tenant_id`, política `tenant_isolation` sin `FORCE` y claves foráneas compuestas. Al excluir el documento fuente, el caso de uso borra su compra en la misma transacción, y sus líneas y su desglose caen en cascada (RN-08). Ninguna consulta de ventas las lee (RN-14), y no generan `chunks`.
- **Solo lectura**, con su propio código `KZC01` (también para el propietario): un `UPDATE` de la compra falla salvo que solo cambie `supplier_id` (fusión, RF-CM-02); sus líneas y su desglose no se modifican ni se borran sueltos, y al confirmar la transacción la compra tiene exactamente las filas de `line_count` y `vat_row_count`. `TRUNCATE`, con `KZF00`.
- Permisos de `kapataz_app`: `suppliers`, `SELECT`, `INSERT`, `DELETE` y `UPDATE` de la ficha (nombre, NIF, dirección y `lock_version`; migración 0041), y la clave foránea impide borrar uno con compras; `purchase_documents`, `SELECT`, `INSERT`, `DELETE` y `UPDATE (supplier_id)`; líneas y desglose, `SELECT` e `INSERT`.
- `former_party_data` (migraciones 0042 y 0043, S10-54): el nombre, el NIF y la dirección que un cliente o un proveedor tuvo antes de corregirlo o fusionarlo, y lo que el profesional tuvo antes en «Mis datos» (además, nombre comercial, teléfono, email e IBAN), una fila por dato (`kind`, `value`). Solo los lee el diccionario de seudónimos (ADR-030, «Precisiones de S10-54»). Cada fila es de un cliente, de un proveedor o del profesional (`CHECK`) y se borra con él en cascada; tres índices únicos parciales evitan repetirla. `professional_id` vale lo mismo que `tenant_id`, que es la clave de `professional`. `tenant_isolation`, y `kapataz_app` tiene `SELECT`, `INSERT` y `DELETE`, no `UPDATE`.
- **Migración 0030** (fase 4): `source_documents.kind` y `extractions.kind` admiten las tres clases de proveedor, que dejan de ser un descarte. `issuer_doubt` guarda por qué no está claro de quién es el documento, y `kind_chosen`, que el usuario ya ha elegido la clase en la revisión (rescatar un descartado no cuenta); un documento dudoso no puede estar listo ni aprobado (`CHECK`). El alta de una compra exige un documento aprobado de su clase, y RN-08 se comprueba al confirmar la transacción: aprobado si y solo si tiene su histórico o su compra (`KZF08`). `purchase_lines.unit_price` pasa a euros con cuatro decimales. En una factura, cada línea tiene importe, y una compra solo se confirma con su cuenta fijada (`KZC01`, S9b-07). No se deshace con documentos de proveedor (`KZF00`).
- **Migración 0031** (fase 4): posible duplicado (RF-IN-05). `source_documents.duplicate_key` es el sha256 de emisor, número y fecha (`domain/documents/duplicates.py`), con un índice parcial por cuenta, y `duplicate_of`, el otro documento, con clave foránea compuesta y su propio índice parcial (al borrar un documento, PostgreSQL busca los que apuntan a él). La migración calcula en SQL la clave de los documentos que ya había. La fila del documento se bloquea con `FOR NO KEY UPDATE`: con `FOR UPDATE`, dos aprobaciones a la vez del mismo papel se bloqueaban entre sí por esa clave foránea.
- **Migración 0032** (fase 6): el `CHECK` de `agent_steps.tool` admite `buscar_proveedores`, `total_comprado` y `precio_de_coste`. Al deshacerla se borran de la traza los pasos de esas tres, salvo los sospechosos: se quedan como `listar_facturas` sin parámetros, para que su conversación siga sin poder proponer (S6-06).
- **Índices de las consultas de compras** (fase 6, `EXPLAIN` con el rol de la app en `test_consultas_de_compras_sql.py`, 8.000 compras en 20 cuentas): el total por periodo o por proveedor y la referencia del artículo usan su índice por cuenta. El concepto y el nombre del proveedor leen las filas de la cuenta, y solo esas: con RLS, PostgreSQL no usa un índice GIN de texto o de trigramas, porque los operadores `@@`, `%` y `LIKE` no son *leakproof* y no los evalúa antes que la política. Con 25.000 líneas en una cuenta, la búsqueda por concepto tarda unos 30 ms, así que se queda así. Afecta igual a los demás índices de ese tipo (`docs/pendientes.md`).
- **Repositorios** en su propio puerto, `PurchaseUnitOfWork` (`application/ports/purchases.py`): `UnitOfWork` no tiene compras, así que un caso de uso de presupuestos, facturas o precios no puede leerlas (RN-15, contrato de import-linter).
- La foto no se guarda: se convierte en el PDF del documento fuente y se borra (RF-IN-10, ADR-010). `source_documents` guarda su origen (`pdf`, `scan` o `photo`, migración 0029): un PDF pasa a `scan` si su texto sale del OCR. Las fotos esperan juntas en un fichero de la cuenta (espacio `fotos` de `FileStoragePort`) hasta que el worker las convierte o da el documento por fallido; `SweepOrphanPhotos` borra cada hora las de más de 24 h.

#### Acceso (Bloque 10)

Migración 0034 (fase 3 del bloque); las reglas, en ADR-025. Las tres tablas son globales, sin RLS (ADR-024), y `kapataz_app` tiene `DELETE` sobre ellas para la limpieza.

- `email_verifications` pasa a ser la **petición de registro**: lleva `email` en vez de `user_id`, porque la cuenta nace al verificar. `email` es nulo si no hay nada que enviar (F-03), y `token_hash`, hasta que el worker envía el enlace. Al usarla o cerrarla se borra `password_hash`.
- `password_resets`: peticiones de recuperar la contraseña, con las mismas reglas. `user_id` es nulo si no hay cuenta.
- `auth_throttles`: contadores del límite de intentos. La clave es el email y la IP, resumidos con HMAC, y el ámbito (`scope`); `attempts` guarda las horas. No tiene ningún dato en claro.

Migración 0035 (fase 4), con las reglas también en ADR-025:

- `users` lleva el segundo factor: `second_factor_secret` (cifrado), `second_factor_activated_at`, `second_factor_last_step` y `recovery_code_hashes` (10 como mucho).
- `sessions` guarda `browser` y `system`, de una lista cerrada, para que el usuario reconozca cada una.
- `login_challenges`: la entrada a medias, con la contraseña buena y sin el código. Global y sin RLS. Dura 5 minutos y 5 fallos.
- `platform_audit_events`, mínima y solo de inserción. `kapataz_app` no la lee ni la escribe: lo hace `remove_second_factor(uuid)`, una función `SECURITY DEFINER` que quita el segundo factor y lo apunta a la vez. La 0036 la sustituye por `operator_remove_second_factor(text)`, que solo ejecuta `kapataz_operator`.

#### Superadministración (Bloque 10)

Migración 0036 (fase 5); las reglas, en ADR-031. Las tres tablas nuevas son globales, sin RLS (ADR-024).

- `platform_admins`: email, contraseña y segundo factor cifrado. No hay fila sin un código comprobado. `kapataz_app` la lee y solo puede escribir `second_factor_last_step`, para gastar el código con el que se entra.
- `platform_sessions`: resumen del token, inicio, último uso y caducidad (8 horas como mucho, por `CHECK`). El inicio y la caducidad los pone la base de datos: el rol de la app no puede escribirlos.
- `platform_allowed_emails`: los emails que pueden registrarse con el registro cerrado (RN-13).
- `platform_settings` gana los modelos permitidos con sus precios (`allowed_models`), el modelo anterior, el último Opus visto, los límites de uso de IA, los plazos, `registration_open` y `support_email`. Los pesos del consumo salen de los precios del modelo en uso (ADR-028).
- `tenants` gana el tipo `courtesy` y `ai_token_limit`, el límite propio de una cuenta. Una política restrictiva impide que `kapataz_app` inserte una cuenta de cortesía o con límite propio.
- `platform_audit_events` gana el autor (`admin` con su identificador, o `server`), el ajuste y los valores anterior y nuevo.

**Los cambios van por funciones `SECURITY DEFINER`**, de `kapataz_owner` y con `search_path` fijo. Cada una valida, cambia y escribe `platform_audit_events` en la misma transacción. `kapataz_app` no puede escribir esas tablas por su cuenta:

| Prefijo | Quién la ejecuta | Autor del cambio |
|---|---|---|
| `platform_…` | `kapataz_app` | El de la sesión: la función recibe el resumen del token y comprueba con la hora de la base de datos que sigue vigente |
| `operator_…` | `kapataz_operator` | «Servidor» |
| `platform_core_…` | Nadie: las llaman las dos anteriores | El que le pasen |

Las consultas de la zona (`platform_accounts`, `platform_account_counts`, `platform_month_usage` y `platform_changes`) también piden la sesión y solo devuelven metadatos y sumas (RF-SA-05). Desde la 0037, `platform_change_setting` y `platform_change_account_limit` reciben si el cambio va confirmado con el código: sin confirmar no suben un límite de IA (`KZP08`), y lo deciden con la fila bloqueada, para que un cambio simultáneo no lo cuele. Los errores propios van de `KZP01` a `KZP08`.

### 5.4 RLS, rol de aplicación e inmutabilidad

- Toda tabla de negocio lleva `tenant_id` y una política RLS (ADR-024).
- La aplicación se conecta con un rol **sin `BYPASSRLS`**. Sin cuenta fijada, una consulta no devuelve filas. El worker de la voz, `kapataz-voz`, usa otro rol igual de restringido y con menos permisos, `kapataz_voice` (§5.3, «Voz»). `kapataz-operator` usa `kapataz_operator`, que no tiene permiso sobre ninguna tabla: solo ejecuta las funciones `operator_…` (§5.3, «Superadministración»).
- La cuenta se fija en cada transacción (§8).
- Algunas tablas se leen antes de saber de qué cuenta se trata: al iniciar sesión, al validar la cookie o al recibir un webhook de Stripe. Esas tablas globales no llevan RLS y forman una lista cerrada: `users`, `sessions`, `email_verifications`, `subscriptions`, `payment_events` y las de plataforma (`platform_settings`, `platform_admins`, `platform_audit_events`). Desde el Bloque 10, también `auth_throttles`, `password_resets`, `login_challenges`, `account_deletions`, `account_file_purges`, `platform_sessions` y `platform_allowed_emails`. Solo las consulta un repositorio de cuentas acotado.
- Una prueba comprueba que toda tabla de negocio tiene política RLS, y falla si aparece una tabla sin RLS que no esté en esa lista.
- Los agregados que ve el superadministrador, como el coste por cuenta, salen de funciones `SECURITY DEFINER` que solo devuelven metadatos y agregados (RF-SA-05). Así el rol de la aplicación no necesita `BYPASSRLS`.
- **Tope global de uso de IA** (migración 0017, ADR-028): `global_ai_usage(period_start, pending_since)` es la primera función `SECURITY DEFINER`. Suma el uso de todas las cuentas desde el inicio del mes, que RLS impide sumar al rol de la aplicación, con las mismas cinco sumas que el límite por cuenta (entrada, salida, las dos partidas del caché y lo reservado por peticiones en curso desde `pending_since`). Es de `kapataz_owner`, fija `search_path = pg_catalog, pg_temp`, nombra `public.ai_usage` con su esquema, tiene `EXECUTE` retirado a `PUBLIC` y dado solo a `kapataz_app`, y devuelve una fila de sumas: ni cuentas, ni filas, ni un parámetro con el que elegir una cuenta. `period_start` tiene que ser el inicio de un mes natural en la hora de España o falla con `KZU28`, así que no sirve para mirar ventanas cortas. Las horas las pasa la aplicación desde su `Clock`, como en el límite por cuenta. Lo que queda es inherente a cualquier total global: pidiéndolo muchas veces se ve cuánto gasta la plataforma, nunca quién.
- El trigger de inmutabilidad actúa en la BD: un `UPDATE` por SQL directo sobre una factura emitida falla, aunque no pase por el código.
- **Borrado de una cuenta entera** (migración 0038, ADR-039): `delete_account_data(tenant_id)`, `SECURITY DEFINER` y de `kapataz_owner`, es el único camino que borra datos protegidos. Hoy solo admite el espacio de demostración de la cuenta fijada; con otra cuenta, exista o no, falla con `KZD01`. Los triggers siguen activos: dejan pasar un `DELETE` solo si `account_deletions` tiene esa cuenta y la transacción en curso, y la función quita la fila al acabar. La aplicación no puede escribir esa tabla. El uso de IA y los dictados pasan a la cuenta padre, para que vaciar la demostración no devuelva los límites. La carpeta queda apuntada en `account_file_purges` hasta que se borra.
- La aplicación solo puede borrar de `source_documents` los descartados y los fallidos: lo impide la política restrictiva `only_never_approved` (S4-11).
- **Carga de la demostración desde la app** (migración 0039, ADR-024): `POST /api/auth/space` ejecuta `SetUpDemoSpace` en la misma petición. Primero va el contenido, en una transacción (`LoadDemoSpace`), y después los envíos, las emisiones y los cobros, cada uno en la suya (`DemoBiller`), porque la base de datos solo admite una emisión por transacción. Mientras tanto, `tenants.demo_loading_since` lleva la hora de la carga, y con ella puesta no se puede entrar. Si algo falla, el espacio se vacía con `EmptyDemoSpace` y responde `503 demostracion-no-cargada`; a los 5 minutos la marca se da por abandonada y la siguiente carga lo vacía. Los datos son dos JSON del paquete (`infrastructure/demo/data/`), y sus PDF, los de `DEMO_FILES_DIR`, cada uno comprobado con su SHA-256 (ADR-020).
- **Alta del espacio de demostración** (migración 0004, ADR-024): la cuenta padre fijada inserta su espacio por la política solo de `INSERT` `demo_space_from_parent`; el trigger `tenants_check_hierarchy` (`SECURITY INVOKER`) exige un padre visible y `standard` y deja inmutables `id`, `kind` y `parent_tenant_id`; el rol de la aplicación solo tiene en `tenants` `UPDATE (name)` y, desde la 0039, `UPDATE (demo_loading_since)`. Antes de crear el índice único y el trigger, la migración bloquea `tenants` y falla con `KZF14` si alguna fila existente ya los incumple (S3-R-05).
- **Códigos de error de los triggers** (SQLSTATE de clase `KZ`): `KZF00` es `TRUNCATE` y `KZFnn` sigue el número de la regla `RN-F-nn` (migración 0003). `KZF14` es el de `tenants_check_hierarchy` (migración 0004), el primero libre fuera del tramo de RN-F-01 a RN-F-13: una futura RN-F-14 tendrá que tomar otro código. `KZF08` (migración 0005) lleva dos reglas, RN-F-08 (el histórico y las extracciones no se modifican) y RN-08 (aprobado si y solo si tiene histórico); el mensaje de cada trigger empieza por la etiqueta de su regla (`RN-08:`, `RN-F-08:`). `KZR04` es el de `pending_actions_check_update` (RN-04, migración 0017) y `KZU28`, el de un periodo que no es el inicio de un mes en `global_ai_usage` (ADR-028). La migración 0019 añade `KZQ01` (número, serie, año o cliente de un presupuesto), `KZQ02` (versión enviada o sus líneas) y `KZA01` (`audit_events` solo de inserción). La 0021 añade `KZA02` (usuario de otra cuenta) y `KZF10` (cobro o devolución sobre una factura sin emitir, RN-F-10). La 0022 amplía `KZF04` a las fechas de otros años de la serie y a las futuras. La 0028 añade `KZC01` (compras de solo lectura, ADR-036). La 0038 añade `KZD01` (cuenta que no se puede borrar, ADR-039); el repositorio de cuentas lo convierte en `demostracion-no-disponible`, porque solo aparece si otra petición la ha vaciado antes.
- **Traducción de los códigos:** la unidad de trabajo (`infrastructure/persistence/sql_errors.py`) convierte en errores de la aplicación, con su slug (`DatabaseRuleError` en `application/errors.py`), `KZF02`, `KZF08`, `KZR04`, `KZQ01`, `KZQ02`, `KZA01` y `KZC01`: `factura-emitida-inmutable`, `historico-no-modificable` o, para RN-08, `cambio-de-estado-de-documento-no-permitido`; `KZC01`, `compra-no-modificable`. Las demás reglas de facturación (`KZF00`, `KZF01`, `KZF03`, `KZF04`, `KZF07`, `KZF10` y `KZF12`) comparten `regla-de-facturacion-incumplida` desde el Bloque 8: el dominio las comprueba antes, así que ver una es un error nuestro. Del mensaje solo lee esa etiqueta, nunca el resto. Los demás códigos siguen como error interno. La API no importa la persistencia (contrato de import-linter; R4-08, S4-12).

---

## 6. Flujo del agente

Bucle propio sobre la Messages API, sin frameworks (ADR-006). Las escrituras solo se proponen (ADR-018) y el contenido de los documentos es dato, nunca instrucción (RN-05, ADR-019).

```mermaid
sequenceDiagram
    autonumber
    actor U as Autónomo
    participant SPA as SPA Vue
    participant R as Router de chat
    participant O as Orquestador del agente
    participant P as PseudonymizerPort
    participant C as LlmPort con ClaudeLlm
    participant T as Herramientas
    participant DB as PostgreSQL

    U->>SPA: Mensaje de texto o transcripción
    SPA->>R: POST /api/chat
    R->>O: Mensaje con el contexto de cuenta
    O->>DB: Comprobar el límite de uso de la cuenta
    alt Límite agotado
        O-->>SPA: Aviso con el consumo por SSE. El resto de la app sigue
    else Hay margen
        O->>O: Prompt de sistema versionado, herramientas, últimos turnos y fragmentos delimitados como datos
        O->>P: Seudonimizar el contexto
        alt La seudonimización falla
            P-->>O: Error
            O-->>SPA: Aviso por SSE. No se envía nada a Claude
        else Seudonimización correcta
            P-->>O: SanitizedPrompt con [CLIENTE_1]. Las equivalencias se quedan en el servidor
            loop Máximo N iteraciones, 6 por defecto
                O->>C: SanitizedPrompt con prefijo estable para prompt caching
                C-->>O: Texto o llamadas a herramientas
                O->>T: Validar parámetros con su esquema Pydantic de application/agent
                alt Herramienta de lectura
                    T->>DB: Caso de uso de lectura con la cuenta fijada
                    DB-->>T: DTO
                    T-->>O: Resultado
                else Herramienta de escritura
                    T-->>O: PendingAction firmada con caducidad, sin crear el documento
                    O-->>SPA: Evento proposal por SSE, con la carga firmada
                end
                O->>P: Seudonimizar el resultado antes de devolverlo al modelo
            end
            O->>DB: Trazas en agent_runs y agent_steps, consumo en ai_usage
            O->>P: Restituir los datos reales en la respuesta
            O-->>SPA: Respuesta por SSE. Cifras desde el resultado de la herramienta
        end
    end
    opt Hay una PendingAction
        SPA->>U: Propuesta con Confirmar y Descartar
        U->>SPA: Confirmar
        SPA->>R: Confirmación desde la interfaz
        R->>DB: Comprobar firma, caducidad y que sigue al día, y caso de uso de escritura, en una transacción
    end
```

Claves del flujo:

- Las cifras que ve el usuario se renderizan desde el resultado de la herramienta, no desde el texto del modelo (RN-02, RF-CO-02).
- La restitución de nombres reales se hace también durante el streaming.
- Solo la interfaz confirma una escritura (RN-04). El agente nunca escribe por su cuenta.
- La tarjeta se pinta con la carga firmada, la misma en el evento `proposal` y en `GET /api/pending-actions/{id}`. Al confirmar, `CreateQuoteFromProposal` calcula otra vez los precios y comprueba el cliente; si algo difiere de lo firmado, responde 409 `propuesta-desactualizada` y no guarda nada (ADR-018, precisiones del Bloque 7).
- Confirmar y descartar comparten un límite de 10 por usuario y minuto (`UserRateLimit`, `api/rate_limit.py`), como dependencia de esas dos rutas y con el contador en el proceso. Por encima, 429 con `Retry-After`.
- La lista de herramientas que se ofrece es fija por ruta, para no romper el prompt caching; la lista blanca de cada turno se aplica en el servidor al ejecutar, y una llamada no permitida se rechaza y queda en la traza (ADR-019, precisiones del Bloque 6). Tras un resultado sospechoso no se permite ninguna escritura en el resto de la conversación (S6-06): el orquestador lo comprueba en la traza (`AgentTraceStore.suspicious_result_seen`).
- Si Claude no responde, el chat lo explica y el resto de la app sigue funcionando (RNF-08).

### Admisión y límites del turno (Bloque 6, fases 2.4 y 2.5)

Un turno ocupa CPU (spaCy), una conexión mientras dura el flujo y dinero. Lo que no puede salir se corta lo antes posible y en este orden, con fallo cerrado. Los hallazgos son de la revisión de seguridad intermedia (S6-04 y S6-14) y de la de sus arreglos (S6-R-06 y S6-R-07).

1. **`ChatLimitsMiddleware`** (`api/middleware.py`), solo en `POST /api/chat` y antes de leer el cuerpo:
   - exige una sesión válida, igual que `CurrentUser` (401 si no la hay);
   - admite 1 turno en curso por cuenta: el siguiente recibe un 429 al momento, con `Retry-After: 5`;
   - admite 10 turnos empezados por cuenta en una ventana deslizante de 60 s: el siguiente recibe un 429 con `Retry-After` hasta que sale el más antiguo.

   Cuenta todo turno admitido, aunque falle después. La respuesta es `/problemas/demasiadas-peticiones`, la misma que la de las subidas, y la SPA la avisa como `busy`. Los contadores son del proceso (uvicorn corre con uno) y solo guardan la cuenta y unas horas. Orden de los middlewares, de fuera a dentro: cabeceras, contexto, CSRF, tamaño, huecos de la subida y límites del chat. Los valores son de Borja (09/12/2026), sin tope global de turnos, y se comprueban en la prueba de carga de RNF-16 (Bloque 10).
2. **`StreamChatReply`** comprueba, antes de abrir el flujo y como respuesta HTTP normal:
   - el mensaje, de 1 a 4.000 caracteres;
   - la suscripción activa (RN-12, 403);
   - que la conversación sea del usuario (404).
3. **Admisión** (`ChatAdmissionGate`, `application/ai_usage/chat_admission.py`), solo con lecturas: el interruptor del modelo (`LlmCircuitBreaker`) y, si el chat se cuenta, `AiUsageMeter.check_admission`, que comprueba la ruta con modelo y `effort`, el límite de la cuenta y el tope global (ADR-028). Va **antes de guardar el mensaje, de abrir `agent_runs` y de seudonimizar**. Si falla, el flujo es solo el evento `error` (`limit_reached` o `unavailable`), sin escribir nada: una cuenta sin cupo no gasta CPU de spaCy. No reserva; la reserva de cada petición al modelo sigue siendo la barrera.
4. **Seudonimización con tiempo máximo:** `PresidioPseudonymizer` calcula en un hilo propio y, en el chat, espera como mucho 10 s contando la cola (60 s la primera vez, que carga spaCy). Si se agota, no se envía nada y el turno acaba en `unavailable`. Si el hilo se cuelga, no se puede parar: S6-R-02 está en `docs/pendientes.md` (Bloque 10).
5. **Topes del bucle** (`AgentLimits`): 6 iteraciones, 4 llamadas por respuesta, 8 por turno, 2 no válidas, 10 mensajes de historial y 4.000 tokens de salida por petición. `ClaudeLlm` espera 20 s al primer evento y 60 s en total. Tras 5 fallos seguidos de Claude, el interruptor deja de llamarlo durante 60 s.
6. **Consultas de las herramientas acotadas en la base de datos:**
   - `SqlBillingQueries` y `SqlPurchaseQueries` (las dos sobre `BoundedQueries`) fijan `statement_timeout` de 2 s en cada transacción (`set_config(..., true)`, equivalente a `SET LOCAL`) y ponen `LIMIT`. Los totales suman como mucho 5.000 documentos (`MAX_SUMMED_DOCUMENTS`).
   - `HybridPostgresSearch` también fija 2 s, admite como mucho 24 palabras en la consulta de texto y calcula el vector de la consulta en un hilo propio con tiempo máximo (S5-04). `buscar_trabajos_similares` admite 3 búsquedas por turno y 60 por hora y cuenta.
   - `SqlSuspiciousSources` va en una transacción `READ ONLY` con el mismo `statement_timeout` (S6-R-06).

   Si una consulta pasa de su tope de documentos o de su tiempo, el modelo recibe qué hacer, acotar el periodo o el cliente (`TOO_MANY_DOCUMENTS` y `QUERY_TIMEOUT` en `application/agent/query_tools.py`), y no el error genérico ni el texto de PostgreSQL.

**Gasto de las evaluaciones de pago** (fuera de la app; S6-01 y S6-R-01, ADR-028). Las evaluaciones con Claude real (`tools/measure_agent.py` del Bloque 6 y la evaluación de extracción del Bloque 4) apuntan lo que gastan en un registro acumulado, `backend/runs/gasto-evaluaciones.jsonl`, que lleva `tools/eval_spend.py`:

- está versionado, solo se amplía y `.gitattributes` lo une con `merge=union`;
- los importes van en texto y se leen como `Decimal`;
- sin el fichero no se lanza nada.

Antes de la primera llamada, cada ejecución reserva su presupuesto. Si lo ya gastado más esa reserva pasa del presupuesto aprobado del bloque o del tope duro común (`HARD_CAP_USD`, 70 $), no empieza. La clave de evaluación es de un espacio de trabajo propio en la consola de Anthropic y solo entra por `KAPATAZ_EVAL_ANTHROPIC_API_KEY`; las comprobaciones de Compose la rechazan en el `.env` y en cualquier servicio. Nada de esto corre en CI.

### Herramientas v1

| Herramienta | Tipo |
|---|---|
| `buscar_clientes(texto)` | Lectura |
| `total_facturado(cliente_id?, desde, hasta, agrupar_por?)` | Lectura |
| `ranking_clientes(desde, hasta, limite)` | Lectura |
| `precio_habitual(concepto)` | Lectura |
| `listar_facturas(filtros)` | Lectura |
| `listar_presupuestos(filtros)` | Lectura |
| `pendientes_de_cobro(cliente_id?, solo_vencidas?)` | Lectura |
| `buscar_trabajos_similares(descripcion)` | Lectura (RAG híbrido) |
| `buscar_proveedores(texto)` | Lectura (Bloque 9b) |
| `total_comprado(proveedor_id?, desde, hasta, agrupar_por?)` | Lectura (Bloque 9b; RN-16) |
| `precio_de_coste(concepto, proveedor_id?)` | Lectura (Bloque 9b; RN-15) |
| `proponer_presupuesto(cliente_id \| cliente_nuevo, asunto?, lineas[{concepto, cantidad, unidad?}], presupuesto_parecido?)` | Escritura → propuesta |
| `proponer_factura(cliente, lineas[] \| presupuesto_id, fase?, importe_anticipo?, lineas_adicionales[]?, garantia?)` | Escritura → propuesta |
| `proponer_cobro(factura_id, importe, fecha, forma)` | Escritura → propuesta |
| `proponer_rectificativa(factura_id, motivo, lineas[])` | Escritura → propuesta |

---

## 7. Flujo de emisión de factura

El caso de uso `IssueInvoice` (Bloque 2) convierte un borrador en una factura numerada e inmutable. Todo ocurre en **una sola transacción**: si algo falla, se deshace entero y no se consume número, así que no quedan huecos (RN-F-01). Desde la fase 2.2 del Bloque 8 se emite con `POST /api/invoices/{id}/issue`, y el bloque `SistemaInformatico` de cada registro (`SystemInfo`) sale de los ajustes: `SYSTEM_PRODUCER_NAME`, `SYSTEM_PRODUCER_TAX_ID`, `INSTALLATION_NUMBER` y el commit como versión (ADR-032). Sin el NIF del productor se usa uno ficticio, y la app no arranca así con la emisión real abierta.

```mermaid
sequenceDiagram
    autonumber
    actor U as Autónomo
    participant R as Router de facturas
    participant UC as IssueInvoice
    participant D as Invoice en el dominio
    participant DB as PostgreSQL
    participant RF as BillingRecordSubmissionPort
    participant K as Clock

    U->>R: Emitir el borrador, con el lock_version, el número y la fecha que vio en la hoja
    R->>UC: Borrador, usuario y lo confirmado
    UC->>UC: Suscripción activa (RN-12)
    UC->>DB: BEGIN y fijar la cuenta en la transacción
    UC->>DB: Tipo de cuenta: con la emisión real cerrada, solo la demostración (RN-13)
    UC->>DB: SELECT ... FOR UPDATE del borrador, con RLS (bloqueo 1)
    alt El borrador no existe o es de otra cuenta
        DB-->>UC: Sin filas
        UC-->>R: 404
    else Borrador encontrado
        UC->>DB: SELECT ... FOR UPDATE en billing_chain_heads de la cuenta (bloqueo 2)
        DB-->>UC: Cabeza de la cadena bloqueada, con el último BillingRecord
        UC->>K: Hora actual, que da la fecha de expedición y su año
        UC->>DB: SELECT ... FOR UPDATE en series_counters por cuenta, serie y año (bloqueo 3)
        DB-->>UC: Fila del contador bloqueada y última fecha de expedición de la serie
        UC->>DB: Leer profesional, cliente y versión del presupuesto
        UC->>D: issue_summary: el mismo resumen que la hoja de confirmación
        UC->>D: issue con el siguiente número: RN-F-06, RN-F-04 y RN-F-13
        alt Falta un dato, la serie choca, el número o la fecha ya no son los confirmados, la fecha no vale o el IVA no encaja
            D-->>UC: Error, y si cambió lo confirmado, con el resumen nuevo
            UC->>DB: ROLLBACK y se liberan los bloqueos
            UC-->>R: problem+json con el motivo
        else Validación correcta
            D-->>UC: Factura en estado issued con number e issued_at
            UC->>DB: Guardar la factura y el contador
            UC->>D: Crear BillingRecord de alta con contenido canónico y huella SHA-256 encadenada con el de la cabeza
            UC->>DB: Guardar el BillingRecord
            UC->>DB: Actualizar billing_chain_heads con el nuevo BillingRecord
            UC->>DB: Si sale de un presupuesto, SELECT ... FOR UPDATE de su fila y nuevo estado (bloqueo 4)
            UC->>DB: Evento de emisión en audit_events (RF-FA-08, ADR-035)
            UC->>RF: Registrar el BillingRecord
            Note over RF: NullBillingRecordSubmission no hace nada hasta el Bloque 12
            UC->>DB: COMMIT y se liberan los bloqueos
            UC-->>R: Factura emitida
        end
    end
```

Notas:

- El número se asigna al emitir, nunca al crear el borrador (RF-FA-02).
- Orden de los bloqueos: la fila del borrador, la cabeza de la cadena de la cuenta, el contador de la serie y la fila del presupuesto. Toda operación que añade un `BillingRecord` (alta, subsanación o anulación) bloquea la cabeza antes que el contador, siempre en ese orden y en la misma transacción (RN-F-07). Así, dos emisiones simultáneas no enlazan con el mismo registro anterior aunque sean de series distintas (F y R), y ninguna espera a otra en orden inverso.
- Las comprobaciones se hacen con todo bloqueado y en un solo sitio, el dominio. RN-F-04 se comprueba con el contador ya bloqueado, para que una emisión simultánea no pueda colarse entre la comprobación y el número. La lista de datos que faltan (RN-F-06) sale de `missing_to_issue`, la misma que enseña la pantalla de confirmación.
- **Lo que se confirma es lo que se emite.** `GET /api/invoices/{id}/issue-summary` y la emisión usan la misma función (`issue_summary`). Si entre una y otra cambia el número, la fecha o el exceso aceptado sobre lo pendiente del presupuesto (RN-F-11), no se emite: 409 `resumen-de-emision-desactualizado` con el resumen nuevo. Un toque doble emite una vez; el segundo recibe 409 `factura-emitida-inmutable`.
- **Serie.** Es la de «Mis datos» al emitir; el borrador no la compromete y una rectificativa va siempre en la suya. Si coincide con la de facturas importadas del mismo año, no se emite (Borja, 16/12/2026): 409 `serie-no-disponible`. «Mis datos» bloquea la cabeza de la cadena al guardar, así que la serie no cambia a media emisión.
- **Facturas de un presupuesto.** La fila del presupuesto se bloquea antes de calcular el resumen: lo pendiente y lo que resta la fase final salen de sus otras facturas, que no pueden cambiar a media emisión. La final no se emite a cero ni en negativo, ni con restas que ya no coinciden con lo emitido: 409 `fase-no-disponible` con el motivo (`docs/08` §8.3).
- **Estado del presupuesto** (RF-PR-04). Sale de sus facturas (`domain/billing/quote_billing.py`) y se recalcula al emitir una y al borrar un borrador. Sin factura final, lo cierra «Dar la obra por facturada», con el evento `quote_billing_closed` (ADR-035).
- **Cobros y rectificativas** (ADR-037). Cobrar, devolver, anular y crear el borrador de una rectificativa bloquean la cabeza de la cadena, como la emisión: el saldo y lo que queda facturado no cambian mientras se comprueban. El saldo lo calcula el dominio (`invoice_balance`) y, para los listados, `balance_sql` con la misma regla; `test_saldo_en_sql` compara los dos.
- **RN-F-04 en la base de datos** (migración 0022). El contador rechaza con `KZF04` una fecha anterior a la de otro año de la misma serie y una posterior a mañana. El día de margen cubre la diferencia entre el calendario español y el de la base de datos, que va en UTC.
- La fecha de expedición es la del calendario español: la hora del `Clock` se pasa a `Europe/Madrid` (`spain_date`, en `domain/spain_time.py`) y de ahí salen el año del contador (RN-F-01) y la comparación de RN-F-04. Una factura emitida a las 00:30 en Madrid es de ese día aunque en UTC sea el anterior. Canarias queda pendiente del asesor fiscal (ADR-012).
- Si la factura sale de un presupuesto, `IssueInvoice` lee su versión y el dominio copia de ella el tipo de destinatario y la antigüedad de la vivienda, igual que copia las partes. Con esos datos comprueba que el 10 % o la inversión del sujeto pasivo caben (RN-F-13); si no, la emisión se deshace como cualquier otro error de dominio.
- Las emisiones concurrentes de la misma cuenta esperan a esos bloqueos. La prueba del Bloque 2 lanza 20 emisiones en paralelo, en una cuenta y en varias, y exige cero huecos y cero duplicados. También lanza emisiones simultáneas de las series F y R en la misma cuenta y exige que la cadena no se bifurque.
- Tras el `COMMIT`, el trigger impide cualquier `UPDATE` o `DELETE` de los campos fiscales (RN-F-02). Corregir una factura es emitir una rectificativa (RN-F-03).
- El `BillingRecord` usa desde el Bloque 2 los campos de `RegistroAlta`. La huella sigue desde el Bloque 2 el algoritmo oficial de la AEAT (ADR-012). El Bloque 12 lo convierte a XML y lo envía. `kapataz-admin verify-billing-chain` (Bloque 8) comprueba la cadena y, además, que el contenido de cada registro cuadra con su factura.
- Los importes del borrador ya vienen calculados por el dominio (RN-01 a RN-03). La emisión no recalcula con el LLM ni acepta totales externos.

---

## 8. Multitenencia y seguridad

**Cuenta en cada transacción.** El router obtiene la sesión de la cookie y, con ella, el usuario y la cuenta. El caso de uso abre la transacción y fija la cuenta antes de la primera consulta. Las políticas RLS filtran por `tenant_id`. La aplicación usa un rol sin `BYPASSRLS`: si alguien olvida fijar la cuenta, la consulta no devuelve filas. Las únicas tablas sin RLS son las globales de la lista cerrada de §5.4, que solo consulta el repositorio de cuentas. La forma concreta de fijarla (un parámetro local a la transacción que leen las políticas) se cierra en el Bloque 2 con ADR-024.

**Cuenta en el worker.** Cada tarea de procrastinate que toca datos de negocio lleva su `tenant_id` (ADR-026). El worker fija la cuenta en cada transacción, igual que la api. Una cuenta no acapara la cola y un PDF que falla no detiene los demás.

**Colas del worker** (`infrastructure/queue`). Un solo proceso, `kapataz-worker`, atiende las cuatro primeras colas con dos workers de procrastinate, cada uno con concurrencia 1: uno para «ingesta», «indexado» y «mantenimiento», y otro solo para «correo», para que un enlace no espere a que acabe un PDF con OCR (ADR-026, «Precisiones del Bloque 10»). La quinta la atiende solo `kapataz-voz`, también con concurrencia 1 («Precisiones del Bloque 9»):

| Cola | Tarea | Quién la encola | Reintentos y límite |
|---|---|---|---|
| «ingesta» | `kapataz.ingest_document`: lectura, OCR, clasificación y extracción de un PDF subido (Bloque 4) | La subida, el reintento y la reclasificación, en su transacción | 4 después del primero, con espera exponencial (unos 13 min en total); como mucho 15 min por tarea |
| «indexado» | `kapataz.index_document`: fragmentos y vectores de un documento aprobado (ADR-007, Bloque 5). `kapataz.index_quote`: los de un presupuesto enviado (Bloque 7) | `ApproveDocument`, `SendQuote` y la carga del espacio de demostración, en su transacción | 1, a los 5 s, solo ante un fallo inesperado; como mucho 300 s por tarea |
| «mantenimiento» | Reencolar las tareas atascadas (periódica, cada minuto), como mucho 2 veces cada una; a la tercera, la tarea pasa a fallida y, si es una ingesta, su documento también, con motivo interno (S5-01; contador en `procrastinate.kapataz_stalled_jobs`, migración 0016). Además, dos tareas diarias, cuenta por cuenta: `kapataz.purge_conversations`, la retención de 90 días del chat (ADR-030), y `kapataz.expire_quotes`, la caducidad de los presupuestos enviados (ADR-034). Y cada hora, `kapataz.sweep_photos`, que borra las fotos sin convertir de más de 24 h (ADR-010), y `kapataz.purge_access_data`, que borra las entradas a medias y las peticiones de registro y de recuperación a las 24 h de usarse o caducar, y los contadores de intentos que llevan 24 h sin tocarse (ADR-025), y las sesiones de superadministración caducadas. También cada hora, `kapataz.purge_account_files` borra del disco las carpetas de cuentas borradas que quedaron pendientes (ADR-039). Y una vez al día, `kapataz.check_newest_opus`, que pregunta a la API de Claude, sin gastar tokens, qué Opus es el último y lo apunta (ADR-005) | procrastinate | — |
| «correo» | `kapataz.send_account_email`: verificación, recuperación y avisos de contraseña cambiada, de segundo factor activado o quitado, de códigos de recuperación nuevos y de códigos fallados (ADR-025, Bloque 10). Genera el token al enviar y guarda su resumen antes de que salga | El registro, la recuperación y el cambio de contraseña, en su transacción, haya o no algo que enviar (F-03). También los cambios del segundo factor, los códigos fallados y `kapataz-admin remove-second-factor` | 4 después del primero, a los 5, 25, 125 y 625 s |
| «transcripcion» | Transcribir un audio dictado con Whisper y borrarlo, también si falla (ADR-011, Bloque 9). Además, una periódica que barre el audio que deje un `kapataz-voz` muerto a mitad | La subida del audio, en su transacción | Ninguno: el audio ya se ha borrado y el usuario vuelve a dictar; como mucho 120 s por transcripción, provisional hasta medir el modelo con las grabaciones (excepción del Bloque 9, `docs/pendientes.md`) |

- La tarea de «correo» no lleva cuenta: se encola antes de saber cuál es. Lleva el tipo de email y el identificador de la petición, nunca el email ni el token (P-13). De un fallo del SMTP solo se registra el tipo, porque su mensaje lleva el destinatario.
- Las tareas de documento llevan solo identificadores (`tenant_id` y `document_id`, o `quote_id`): procrastinate escribe sus argumentos en el log (ADR-015). Una tarea sin cuenta, o sin documento o presupuesto válidos, se rechaza sin tocar datos de negocio.
- La ingesta y el indexado **comparten el cerrojo de la cuenta** (`cuenta:<tenant_id>`, modo `mutex`) y el reparto justo de prioridad: como mucho una tarea de cada cuenta en curso a la vez, de cualquiera de las dos colas. Así tampoco corren a la vez dos indexados del mismo documento. La transcripción no comparte ese cerrojo: no toca sus datos y no espera a un PDF de la misma cuenta; la limitan los topes por usuario y por cuenta de ADR-011.
- Un modelo de embeddings caído no es un fallo del indexado: se indexa solo el texto y se registra `indexado_sin_vectores` con el tipo del error. El límite de 300 s solo se agota si algo se ha colgado.

**Agente.** Las herramientas son casos de uso y heredan el mismo contexto. El agente de una cuenta no encuentra datos de otra (RN-10).

**404, nunca 403.** Un identificador de otra cuenta responde 404. No se revela que existe. Cada endpoint nuevo lleva una prueba de acceso desde otra cuenta.

**Ficheros.** `FileStoragePort` separa los PDFs por cuenta.

**Sesiones en cookie (ADR-025).**

- Cookie `HttpOnly`, `Secure` y `SameSite`. Sin tokens en el navegador.
- Mismo origen para app y API: sin CORS (ADR-013).
- Contraseña con Argon2id, protección CSRF y límite de intentos.
- Sesiones revocables: el usuario las ve y las cierra (RF-AC-02).
- TOTP opcional para el usuario.

**Superadministración (ADR-031).**

- Rol que no se obtiene por registro: los superadministradores viven en `platform_admins` y se crean fuera del registro. TOTP obligatorio.
- Para un cliente la zona no existe: su API responde 404 sin una sesión de superadministración. La página de acceso, `/plataforma`, sí carga, con su propio JavaScript (ADR-031, D7).
- No lee datos de negocio. Solo ve metadatos y agregados, como el coste por cuenta, que salen de funciones `SECURITY DEFINER` acotadas. El rol de la aplicación sigue sin `BYPASSRLS` (§5.4).
- Es el único que escribe `platform_settings`: modelo y `effort`, límites, plazos, apertura del registro y dirección de soporte. Desde la zona o, con acceso al servidor, con `kapataz-admin` en `kapataz-operator`.
- Sus rutas (`/api/platform/…`) van en un contrato aparte, `docs/api/openapi-plataforma.json` (K8). `PlatformGateMiddleware` responde el mismo 404 que una ruta que no existe si no hay sesión de la zona.
- Todo cambio queda registrado en `platform_audit_events` con fecha, autor y valores anterior y nuevo (RF-SA-06).

**Suscripción.** Su estado cambia por lo que responde Stripe, preguntado tras un webhook con firma verificada y sin efectos repetidos o en la comprobación diaria, y por los plazos que vencen. Nunca por lo que diga el navegador (ADR-016). Sin suscripción activa, la cuenta pasa a solo lectura (RN-12).

**Red y logs.** Solo el proxy del proveedor se expone a internet y enruta al puerto 8000 de la api; la BD y los servicios internos no (RNF-12). Solo el servicio `kapataz` está en la red compartida `kronoqr-app`, por la que llega el proxy; `kapataz-db` va solo en una red interna sin salida (`kapataz-internal`), y `kapataz` y `kapataz-worker` salen a internet por una red propia (`kapataz-egress`). `kapataz-voz` (Bloque 9) solo está en `kapataz-internal`: llega a la base de datos y no sale a internet. uvicorn solo acepta las cabeceras `X-Forwarded-*` de la subred de `kronoqr-app` (ADR-014). Los logs son structlog JSON con `request_id`, `run_id`, `tenant_id`, `use_case` y duración. Nunca NIF, nombres de clientes ni contenido de documentos (ADR-015).

**Trazas de error sin mensajes** (S2-03, S6-05 y S6-R-04; `infrastructure/logging/`). El mensaje de una excepción puede llevar datos de la cuenta: el `DETAIL` de PostgreSQL («Key (tenant_id, tax_id)=(…)»), el `input_value` de un `ValidationError` de Pydantic, un nombre o una dirección sin patrón reconocible. Por eso ninguna traza lleva mensajes. `traceback_without_messages` (`exception_summary.py`) forma la traza como la de Python (marcos, encadenamiento y grupos), pero de cada excepción solo da su tipo. De un error de la base de datos añade el SQLSTATE y los nombres de la restricción, la tabla, la columna y el esquema. Se usa en dos sitios:

- `exception_summary(error)` da el tipo y esa traza. Lo usan los fallos inesperados de la API (`peticion_fallida`), del chat (`chat_fallido`) y del progreso de documentos (`progreso_fallido`).
- `format_exception_safely` (`safe_traceback.py`) es el renderizador de excepciones de todos los logs (`setup.py`) y de los errores inesperados de `kapataz-admin`. Pasa por él cualquier `exc_info`: el `.exception()` de un logger de la app o de la librería estándar, y el «Exception in ASGI application» de uvicorn.

El análisis de amenazas completo está en [`03-modelo-amenazas.md`](./03-modelo-amenazas.md).

---

## Diseño

> Responsable: `ui-ux`. Implementa `arquitecto-vue` (componentes base en `frontend/src/components/base/`, tokens en `frontend/src/styles/tokens.css` y mapeados en `tailwind.config.ts`). Requisitos de partida: RNF-09 (móvil desde 360 px, objetivos ≥ 44 px), RNF-10 (WCAG 2.2 AA), RNF-11 (es-ES con i18n), RN-F-09 (marca de demostración), RN-04 (nada se escribe sin confirmación). Los contrastes de este documento están calculados con la fórmula de luminancia relativa de WCAG 2.x (calculados en el Bloque 0; se repetirán en CI con un test de tokens en el Bloque 10).

### Usuario y principios de diseño

**Usuario.** Un profesional de oficio (electricista, fontanero, reformista) sin perfil técnico. Dos contextos reales: en la obra, con el móvil en una mano, a veces con sol, guantes o prisa (HU-01, HU-18); y por la noche, con el portátil, repasando facturas y cobros (HU-09, HU-12). No quiere aprender una herramienta: quiere hablarle a un ayudante y que le salgan las cuentas bien. Teme equivocarse con Hacienda (HU-08, HU-13) y que le digan que un número es suyo cuando no lo es.

**Principios** (cada uno es comprobable en revisión de diseño):

1. **Móvil primero, a 360 px.** Se diseña la columna de 360 px y se amplía; nada que exija desplazamiento horizontal de la página. Las tablas de importes se convierten en tarjetas apiladas por debajo de 640 px. Todo objetivo táctil ≥ 44 × 44 px con 8 px de separación (RNF-09).
2. **Una acción principal por pantalla.** Un solo botón relleno (primario) visible a la vez; lo demás es secundario (contorno) o terciario (texto). En móvil, la acción principal queda anclada abajo, al alcance del pulgar.
3. **Las consecuencias fiscales se ven antes de pulsar.** Emitir y rectificar usan un estilo propio (botón «fiscal», con candado), nunca el del botón primario, y siempre abren una hoja de confirmación que resume qué número se asigna, importe, IVA y que no se podrá editar después.
4. **Borrador y emitida se distinguen sin leer.** Borrador: borde discontinuo, fondo neutro, banda diagonal «BORRADOR» y sin número. Emitida: borde continuo, candado, número visible y fondo de documento (`issued-bg`). Nunca se basa solo en el color (forma, borde e icono).
5. **El dinero lo muestra el servidor, el diseño lo hace legible.** Importes siempre con cifras tabulares, alineados a la derecha, con separador de miles y dos decimales (`1.234,50 €`). El front no recalcula (regla de `arquitecto-vue`); las diferencias (facturado, pendiente, exceso) llegan calculadas y se destacan con texto, no solo con color.
6. **La IA propone, la persona decide.** Todo lo que crea o cambia algo es una tarjeta de acción pendiente con «Confirmar» y «Descartar» (RN-04). Toda cifra del asistente enlaza a su documento (RF-CO-03) y todo precio propuesto dice de dónde sale (RN-06).
7. **Español llano, sin jerga.** «Sin cobrar», no «pendiente de liquidación»; «Se emite con el número F-2026-0013», no «Se asignará un identificador correlativo». Los errores dicen qué ha pasado y qué hacer. Tuteo, frases cortas, verbo en la acción del botón («Emitir factura», «Registrar cobro»).
8. **Estados siempre resueltos.** Cada vista tiene vacío, carga (esqueleto), error y sin conexión. Si algo no está disponible (IA agotada, sin red, solo lectura) se explica y se ofrece lo que sí se puede hacer (RF-UC-02, RNF-08).

### Paleta

La identidad sigue a la web de KodigoLab (kodigolab.es, revisada el 12/11/2026): fondo crema, texto marrón oscuro, terracota como color de marca y verde salvia como acento. Se mantienen sus valores siempre que cumplen WCAG AA (RNF-10). Hay tres ajustes:

- **Botón y enlaces en terracota más oscuro.** Su terracota (`#D66C3A`) con texto blanco da 3,46:1 y como enlace sobre el crema, 3,26:1; los dos quedan por debajo de 4,5. Por eso el botón primario y los enlaces usan un terracota más oscuro de la misma familia (`#B04E24`). `#D66C3A` se queda como `--color-brand` para el logotipo, iconos grandes, ilustraciones y el `theme-color` de la PWA.
- **Salvia solo como decoración.** `--color-accent` (`#7A9B76`) da 2,92:1 sobre el crema, así que nunca lleva información.
- **Modo oscuro propio.** La web no tiene modo oscuro: el de la app sale de la misma paleta, con fondos marrón muy oscuro y la terracota aclarada.

Para distinguirse de la marca, los avisos usan ocre y el documento emitido usa el marrón del texto («tinta»). Los tokens son variables CSS en `:root` (claro) y `:root[data-theme="dark"]` / `@media (prefers-color-scheme: dark)` (oscuro); Tailwind las referencia (`bg-surface`, `text-muted`), sin hexadecimales sueltos en componentes.

| Token | Uso | Claro | Oscuro |
|---|---|---|---|
| `--color-bg` | Fondo de la app (crema de la web) | `#FFF7ED` | `#1A1512` |
| `--color-surface` | Tarjetas, campos, hojas | `#FFFDFA` | `#241D19` |
| `--color-surface-alt` | Cabeceras de tabla, burbuja del usuario, zonas hundidas | `#FBEEE0` | `#2E2520` |
| `--color-text` | Texto principal | `#3A2E28` | `#F7EDE3` |
| `--color-text-muted` | Texto secundario, ayudas | `#6B5D54` | `#C2B2A6` |
| `--color-border` | Separadores decorativos (no portan información) | `#EADDCF` | `#3D332D` |
| `--color-border-strong` | Borde de campos y controles | `#8C7A6E` | `#8F7F74` |
| `--color-brand` | Logotipo, iconos grandes, ilustraciones, `theme-color` de la PWA. Nunca texto pequeño | `#D66C3A` | `#E58A5C` |
| `--color-accent` | Salvia de la web: solo decoración, nunca información | `#7A9B76` | `#9CB998` |
| `--color-primary` | Enlaces y botón primario (fondo) | `#B04E24` | `#F0956A` |
| `--color-primary-hover` | Botón primario al pasar o pulsar | `#8F3E1C` | `#F5AD8A` |
| `--color-on-primary` | Texto sobre primario | `#FFFFFF` | `#1A1512` |
| `--color-info-bg` | Fondo de avisos informativos | `#FFF0E5` | `#3A2418` |
| `--color-danger` | Errores, vencidas, acciones destructivas | `#B3261E` | `#FF9A92` |
| `--color-on-danger` | Texto sobre danger | `#FFFFFF` | `#2B0A07` |
| `--color-danger-bg` | Fondo de aviso de error | `#FCE9E7` | `#3A1613` |
| `--color-warning` | Texto de avisos (IVA, diferencias, sin cobrar) | `#7A4A00` | `#F5C95C` |
| `--color-warning-bg` | Fondo de avisos | `#FCEBC4` | `#3A2C0A` |
| `--color-success` | Cobrada, correcto | `#3F6B3B` | `#9CC495` |
| `--color-success-bg` | Fondo de éxito | `#EAF1E8` | `#1F2D1D` |
| `--color-draft` | Texto e icono de borrador | `#5E534C` | `#CFC3B9` |
| `--color-draft-bg` | Fondo de borrador | `#F1EAE3` | `#2E2722` |
| `--color-issued` | Texto, icono y botón fiscal de factura emitida («tinta») | `#3A2E28` | `#F2E6D9` |
| `--color-on-issued` | Texto sobre el botón fiscal | `#FFFFFF` | `#1A1512` |
| `--color-issued-bg` | Fondo de documento emitido | `#F3E6D8` | `#33291F` |
| `--color-focus` | Anillo de foco (2 px + 2 px de separación) | `#B04E24` | `#F0956A` |

**Contrastes calculados** (WCAG 2.x; texto normal ≥ 4,5:1, componentes y bordes ≥ 3:1). La columna «Mín.» es la exigencia aplicada; todas las parejas cumplen.

| Pareja (primer plano / fondo) | Claro | Oscuro | Mín. |
|---|---|---|---|
| `text` / `bg` | 12,35 | 15,67 | 4,5 |
| `text` / `surface` | 12,92 | 14,37 | 4,5 |
| `text` / `surface-alt` | 11,50 | 12,97 | 4,5 |
| `text-muted` / `bg` | 5,96 | 8,80 | 4,5 |
| `text-muted` / `surface` | 6,23 | 8,07 | 4,5 |
| `text-muted` / `surface-alt` | 5,55 | 7,29 | 4,5 |
| `on-primary` / `primary` | 5,30 | 7,94 | 4,5 |
| `on-primary` / `primary-hover` | 7,31 | 9,68 | 4,5 |
| `primary` / `bg` (enlaces) | 4,99 | 7,94 | 4,5 |
| `primary` / `surface` | 5,22 | 7,28 | 4,5 |
| `primary` / `info-bg` | 4,76 | 6,37 | 4,5 |
| `on-danger` / `danger` | 6,54 | 8,95 | 4,5 |
| `danger` / `surface` | 6,44 | 8,14 | 4,5 |
| `danger` / `danger-bg` | 5,59 | 7,89 | 4,5 |
| `text` / `danger-bg` | 11,21 | 13,94 | 4,5 |
| `warning` / `warning-bg` | 6,35 | 8,67 | 4,5 |
| `warning` / `surface` | 7,37 | 10,59 | 4,5 |
| `text` / `warning-bg` | 11,13 | 11,77 | 4,5 |
| `success` / `success-bg` | 5,40 | 7,40 | 4,5 |
| `success` / `surface` | 6,12 | 8,49 | 4,5 |
| `draft` / `draft-bg` | 6,25 | 8,51 | 4,5 |
| `issued` / `issued-bg` | 10,69 | 11,57 | 4,5 |
| `on-issued` / `issued` (botón fiscal) | 13,11 | 14,74 | 4,5 |
| `border-strong` / `bg` (borde de campo) | 3,86 | 4,70 | 3 |
| `border-strong` / `surface` | 4,04 | 4,31 | 3 |
| `focus` / `bg` | 4,99 | 7,94 | 3 |
| `focus` / `surface` | 5,22 | 7,28 | 3 |
| `brand` / `bg` (iconos grandes) | 3,26 | 7,00 | 3 |
| Referencia de la web: blanco sobre `#D66C3A` | 3,46 | — | no se usa |

Notas: `--color-border` (1,26 en claro, 1,47 en oscuro) solo separa filas y tarjetas; el límite de un campo o botón de contorno usa `border-strong`. El estado se comunica siempre con icono y texto además del color (borrador/emitida, vencida/cobrada). Borrador y emitida no dependen de que se distingan `draft` e `issued` por tono: lo hacen el borde (discontinuo/continuo), el candado y la banda. El botón fiscal usa `--color-issued` de fondo y `--color-on-issued` de texto: en claro es marrón «tinta» con texto blanco, y no se confunde con el botón primario terracota. Los gráficos, si los hubiera, no usan estos colores sin etiqueta. `src/styles/tokens.test.ts` lee esta tabla, calcula cada pareja con los tokens y falla si alguna baja de su mínimo o no coincide con la cifra publicada.

### Tipografía, espaciado, radios y sombras

**Fuentes.** Las mismas que la web de KodigoLab: **Poppins** (600 y 700) para títulos e **Inter** (variable) para el texto, los campos y todas las cifras. Las dos tienen licencia SIL OFL 1.1. Se alojan en nuestro servidor (`/assets/fonts`, subconjunto latino con acentos y `€`) y no se cargan desde Google Fonts, como hace la web: así no se envía la IP del usuario a un tercero (RNF-01) y funcionan sin conexión en la PWA. Pilas: títulos `Poppins, Inter, system-ui, sans-serif`; texto `Inter, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`. Con `font-display: swap`. Presupuesto de peso: ≤ 100 KB `woff2` entre las dos. Los PDF de presupuestos y facturas (ReportLab) incrustan las mismas fuentes.

**Cifras.** Todo importe, cantidad, fecha y número de documento va en Inter, nunca en Poppins, también dentro de un título o en el total. Lleva `font-variant-numeric: tabular-nums` (clase `.num`), para que las columnas alineen por la coma. El formato (`Intl`, es-ES) sale de un único módulo.

| Rol | Fuente | Tamaño / interlineado | Peso | Uso |
|---|---|---|---|---|
| `text-xs` | Inter | 12 / 16 px | 500 | Metadatos, etiqueta de chip (nunca para información crítica) |
| `text-sm` | Inter | 14 / 20 px | 400 / 500 | Ayudas, celdas de tabla densa |
| `text-base` | Inter | 16 / 24 px | 400 | Cuerpo y campos (16 px evita el zoom de iOS al enfocar) |
| `text-lg` | Poppins | 18 / 26 px | 600 | Títulos de tarjeta |
| `text-xl` | Poppins | 22 / 28 px | 700 | Título de pantalla |
| `text-2xl` | Inter | 28 / 34 px | 700 | Total del documento, cifras clave |

Pesos usados: Inter 400, 500, 600 y 700; Poppins 600 y 700, como en la web. Los botones van en Inter 600, como en la web. El texto respeta el ajuste de tamaño del usuario (unidades `rem`); la interfaz debe seguir siendo usable con zoom del 200 % (WCAG 1.4.4) y reflujo a 320 px (1.4.10).

**Espaciado** (base 4 px): `1`=4, `2`=8, `3`=12, `4`=16, `6`=24, `8`=32, `12`=48. Márgenes laterales de pantalla: 16 px en móvil, 24 px en tableta, columna central máxima de 1120 px en portátil. Separación mínima entre objetivos táctiles contiguos: 8 px.

**Radios** (los de la web: 14 px en tarjetas y botones en píldora): `--radius-sm` 8 px (campos pequeños, celdas destacadas), `--radius-md` 14 px (campos, tarjetas, burbujas de chat), `--radius-lg` 20 px (hojas inferiores, diálogos), `--radius-full` (botones, chips, botón de micrófono).

**Sombras** (cálidas, con el marrón del texto en lugar de negro, como la web; solo para elevar capas): `--shadow-1` `0 1px 2px rgb(58 46 40 / 0.06)` tarjetas; `--shadow-2` `0 8px 24px rgb(58 46 40 / 0.08)` menús y tarjetas destacadas (la `--sombra-suave` de la web); `--shadow-3` `0 16px 40px rgb(58 46 40 / 0.18)` diálogos y hojas. En oscuro se sustituyen por un borde `--color-border` y un fondo `surface-alt` (las sombras no se ven).

**Objetivos táctiles:** altura mínima de botones y campos 44 px (48 px el botón principal); filas de lista tocables, 56 px; botón de micrófono 56 px. Un icono de 20 px lleva un área tocable de 44 px (relleno invisible).

**Movimiento:** transiciones de 120–200 ms con `ease-out`; todas desaparecen o se reducen a un cambio de opacidad con `prefers-reduced-motion: reduce`.

### Componentes base

Todos en `components/base/`, solo con tokens. Estados comunes a todos los interactivos: reposo, hover (solo con puntero), foco visible, activo, deshabilitado (`aria-disabled`, con motivo accesible cuando es relevante), carga.

| Componente | Variantes y estados | Notas |
|---|---|---|
| **Botón** | Forma de píldora (`--radius-full`), como en la web. `primary` (relleno `primary`), `secondary` (contorno `border-strong`), `ghost` (texto), `danger` (relleno `danger`), `fiscal` (relleno `issued` con texto `on-issued`, icono de candado, borde doble de 2 px; solo para Emitir y Rectificar). Estados: reposo, foco, activo, deshabilitado, cargando (spinner + texto «Emitiendo…», no clicable). | 44 px de alto, 48 px el principal, texto de 16 px y verbo. Un solo `primary` por pantalla. |
| **Campo** (texto, número, importe, fecha, NIF, selector) | Reposo, foco (anillo), con valor, error (borde `danger`, icono y mensaje bajo el campo con `aria-describedby`), deshabilitado, solo lectura. | Etiqueta siempre visible encima (nunca solo placeholder). Importe: teclado numérico (`inputmode="decimal"`), sufijo `€`, cifras tabulares. Mensaje de error dice qué corregir. |
| **Tabla de importes** | Escritorio: tabla con cabecera fija; móvil (< 640 px): cada línea es una tarjeta apilada. Columnas: concepto, cantidad, unidad, precio, importe, origen del precio. Filas: normal, nueva/añadida (adicional), sin precio (aviso), editable, de solo lectura. | Importes a la derecha, `tabular-nums`. Pie con base, IVA por tipo, retención, total: texto `text-2xl` en el total. |
| **Tarjeta de documento** | Presupuesto, factura, histórico importado, rectificativa. Estados: borrador, emitida, vencida, anulada, solo histórico. Muestra número, cliente, fecha, importe y chip(s) de estado. | Borrador: borde discontinuo y banda diagonal «BORRADOR». Emitida: borde continuo, candado, fondo `issued-bg`. Toda la tarjeta es un enlace de 56 px mínimo. |
| **Tarjeta de acción pendiente** (PendingAction) | Pendiente, confirmando (cargando), confirmada, descartada, caducada, con error. | Título con el efecto en lenguaje llano («Crear presupuesto para Ana Gil»), resumen y, si aplica, la consecuencia («No se emite nada: queda como borrador»). Botones `Confirmar` (primary, o `fiscal` si emite) y `Descartar` (secondary). Tras decidir, queda en el historial sin botones. |
| **Chip de estado** | Estado fiscal: `Borrador`, `Emitida`, `Anulada`. Cobro: `Sin cobrar`, `Cobrada en parte`, `Cobrada`, `Vencida`. Presupuesto: `Enviado`, `Aceptado`, `Rechazado`, `Caducado`, `Facturado en parte`, `Facturado`. Revisión: `Requiere revisión`, `Revisado`. | Siempre icono + texto (nunca solo color); 28 px de alto visual, 44 px si es pulsable. Pareja `*-bg` + texto del mismo token. |
| **Burbuja de chat** | Usuario (`surface-alt`, a la derecha), asistente (`surface`, borde, a la izquierda), asistente escribiendo (streaming, tres puntos con texto oculto «El asistente está escribiendo»), error, no disponible. | El asistente puede contener tarjetas de resultado, de acción pendiente, citas (`[1]`) y el botón «Ver cómo lo ha calculado» (RF-CO-07). |
| **Botón de micrófono** | Inactivo, escuchando (pulso + temporizador), transcribiendo (spinner), error (permiso denegado o fallo). | 56 px. Pulsar para empezar y otra vez para parar, con «Cancelar» aparte; sin «mantener pulsado» (RF-VO-01, Bloque 9). Con `prefers-reduced-motion` el pulso es un anillo fijo. Cada estado tiene texto accesible («Dictar», «Grabando, pulsa para parar», «Transcribiendo», «No se pudo grabar»). La transcripción aparece en el campo, editable, antes de enviar (RF-VO-02). Diseño completo en [`09-diseno-voz.md`](./09-diseno-voz.md). |
| **Hoja de confirmación** | Hoja inferior (móvil) o diálogo (portátil), con foco atrapado y cierre con Esc. | Para emitir, rectificar y descartar con pérdida. Resume y exige un gesto explícito en el botón; no se confirma con Intro por accidente (el foco inicial está en «Cancelar»). |
| **Aviso (banner)** | Info, éxito, aviso, error, sin conexión, demostración. | Icono + título breve + acción. `role="status"` (info/éxito) o `role="alert"` (error); el de demostración es persistente. |
| **Barra de consumo de IA** | Normal, ≥ 80 %, agotado. | Texto («Has usado 412 de 500 consultas este mes») además de la barra; con `role="progressbar"` y valores. |

### Bocetos de pantallas

Convenciones: `|` bordes del dispositivo; `[Botón]` acción; `[*Botón*]` acción principal (relleno); `[#Emitir#]` botón fiscal con candado; `(chip)` chip de estado; `= = =` borde discontinuo (borrador); `###` borde continuo con candado (emitida). Los móviles son de 360 px; se dibuja el portátil solo cuando cambia la estructura. La cabecera real es la de [`11-diseno-cuenta-y-plataforma.md`](./11-diseno-cuenta-y-plataforma.md), §3.

#### Chat con tarjeta de resultado y tarjeta de acción pendiente

```
+--------------------------------------+
| Kapataz                      [Menu]  |
+--------------------------------------+
|                                      |
|   +------------------------------+   |
|   | Hazme un presupuesto para    |   |
|   | Ana Gil: tres puntos de luz  |   |
|   +------------------------------+   |
|                                      |
| +----------------------------------+ |
| | He preparado un presupuesto con  | |
| | los precios que sueles cobrar.   | |
| |                                  | |
| |  TARJETA DE RESULTADO            | |
| |  3 x Punto de luz       135,00 € | |
| |  mediana de 12 facturas [1]      | |
| |  Base                   135,00 € | |
| |  IVA 21 %                28,35 € | |
| |  Total                  163,35 € | |
| |  [Ver como lo ha calculado]      | |
| +----------------------------------+ |
|                                      |
| +- - - - - - - - - - - - - - - - - + |
| | ACCION PENDIENTE (borrador)      | |
| | Crear presupuesto para Ana Gil   | |
| | Se guarda como borrador: no se   | |
| | envia ni se emite nada.          | |
| |                                  | |
| | [*Confirmar*]       [Descartar]  | |
| +- - - - - - - - - - - - - - - - - + |
|                                      |
+--------------------------------------+
| [Mic]  Escribe o dicta...     [Enviar]|
+--------------------------------------+
```

- «mediana de 12 facturas [1]» es la cita; `[1]` enlaza al documento fuente (RF-CO-03, RN-06).
- Las cifras de la tarjeta vienen de la herramienta, no del texto del modelo (RF-CO-02).
- Primera vez: antes de enviar el primer mensaje aparece el aviso de IA (ver microcopias) y se pide aceptarlo.
- Portátil: columna central de 720 px; a la derecha, un panel plegable «Cómo lo ha calculado» con herramientas y parámetros (RF-CO-07). Al confirmar, la tarjeta pasa a «Presupuesto P-2026-0015 creado como borrador» con enlace.

#### Presupuesto en el editor, con líneas y origen del precio

```
+--------------------------------------+
| < Presupuestos      (Borrador)       |
| Cliente: Ana Gil                     |
+= = = = = = = = = = = = = = = = = = =+
|  BORRADOR  P-2026-0014               |
|                                      |
| +----------------------------------+ |
| | Punto de luz                     | |
| | 3 ud  x  45,00 €      135,00 €   | |
| | (i) Mediana de 12 facturas       | |
| |     rango 38-52 €                | |
| +----------------------------------+ |
| | Enchufe en cocina                | |
| | 1 ud  x  [   ?   ]       ---     | |
| | (!) Sin precio: hay 2 muestras,  | |
| |     faltan para proponerlo       | |
| | [Poner precio]                   | |
| +----------------------------------+ |
| | [+ Anadir linea]                 | |
|                                      |
| IVA de la obra: 21 %   [Por que?]    |
| (!) Material: 36 % de la base.       |
|     El limite del 10 % es el 40 %.   |
|                                      |
| Base                         135,00 €|
| IVA 21 %                      28,35 €|
| Total                        163,35 €|
+--------------------------------------+
| [Descargar]        [*Compartir*]     |
+--------------------------------------+
```

- Se guarda solo, y además hay un «Guardar» siempre a la vista en la barra de abajo (`docs/07` §5.7). «Compartir» y «Descargar» pasan el borrador a «Enviado» tras una hoja de confirmación (P4 de la fase 1, `docs/07-diseno-presupuestos.md` apartado 6): en móvil, el editor lleva «Vista previa» y esos dos botones están en la vista previa del PDF; en portátil, junto a ella. El cliente no se cambia una vez creado el presupuesto.
- El origen del precio es un enlace con icono `(i)`: catálogo, mediana del histórico (con número de muestras y rango, RN-07) o «presupuesto similar P-2025-0031». Sin origen, la línea queda sin precio y con `(!)` (RN-06).
- El borrador lleva su número desde que se crea (P3 del Bloque 7, ADR-034): «BORRADOR» marca que aún no se ha enviado, no que falte el número.
- El tipo de IVA lo decide siempre la regla (RN-F-13, D3 de `docs/07-diseno-presupuestos.md`): no hay selector de 10 % o 21 %. «¿Por qué?» explica la decisión (destinatario, vivienda y peso del material). Sin destinatario o sin la vivienda, el IVA queda pendiente y no hay total.
- El aviso del material aparece al llegar al 35 % (RN-F-13). Si pasa del 40 %, el tipo cambia a 21 % y «¿Por qué?» lo explica.
- Portátil: tabla de importes con columnas concepto, cantidad, precio, importe y origen; los totales en una columna lateral fija.

#### Facturación por fases

```
+--------------------------------------+
| < P-2026-0014   (Facturado en parte) |
| Reforma cocina - Marta Lopez Garcia  |
+--------------------------------------+
| Presupuestado (base)       10.000,00 |
| Facturado                   7.000,00 |
| Pendiente                   3.000,00 |
| ------------------------------------ |
| Diferencia con lo presupuestado   0,00|
|                                      |
| Facturas de esta obra                |
| +----------------------------------+ |
| | [lock] F-2026-0009  Anticipo     | |
| |        3.000,00 base (Sin cobrar)| |
| +----------------------------------+ |
| | [lock] F-2026-0011 Certificacion | |
| |        4.000,00 base (Cobrada)   | |
| +----------------------------------+ |
|                                      |
| Siguiente fase                       |
| [Anticipo] [Certificacion] [Final]   |
|                                      |
| (!) Quedan 3.000,00 € por facturar.  |
|     Una fase de 4.000,00 € lo supera |
|     en 1.000,00 €. Tendras que       |
|     confirmarlo para emitirla.       |
+--------------------------------------+
| [*Preparar fase final*]              |
+--------------------------------------+
```

Fase final, resumen del borrador:

```
| FASE FINAL - borrador                |
| Servicio prestado          10.000,00 |
| Ya facturado (F-2026-0009, -0011)    |
|                           -7.000,00  |
| Base de esta factura        3.000,00 |
| IVA 21 %                      630,00 |
| Total de esta factura       3.630,00 |
| [ ] Retener garantia: [ 5 ] %  hasta |
|     [ 12 meses ]                     |
```

- El importe de cada anticipo se introduce como «lo que ha cobrado el cliente» y la app calcula la base (ejemplo: 6.000 € al 10 % da base 5.454,55 €).
- Si el servicio prestado es menor que lo facturado, el botón principal cambia a «Preparar rectificativa» y se explica por qué (escenario «Se ha facturado más de lo que se ha hecho»).
- Un presupuesto con líneas a dos tipos de IVA muestra «Se generarán 2 facturas: obra al 10 % y electrodoméstico al 21 %» antes de continuar.
- Portátil: dos columnas; a la izquierda el resumen y a la derecha el listado de facturas con enlace a cada una.

#### Confirmación de emisión

Hoja inferior en móvil, diálogo centrado en portátil. Foco inicial en «Volver».

```
+--------------------------------------+
| (pantalla del borrador, atenuada)    |
+======================================+
| ########### EMITIR FACTURA ########## |
|                                      |
| [lock] Al emitirla:                  |
|  - Se le asigna el numero F-2026-0013|
|  - Ya no se podra editar ni borrar   |
|  - Si hay un fallo se corrige con    |
|    una factura rectificativa         |
|                                      |
| Cliente        Marta Lopez Garcia    |
| Base                       3.000,00 € |
| IVA 21 %                     630,00 € |
| Total                      3.630,00 € |
| Fecha de expedicion      12/11/2026  |
| Vencimiento              12/12/2026  |
|                                      |
| [Volver]                             |
| [#Emitir factura F-2026-0013#]       |
+--------------------------------------+
```

- El botón repite el número y la palabra «Emitir» para que no se pulse por inercia. No hay emisión con Intro desde el campo; solo con el botón.
- Si faltan datos obligatorios (RN-F-06), no hay botón: se lista qué falta con enlace a cada campo.
- Con cuenta de demostración, una línea extra: «Esta factura llevará la marca “Documento de demostración”».
- Si Verifactu rechaza o retrasa el registro (RF-VF-04), la factura sigue emitida y la ficha muestra un aviso «Pendiente de enviar a Hacienda — se reintenta solo» o «Hacienda ha rechazado el registro: [motivo]. [Cómo corregirlo]».

#### Revisión de una extracción con el PDF al lado

Móvil (pestañas, el PDF y los datos no caben a la vez):

```
+--------------------------------------+
| < Importar        Factura-ruiz.pdf   |
| (Requiere revision)                  |
+--------------------------------------+
| [ Datos ]  [ PDF ]                   |
+--------------------------------------+
| (!) El total no coincide con la suma |
|     (diferencia 90,00 €)             |
|                                      |
| Numero          [ 2025-0042       ]  |
| Fecha           [ 14/03/2025      ]  |
| Cliente         [ Construcciones R]  |
| NIF             [ B12345678       ]  |
|                 (!) confianza baja   |
|                                      |
| Lineas                               |
| +----------------------------------+ |
| | Cuadro electrico   1 x 800,00    | |
| | Cableado          20 x 10,00     | |
| +----------------------------------+ |
| Base 1.000,00  IVA 21 % 210,00       |
| Total declarado 1.300,00             |
|                                      |
+--------------------------------------+
| [Excluir]            [*Aprobar*]     |
+--------------------------------------+
```

Portátil (dos paneles; al tocar un campo, se resalta su zona en el PDF):

```
+-----------------------------+------------------------------+
| Factura-ruiz.pdf  (!) 3     | Datos extraidos              |
| +-------------------------+ | (!) Total no coincide (90 €) |
| |  [pagina 1 de 2]        | | Numero   [ 2025-0042 ]       |
| |  ...                    | | NIF      [ B12345678 ] (!)   |
| |  [NIF: B12345678] <-----+-+-- campo resaltado en el PDF   |
| |  ...                    | | Lineas ...                   |
| +-------------------------+ | Total declarado   1.300,00 € |
| [<] 1 / 2 [>]  [Zoom -][+]  | [Excluir]        [*Aprobar*] |
+-----------------------------+------------------------------+
```

- Los campos de baja confianza y los que no cuadran se marcan con `(!)` y se listan arriba; se puede saltar de uno a otro con teclado.
- «Aprobar» queda deshabilitado mientras haya un error aritmético sin corregir o sin aceptar expresamente («Mantener el total tal como está»). Hasta aprobar, el documento no cuenta para consultas (RN-08).
- Importación duplicada (RF-IN-07): aviso «Este PDF ya está importado el 02/11/2026. [Ver el existente]».

#### Listado de facturas con estado de cobro y vencidas

```
+--------------------------------------+
| Facturas              [Exportar Excel]|
| [Todas] [Sin cobrar] [Vencidas (2)]  |
+--------------------------------------+
| (!) Tienes 2 facturas vencidas       |
|     por 1.980,00 €.  [Ver]           |
+--------------------------------------+
| [lock] F-2026-0012  Const. Ruiz      |
|        1.210,00 €                    |
|        (Vencida hace 5 dias)         |
|        [Preparar reclamacion]        |
+--------------------------------------+
| [lock] F-2026-0011  Marta Lopez G.   |
|        4.840,00 €     (Cobrada)      |
+--------------------------------------+
| [lock] F-2026-0010  Ana Gil          |
|          600,00 €  (Cobrada en parte)|
|        Quedan 120,00 € por cobrar    |
+--------------------------------------+
| = = = = = = = = = = = = = = = = = = =|
|  BORRADOR   Pedro Sanz       242,00 €|
+--------------------------------------+
|                          [*+ Nueva*]  |
+--------------------------------------+
```

- «Preparar reclamación» abre un mensaje editable con número, importe pendiente y vencimiento, y el botón «Compartir» (RF-FA-14, RF-FA-13). La app no envía nada.
- Registrar cobro: hoja con importe (por defecto lo pendiente), fecha y forma (efectivo, Bizum, transferencia, tarjeta, otra). Con cobro superior: «Quedan 120,00 € por cobrar». En efectivo sobre una obra al 10 %: aviso (ver microcopias).
- Portátil: tabla con columnas número, cliente, fecha, vencimiento, total, pendiente y estado; filtros arriba a la izquierda; exportación en la barra superior.

#### Límite de IA agotado

```
+--------------------------------------+
| Kapataz                      [Menu]  |
+--------------------------------------+
| +----------------------------------+ |
| | (!) Has agotado tus consultas de |
| |     IA de este mes               | |
| |  [=================] 500 de 500  | |
| |  Se renuevan el 1 de diciembre.  | |
| |                                  | |
| |  Puedes seguir con:              | |
| |  [Crear presupuesto]             | |
| |  [Crear factura]                 | |
| |  [Ver facturas y cobros]         | |
| +----------------------------------+ |
|                                      |
+--------------------------------------+
| [Mic] Asistente en pausa   [Enviar]  |   (campo y botones deshabilitados,
+--------------------------------------+    con el motivo asociado)
```

- Al llegar al 80 % se muestra un aviso discreto en el chat con el consumo. Los umbrales son una propuesta (ver preguntas).
- Mismo patrón si Claude no responde, con otro texto: «El asistente no está disponible ahora mismo. Lo demás funciona con normalidad» (RNF-08).

#### Sin conexión

```
+--------------------------------------+
| (!) Sin conexion                     |
|     Puedes mirar lo que ya has       |
|     abierto, pero no guardar ni      |
|     emitir nada hasta que vuelva.    |
+--------------------------------------+
| Facturas                             |
| ...(contenido ya cargado)            |
|                                      |
|  [Emitir factura]   <- deshabilitado |
+--------------------------------------+
```

- No se encolan escrituras (RF-MO-03, ADR-027): los botones de guardar, emitir, cobrar y confirmar quedan deshabilitados, no desaparecen. El motivo es el aviso de arriba, que no se va al desplazar; en una hoja, que lo tapa, va junto al botón.
- Al volver la red, el banner cambia a «Ya tienes conexión» durante 3 s y se rehabilitan los controles. Lo que la persona estaba escribiendo se conserva en pantalla.
- Nueva versión de la PWA (RF-MO-04): banner «Hay una versión nueva. [Actualizar]»; no recarga mientras haya un formulario con cambios sin guardar sin pedir permiso.

#### Marca «Documento de demostración»

Solo en el espacio de demostración (RN-F-09, RN-13); en una cuenta real no existe y no hay ajuste para ponerla o quitarla.

```
+--------------------------------------+
| DOCUMENTO DE DEMOSTRACION - datos    |
| de ejemplo, sin validez fiscal       |
+--------------------------------------+
| (interior de la app)                 |
```

Factura en pantalla y en PDF:

```
+--------------------------------------+
|  \   DOCUMENTO DE DEMOSTRACION    /  |
|   \                              /   |
|    F-2026-0001      FACTURA          |
|    ...                               |
|   /                              \   |
+--------------------------------------+
```

- App: banda superior fija en todas las pantallas del espacio de demostración (`warning` / `warning-bg`, contraste 6,66 en claro y 8,67 en oscuro), con botón «Vaciar datos de ejemplo» (RF-CF-04).
- Factura y PDF: marca diagonal repetida de texto (no una imagen, para que sea legible a pantalla y a impresión) con contraste ≥ 4,5:1 sobre el fondo, sin tapar importes ni datos legibles; no se puede quitar desde la interfaz.
- Las cuentas de cortesía con registro cerrado (RN-13) ven siempre esta marca.

#### Importación y revisión de documentos (Bloque 4)

El diseño completo (pantallas Documentos y Revisión, estados, resaltado de campos dudosos sobre el PDF, accesibilidad, microcopias con claves i18n y propuestas) está en [`05-diseno-importacion.md`](./05-diseno-importacion.md). Decisiones que afectan al sistema de diseño:

- Componentes base nuevos: `BaseBadge` (insignia de estado con icono y texto; tonos neutro, en curso, éxito, aviso, error y borrador) y `BaseAlert` (aviso con `role` según gravedad).
- Tokens nuevos `--color-mark`, `--color-mark-bg` y `--color-mark-active` para marcar campos sobre el PDF: iguales en claro y oscuro porque la página del PDF es siempre blanca (contraste 7,48:1 y 5,30:1 contra blanco; el texto del PDF bajo la marca conserva ≥ 10:1).
- Aprobar un documento importado no es un acto fiscal: botón primario normal, sin candado ni hoja de confirmación. Lo importado se marca «Del histórico», sin candado, para no confundirlo con una factura emitida.
- En móvil, la revisión usa pestañas «Datos» y «Documento» (no apilado); ver §1 del documento enlazado.

#### Chat con el agente (Bloque 6)

El diseño completo (estados del turno, textos de «Consultando…» por herramienta, aviso de uso al 80 %, límite alcanzado, conversación continua y «Nueva conversación», fuentes, panel «Cómo lo he calculado», accesibilidad, microcopias y criterios de aceptación) está en [`06-diseno-chat.md`](./06-diseno-chat.md). Decisiones que afectan al sistema de diseño:

- Sin componentes ni tokens nuevos obligatorios: `ChatBubble` gana la prop `activity` y `BaseAlert` la opción `dismissible`; `BaseDisclosure` es opcional.
- Las fuentes enlazan solo si hay vista (documentos del histórico); facturas, presupuestos y clientes se muestran como texto plano, sin aspecto de enlace, hasta los Bloques 7-8.
- «Cómo lo he calculado» es un desplegable bajo cada respuesta, no un panel lateral, y solo existe en vivo: tras recargar la pestaña no se reconstruye.
- El límite de IA alcanzado se dibuja como aviso (`warning`), no como error, y deshabilita el campo con su motivo; un fallo temporal del asistente no lo deshabilita.

#### Voz en el chat (Bloque 9)

El diseño completo (estados del micrófono, franja de grabación, permiso, errores, conversión a WAV en el navegador, accesibilidad, microcopias y criterios de aceptación) está en [`09-diseno-voz.md`](./09-diseno-voz.md). Decisiones que afectan al sistema de diseño:

- Sin componentes base ni tokens nuevos: el botón y la franja viven en `features/chat`.
- Pulsar para empezar y para parar, con «Cancelar» aparte; sin «mantener pulsado».
- Mientras se graba o se transcribe, una franja ocupa el sitio del campo y de «Enviar».
- Sin chat disponible, o si el navegador no puede grabar, no hay botón.

#### Fotos y compras (Bloque 9b)

El diseño completo (subida con «Hacer foto», hoja de fotos, «Repite la foto», confirmación rápida, revisión de un documento de proveedor, pantalla de compras, botón de adjuntar del chat, accesibilidad y criterios de aceptación) está en [`10-diseno-compras.md`](./10-diseno-compras.md). Decisiones que afectan al sistema de diseño:

- Insignia «Compra», con icono de carrito, distinta de «Del histórico».
- Ordenar las fotos con botones «Antes» y «Después», no solo arrastrando.
- «Repite la foto» en tono warning: no es un error del usuario ni del sistema.

#### Cuenta, pago y plataforma (Bloque 10)

El diseño completo (menú, Ajustes, acceso y segundo factor, exportación y cierre de la cuenta, demostración, suscripción, primer arranque, PWA y zona de superadministración) está en [`11-diseno-cuenta-y-plataforma.md`](./11-diseno-cuenta-y-plataforma.md). Decisiones que afectan al sistema de diseño:

- Una sola banda de cuenta bajo la cabecera, para el cierre pedido, la solo lectura y el cobro fallido. La de demostración va aparte.
- Cerrar la cuenta usa el botón `danger`; el botón `fiscal` sigue siendo solo para emitir.
- La zona de superadministración comparte tokens y componentes base, pero es otra página y otro JavaScript.

### Microcopias clave

Tono: tuteo, directo, sin tecnicismos, sin exclamaciones. Todos los textos van en los ficheros de i18n (`es-ES`), con claves por funcionalidad.

**Aviso de uso de IA (primera interacción con el asistente, RNF-01).** Hoja que hay que aceptar una vez; queda registrado cuándo se aceptó y se puede releer en Ajustes. Si cambia lo que dice, cambia su versión en tres sitios (`domain/accounts/ai_notice.py`, `api/schemas/auth.py` y `stores/aiNotice.ts`) y hay que volver a aceptarla.

> **Antes de empezar: cómo usa Kapataz la inteligencia artificial**
> El asistente de Kapataz es una inteligencia artificial, no una persona. Para responderte y leer tus documentos, enviamos a Claude, de Anthropic, el texto de tus mensajes, dictados y documentos, y los datos de tu cuenta que hagan falta, como presupuestos, facturas y precios.
> Antes sustituimos por etiquetas como «[CLIENTE_1]» los nombres, NIF, direcciones y datos de contacto que reconocemos, tuyos y de tus clientes y proveedores. No es infalible: puede escaparse alguno. No escribas datos de salud ni otros datos delicados.
> Tus PDF, fotos y audios no se envían a la IA.
> Anthropic guarda el texto en Estados Unidos y puede procesarlo en otros países. Lo borra en 30 días, salvo lo que marque por seguridad, que puede guardar hasta 2 años. No lo usa para entrenar sus modelos.
> Los totales los calcula Kapataz, no la IA. La IA puede equivocarse al contestarte y al leer tus documentos: revisa siempre antes de confirmar.
> ¿Dudas? contacto@kodigolab.es
> [Entendido, continuar] [Ahora no]

«Más información» se añade con los textos legales (Bloque 10, fase 11).

**Emitir (hoja de confirmación).**
- Título: «Emitir factura»
- Cuerpo: «Se le asigna el número F-2026-0013. Una vez emitida no se puede editar ni borrar. Si hay un fallo, se corrige con una factura rectificativa.»
- Botones: «Volver» / «Emitir factura F-2026-0013».
- Resultado: «Factura F-2026-0013 emitida. [Descargar PDF] [Compartir]».

**Rectificar.**
- Título: «Corregir factura F-2026-0003»
- Cuerpo: «La factura original no se toca. Se emite una factura rectificativa que la corrige y la cita. Indica por qué la corriges.»
- Opciones: «Corregir solo la diferencia» / «Sustituir la factura completa»; campo obligatorio «Motivo».
- Aviso de intento de edición (escenario «Factura emitida inmutable»): «Esta factura ya está emitida y no se puede cambiar. Puedes corregirla con una factura rectificativa. [Crear rectificativa]».

**Aviso de IVA 10 % / 21 % (RN-F-13).**
- Selector, ayuda: «El tipo de IVA se aplica a toda la obra, material incluido.»
- 10 % cumplido: «Esta obra puede ir al 10 %: vivienda de uso particular, terminada hace más de 2 años y material por debajo del 40 % de la base.»
- Cerca del límite: «El material es el 36 % de la base. Si pasa del 40 %, toda la obra irá al 21 %.»
- Superado: «El material es el 52 % de la base: toda la obra va al 21 %. [Por qué]»
- Anticipo ya al 10 % y final al 21 %: «El material ha superado el 40 %. La fase final va al 21 %. Lo ya facturado al 10 % no se puede subir: tendrás que ingresar 110,00 € de IVA por la diferencia. Consúltalo con tu gestoría.»
- Dos tipos: «Este presupuesto tiene líneas a dos tipos de IVA. Se generarán 2 facturas: una con la obra al 10 % y otra con lo que va al 21 %.»
- Cobro en efectivo al 10 %: «El 10 % exige que la obra se pague con tarjeta, transferencia, cheque nominativo o ingreso en cuenta. Un cobro en efectivo puede ponerlo en riesgo. Consúltalo con tu gestoría.»

**Otros avisos de importes (RN-F-10, RN-F-11).**
- Cobro mayor que lo pendiente: «Quedan 120,00 € por cobrar. Pon un importe igual o menor.»
- Factura sobre lo presupuestado: «Esta factura supera lo presupuestado en 3.000,00 €. ¿Quieres emitirla igualmente?»
- Fase mayor que lo pendiente: «Quedan 3.000,00 € por facturar; esta fase lo supera en 1.000,00 €. Se emite solo si lo confirmas.»
- Facturado de más: «Has facturado 1.000,00 € más de lo que dices haber hecho. En lugar de una factura final, te proponemos una rectificativa.»

**Errores (qué ha pasado y qué hacer).**
- Datos obligatorios: «No se puede emitir todavía. Falta: NIF del cliente, descripción de la operación. [Completar]»
- Sin red: «No hay conexión. No se ha guardado nada. Inténtalo cuando vuelva.»
- Error del servidor: «Algo ha ido mal por nuestra parte y no se ha guardado. Inténtalo de nuevo; si sigue igual, escríbenos.»
- Cliente ambiguo (agente): «Tengo dos clientes que encajan: Marta López García y Marta López Ruiz. ¿A cuál te refieres?»
- Sin datos: «No encuentro facturas de ese cliente en este periodo.»
- Pregunta fiscal (RN-09): «Te lo cuento en general, pero para tu caso concreto pregunta a tu gestoría.»
- Permiso de micrófono: «Kapataz no puede usar el micrófono. Actívalo en los ajustes del navegador o escribe el mensaje.»
- Voz sin entender: «No he entendido el audio. Puedes repetirlo o escribirlo.»
- Documento descartado: «No parece una factura ni un presupuesto: es un contrato. No se ha importado.»
- Importe no cuadra: «El total no coincide con la suma (diferencia 90,00 €). Revísalo antes de aprobarlo.»
- IA agotada: «Has usado toda la IA de este mes. Se renueva el 1 de diciembre. Mientras tanto puedes crear facturas y presupuestos con los formularios.»
- IA no disponible: «El asistente no está disponible ahora mismo. Todo lo demás funciona con normalidad.»
- Sin conexión (banner): «Sin conexión. Puedes mirar lo que ya has abierto, pero no guardar ni emitir nada hasta que vuelva.»
- Solo lectura (RN-12): «Tu suscripción ha terminado. Puedes consultar y exportar tus datos hasta el 10 de febrero, pero no crear documentos. [Volver a suscribirme] [Exportar mis datos]»
- Vencida: «La factura F-2026-0012 venció hace 5 días y quedan 1.210,00 € por cobrar. [Preparar reclamación]»

### Accesibilidad

Objetivo: WCAG 2.2 AA (RNF-10). Se verifica con axe-core en Playwright en cada pantalla y con revisión manual con teclado y lector de pantalla en los flujos críticos.

- **Foco visible.** Anillo de 2 px de `--color-focus` con 2 px de separación sobre el elemento (`:focus-visible`), contraste ≥ 3:1 contra el fondo adyacente (4,99 en claro / 7,94 en oscuro sobre `bg`). Nunca `outline: none` sin sustituto. El foco no queda oculto bajo barras fijas (WCAG 2.4.11): barras y hojas dejan `scroll-padding` suficiente.
- **Teclado.** Todo se hace con teclado, en orden lógico y sin trampas. Atajos opcionales y desactivables: ninguno de una sola tecla (2.1.4). Hojas y diálogos atrapan el foco, se cierran con Esc y devuelven el foco al elemento que los abrió. Se incluye un enlace «Saltar al contenido». Las tablas de importes usan `<table>` real con `<th scope>` en escritorio; en móvil la tarjeta apilada mantiene una lista con etiquetas visibles.
- **Objetivos táctiles.** ≥ 44 × 44 px (supera el mínimo de 24 px de WCAG 2.5.8) con 8 px de separación; los gestos complejos tienen alternativa de un solo toque (2.5.1), y el micrófono se usa con «pulsar para empezar y parar», sin gesto de mantener (Bloque 9).
- **Lectores de pantalla en el chat.** La lista de mensajes es una región `role="log"` con `aria-live="polite"` y `aria-relevant="additions"`; el streaming no se anuncia token a token: se anuncia «El asistente está respondiendo» y, al terminar, el mensaje completo (una vez, con `aria-busy` durante el flujo). Las tarjetas de acción pendiente se anuncian como un grupo con nombre («Acción pendiente: Crear presupuesto para Ana Gil») y, al aparecer, el foco no se roba: el aviso `aria-live` dice «Hay una acción pendiente de confirmar» y «Confirmar» es alcanzable con Tab. Cuando se confirma, se anuncia el resultado. Los errores usan `role="alert"`. Cada cita `[1]` es un enlace con nombre completo («Factura F-2026-0007 de Construcciones Ruiz»).
- **Estados y color.** Ningún estado se transmite solo con color: chips con icono y texto, borrador/emitida con borde y candado, campos con error con icono y mensaje enlazado por `aria-describedby`, y el foco de `aria-invalid` en el primer campo erróneo al enviar.
- **Formularios.** Etiquetas visibles y asociadas, `autocomplete` correcto (nombre, email, dirección), `inputmode` según el dato, ayudas con `aria-describedby`. No se pide volver a introducir lo ya dado (3.3.7). La confirmación de emitir es un paso redundante a propósito, y se puede revisar antes de enviar (3.3.4).
- **Movimiento.** Con `prefers-reduced-motion: reduce` se eliminan pulsos, desplazamientos y animaciones de aparición del chat; quedan cambios de estado instantáneos o un fundido de ≤ 100 ms. Nada parpadea más de 3 veces por segundo.
- **Modo claro y oscuro.** Sigue la preferencia del sistema (`prefers-color-scheme`) con interruptor manual en Ajustes (`data-theme`); los dos modos cumplen la misma tabla de contrastes. El PDF de facturas y presupuestos es siempre claro.
- **Zoom y texto.** Usable al 200 % y con reflujo a 320 px sin desplazamiento horizontal (salvo tablas del listado, que se transforman en tarjetas). Se respeta el tamaño de fuente del sistema.
- **Idioma.** `<html lang="es">`; los textos en otro idioma, si aparecen (nombres de concepto), no se marcan, salvo cambios de idioma largos.
- **Tiempos.** Ningún aviso importante desaparece solo; los avisos de éxito en `role="status"` pueden retirarse a los 6 s pero quedan en el historial de la pantalla.

### Preguntas para arquitecto-python

Cosas que estas pantallas necesitan y que el plan no recoge de forma explícita. No cambian requisitos; hay que confirmarlas antes de cerrar el contrato de la API.

Revisadas el 25/12/2026 contra `docs/api/openapi.json` y el código: seguían abiertas la 7, la 8, la 10 y la 14. La fase 1 del Bloque 10 (27/12/2026) decidió la 7, la 8 y la 14; queda la 10. Las demás conservan el texto original de la pregunta y dicen cómo quedaron.

1. **Origen del precio por línea (RN-06).** Cada línea de presupuesto debería devolver `price_source` con `kind` (`catalog` / `history_median` / `similar_quote` / `manual` / `none`), `sample_count`, `min`, `max` y la referencia al documento (`document_id`). Sin esto no se puede pintar «mediana de 12 facturas, rango 38-52 €».
   - **Resuelto** (Bloque 7): `PriceSourceOut` en cada línea del presupuesto (ADR-023, ADR-034).
2. **PendingAction.** Campos pedidos: `title` y `summary` en español llano generados en el servidor, `effect` (`creates_draft` / `issues` / `registers_payment` / …), `is_fiscal` (para el botón `fiscal`), `status`, `expires_at` si caduca, y resultado con enlace al documento. ¿Caduca una acción pendiente? ¿Qué pasa si el usuario edita el borrador antes de confirmar?
   - **Resuelto** (Bloques 6 a 8): `PendingActionOut`, con `expires_at`; caduca a los 30 minutos como mucho (ADR-018).
3. **Confianza y posición en la extracción (RF-IN-04/06).** Para resaltar un campo en el PDF, cada campo necesita `confidence`, `page` y `bbox`; y la API debe servir el PDF original de la cuenta con la sesión (sin URL pública).
   - **Resuelto** (Bloque 4): `FieldOut` lleva la confianza y `FieldLocationOut`, la página y la posición; el PDF sale de `GET /api/documents/{id}/file`, con sesión.
4. **Resumen de facturación del presupuesto (RF-FA-11).** Un endpoint (o campo) con `quoted_base`, `invoiced_base`, `pending_base`, `difference`, la lista de facturas con su fase, y el reparto de material (`material_share_pct`) para el aviso del 35 %/40 % (RN-F-13).
   - **Resuelto** (Bloque 8): `GET /api/quotes/{id}/billing`, y `material_share_pct` en los totales.
5. **Previsualización de emisión.** Un cálculo sin efecto (`dry-run`) que devuelva el número que se asignaría (aunque se confirme en la emisión real, que puede cambiar si otro borrador se emite antes), totales, fecha de expedición, vencimiento y lista de datos obligatorios que faltan (RN-F-06). La hoja de confirmación se apoya en eso. ¿Se puede editar la fecha de expedición (RN-F-04)?
   - **Resuelto** (Bloque 8): `GET /api/invoices/{id}/issue-summary`; pantalla y fecha, en [`08-diseno-facturas.md`](./08-diseno-facturas.md).
6. **Vencimientos y vencidas (RF-FA-14).** Campo `due_date`, `days_overdue`, importe pendiente y un filtro «vencidas» en el listado; el texto del mensaje de reclamación, ¿lo genera el servidor (plantilla i18n) o el cliente?
   - **Resuelto** (Bloque 8): `due_date`, `days_overdue` y filtro en el listado; el texto de la reclamación lo genera el servidor (`domain/billing/claim.py`).
7. **Consumo de IA (RF-UC-01).** `used`, `limit`, `period_end` y la unidad de medida visible al usuario (consultas, tokens o euros: el plan no lo dice). Propuesta de umbrales visibles: aviso al 80 % y bloqueo al 100 %, a confirmar. ¿Se ve el consumo en el chat o solo en Ajustes?
   - **Decidido** (Bloque 10, D5): en Ajustes, porcentaje, fecha de renovación y, en pequeño, los tokens, con `GET /api/usage` (fase 2). El chat sigue avisando al 80 %.
8. **Aceptación del aviso de IA (RNF-01).** Guardar `ai_notice_accepted_at` y la versión del texto por usuario para no repetir el aviso y poder demostrarlo.
   - **Decidido** (Bloque 10): versión y fecha por usuario; si el texto cambia de versión, vuelve a salir (fase 2, `docs/11` §4.1).
9. **Marca de demostración (RN-F-09).** `is_demo` en cuenta y documento, para pintar la banda en la app y la marca diagonal en el PDF (la dibuja ReportLab, no el cliente).
   - **Resuelto:** `tenants.kind` (`standard`, `demo`) con `parent_tenant_id`; las facturas de un espacio `demo` llevan la marca de RN-F-09 (§4.5 del plan).
10. **Estado de Verifactu en la factura (RF-VF-04).** `verifactu_status` (`pending` / `sent` / `accepted` / `rejected` / `error`), motivo y si es reintentable, más el QR en el PDF. La pantalla de factura lo mostrará junto al chip de estado.
    - **Abierto:** Bloque 12.
11. **Voz.** El endpoint de transcripción, ¿devuelve texto con idioma y confianza? La interfaz muestra la transcripción editable (RF-VO-02); no pide más.
    - **Resuelto** (propuesta 03 del Bloque 9, D4 y D9): la subida responde 202 con un id y la SPA pregunta hasta tener el texto; sin idioma, porque solo hay español, y sin confianza. Detalle en [`09-diseno-voz.md`](./09-diseno-voz.md).
12. **Historial del chat.** ¿Se conservan las conversaciones entre sesiones? Si sí, ¿cuánto tiempo y se pueden borrar? Afecta a la pantalla del chat y a la privacidad (RN-11, RGPD).
    - **Resuelto** (Bloque 6): se guardan 90 días con RLS y las borra una tarea del worker (P-15 de `docs/03`). Se listan, se reabren y se borran en `/conversaciones` (Bloque 10, fase 15; `docs/11` §13.1).
13. **Listado de facturas.** Paginación por cursor, filtros (estado fiscal, estado de cobro, cliente, periodo, vencidas) y totales del filtro calculados por el servidor.
    - **Resuelto** (Bloque 8): `next_cursor`, filtros y `counts` en `GET /api/invoices`.
14. **Solo lectura (RN-12).** Un campo de cuenta con `access_mode` (`full` / `read_only`) y `read_only_until` para mostrar la fecha límite de exportación en el aviso.
    - **Decidido** (Bloque 10): `access` en la sesión, con modo, motivo y fecha límite (`docs/11` §2; fases 8 y 10).

---

## Definición de Terminado

Una tarea está terminada cuando cumple todo esto:

- [ ] Pruebas con marcador de requisito (o `infra("motivo")` si no tienen requisito propio; Borja, 30/11/2026) y en verde.
- [ ] ruff, mypy `--strict` e import-linter en verde.
- [ ] Sin literales de UI fuera de i18n.
- [ ] ADR creado o actualizado si hubo decisión estructural.
- [ ] Contrato OpenAPI actualizado.
- [ ] Acceso a datos siempre con contexto de cuenta.
- [ ] Sin datos personales en logs.

### Condiciones del flujo por PR

Cada fase de un bloque se entrega en su propia rama y en su propio PR (plan maestro, §7). Antes de integrarlo:

- [ ] CI de GitHub en verde.
- [ ] Comprobaciones de seguridad en verde, sin hallazgos altos ni críticos: `pip-audit`, `npm audit`, bandit, Semgrep, gitleaks y Trivy.
- [ ] Revisión de `revisor-codigo` hecha.
- [ ] `HANDOFF.md` al día.

Lo que no corre en CI (evaluaciones con `pytest -m llm`, pruebas en móviles reales) se ejecuta aparte y su resultado se anota en la descripción del PR. No se integra un PR con comprobaciones fallidas o pendientes; una excepción justificada se documenta y se aprueba de forma explícita.

El Bloque 0 solo aporta documentación y todavía no hay CI: sus comprobaciones se hacen en local y se integra con el visto bueno del dueño del proyecto. Desde el Bloque 1 las comprobaciones de CI son obligatorias en todos los PR.
