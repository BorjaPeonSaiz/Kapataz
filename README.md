# Kapataz

**Asistente con IA para autónomos de oficio** (electricistas, fontaneros, albañiles, pintores…), disponible como servicio web multiusuario y PWA. Permite consultar sus propios datos, preparar presupuestos y facturas, y hacerlo por voz o por texto, apoyándose en el histórico del profesional.

Proyecto de portafolio de **KodigoLab**, de Borja Peón Saiz. Fullstack: Python 3.12 + FastAPI + PostgreSQL/pgvector en el backend, Vue 3 + TypeScript en el frontend y la API de Claude como motor de IA.

> **Estado (31/12/2026):** se usa en local, con datos de ejemplo, y no está desplegado: no hay demo en línea. Sin una clave de la API de Claude, la IA es simulada. Integrados en `main` los Bloques 0 a 9b y la parte del Bloque 10 que hace falta para enseñarlo. Quedan el pago con Stripe, el envío a la AEAT, el despliegue y las medidas con Claude real, que son de pago. Detalle en [Estado del proyecto](#estado-del-proyecto).

## Contenido

- [Qué problema resuelve](#qué-problema-resuelve)
- [Cómo es](#cómo-es)
- [Qué demuestra técnicamente](#qué-demuestra-técnicamente)
- [Estado del proyecto](#estado-del-proyecto)
- [Stack](#stack)
- [Arquitectura](#arquitectura)
- [Cómo se ha construido](#cómo-se-ha-construido)
- [Arrancarlo en local](#arrancarlo-en-local)
- [Documentación](#documentación)

---

## Qué problema resuelve

Un autónomo de oficio hace presupuestos y facturas por la noche, en el móvil o con plantillas de Word, y no tiene a mano sus propios datos: cuánto cobra habitualmente por un punto de luz, cuánto le facturó a un cliente el año pasado, qué le presupuestó a alguien en una obra parecida. Tiene esa información en PDF dispersos.

Kapataz es un asistente en el portátil y en el móvil al que se le habla como a un ayudante:

- *«¿Cuánto le he facturado a Construcciones Ruiz este año?»*
- *«¿Qué suelo cobrar por cambiar un cuadro eléctrico?»*
- *«Hazme un presupuesto para Marta López: tres puntos de luz y un enchufe en la cocina, como el que hice en la calle Alta.»*
- *«Convierte el presupuesto 2026-0014 en factura.»*
- *«¿Qué facturas tengo pendientes de cobro?»*

Alcance de la versión 1 ([plan maestro](docs/00-plan-maestro.md), §1.3): importar PDF históricos con extracción por IA y revisión manual; consultas en lenguaje natural con las cifras calculadas por código y citando las fuentes; presupuestos y facturas legales (series, numeración correlativa, rectificativas, facturación por fases, VERI\*FACTU); dictado por voz; registro con email y contraseña; suscripción mensual; zona de superadministración, y una demo con dos profesionales ficticios.

## Cómo es

Capturas de la aplicación con los datos de ejemplo, todos inventados. No usan la IA: el vídeo con Claude real llegará al final del proyecto.

**Revisar un documento importado.** El código rehace las cuentas del PDF y avisa de lo que no cuadra; nada entra en el histórico sin que el profesional lo apruebe.

![Revisión de una factura importada: el PDF original a la izquierda y, a la derecha, los datos extraídos con el aviso de que la base no coincide con la suma de las líneas](docs/capturas/revision-documento.png)

**Un presupuesto, con el origen de cada precio, y las facturas, con lo que queda por cobrar.**

| Presupuesto | Facturas |
|---|---|
| ![Presupuesto enviado con cuatro líneas; cada una dice que su precio sale del catálogo](docs/capturas/presupuesto.png) | ![Listado de facturas con las vencidas, las cobradas y lo que queda por cobrar de cada una](docs/capturas/facturas.png) |

**En el móvil**, como PWA instalable.

| Presupuestos | Factura | Compras |
|---|---|---|
| ![Listado de presupuestos en el móvil, con sus filtros por estado](docs/capturas/movil-presupuestos.png) | ![Factura vencida en el móvil, con los botones para apuntar un cobro y reclamar](docs/capturas/movil-factura.png) | ![Compras a proveedores en el móvil, con el total de las facturas del periodo](docs/capturas/movil-compras.png) |

## Qué demuestra técnicamente

- **IA aplicada con control humano.** Ya construido: clasificación y extracción estructurada de documentos con Claude, con validación aritmética por código y revisión manual, y un asistente de chat con streaming (SSE) que responde consultas de lectura: total facturado, ranking de clientes, facturas, búsqueda de trabajos parecidos, total comprado y precio de coste de un material. Es un bucle de agente propio sobre la Messages API, sin LangChain (ADR-006), con una lista blanca de herramientas por turno. El LLM nunca calcula importes: el servidor calcula las cifras, el modelo escribe marcadores que el servidor sustituye y una comprobación posterior verifica el resultado (ADR-009). Cada respuesta muestra sus fuentes y cómo se ha calculado. Las herramientas de escritura solo producen una propuesta (`PendingAction`, firmada, con caducidad) que el usuario confirma o descarta en la interfaz (ADR-018). Ya funcionan cuatro: el agente propone un presupuesto, con los precios que calcula el servidor a partir del histórico y del catálogo, una factura, una rectificativa o un cobro, y solo «Confirmar» los guarda. El chat tiene límites de uso por cuenta y un tope global de consumo, y se puede dictar: el texto transcrito cae en la caja del chat para revisarlo y nunca se envía solo.
- **Privacidad ante el proveedor de IA.** A Claude solo llega texto seudonimizado: diccionario de la cuenta, patrones (NIF, IBAN, email, teléfono) y Presidio con spaCy. Claude ve `[CLIENTE_1]`, no el nombre, y los datos reales se restituyen en el servidor (ADR-030). Lo mismo vale para el chat: la pregunta del usuario y los resultados de las herramientas se seudonimizan antes de llegar al modelo. Nunca sale un PDF, una imagen ni un audio: la lectura de PDF, el OCR (Tesseract), los embeddings y la transcripción de voz (faster-whisper) corren en nuestro servidor. El audio solo espera en memoria (tmpfs), se borra al transcribirlo, y lo transcribe un contenedor aparte, sin salida a internet, sin los secretos de la aplicación y con un rol de base de datos propio que no ve el resto de los datos de las cuentas.
- **Defensa frente a inyección de instrucciones.** El contenido de un documento importado es dato, nunca instrucción (ADR-019). El dataset incluye PDF trampa con instrucciones inyectadas por cuatro técnicas distintas para comprobarlo. En el chat, los datos que devuelven las herramientas van marcados como dato, un documento sospechoso restringe las herramientas durante toda la conversación y ninguna escritura se ejecuta sin confirmación en la interfaz. La comprobación con el modelo real está aplazada (ver [Estado del proyecto](#estado-del-proyecto)).
- **RAG híbrido local.** Búsqueda de texto de PostgreSQL en español más vectores con pgvector, fusionados con RRF; embeddings con un modelo abierto multilingüe en CPU (fastembed, ONNX), sin otro proveedor que trate datos (ADR-007). Evaluado con recall@5 y MRR sobre 100 consultas de referencia, 40 de ellas de prueba escritas a ciegas.
- **Dominio fiscal riguroso.** Arquitectura hexagonal ligera con fronteras comprobadas por import-linter en el CI (ADR-001). Dinero en `Decimal`, nunca `float`. Numeración correlativa sin huecos con bloqueo de fila, factura inmutable una vez emitida (trigger en la base de datos) y registros de facturación encadenados según los esquemas de la AEAT.
- **Multitenencia y acceso seguros.** `tenant_id` en toda tabla de negocio y Row Level Security de PostgreSQL: el aislamiento entre cuentas no depende solo del código (ADR-024). La aplicación usa un rol sin `BYPASSRLS` y sin propiedad de tablas. Sesiones en el servidor que se pueden cerrar a distancia, segundo factor (TOTP) con códigos de recuperación, y límite de intentos por email y por IP (ADR-025).
- **Seguridad y calidad automatizadas.** Cada PR pasa ruff, mypy `--strict`, import-linter, bandit, pip-audit, npm audit, Semgrep, gitleaks y Trivy, con pruebas sobre PostgreSQL real. Pruebas de propiedades (hypothesis), de mutación (mutmut), de contrato de la API (schemathesis), de concurrencia y de aislamiento entre cuentas, y recorridos en el navegador con Playwright. El CI usa un LLM falso determinista: sin clave, sin coste y reproducible (ADR-008).
- **Trazabilidad.** Toda prueba lleva el marcador del requisito que cubre, y `tools/traceability.py` lo comprueba contra la especificación. Las decisiones estructurales están en [39 ADR](docs/adr/).
- **Datos sintéticos deterministas.** Un generador propio con semilla produce 156 PDF realistas (cinco maquetaciones, escaneados, errores sembrados y trampas) con su verdad de referencia en JSON ([cómo son](docs/datos-sinteticos.md)). En el repositorio no hay ningún dato real.

## Estado del proyecto

El proyecto avanza en 14 bloques (0 a 12, más el 9b, añadido después). Cada fase de un bloque va en su rama y su PR contra `main` (hasta el Bloque 9, un PR por bloque), y solo se integra con el CI, las comprobaciones de seguridad y la revisión en verde. `main` está protegida.

| Bloque | Contenido | Estado |
|---|---|---|
| 0 | Fundaciones y documentación: especificación, arquitectura, modelo de amenazas, metodología de evaluación de IA y 33 ADR | Integrado |
| 1 | Esqueleto ejecutable: registro e inicio de sesión, chat por SSE con LLM falso, PWA mínima, Docker, CI y protección de `main` | Integrado (queda la prueba con un móvil real) |
| 2 | Dominio y persistencia: cálculo de importes, emisión con numeración sin huecos, inmutabilidad, RLS | Integrado |
| 3 | Datos sintéticos y carga de la demo | Integrado |
| 4 | Ingesta de documentos: lectura de PDF y OCR, seudonimización, clasificación y extracción con Claude, validación aritmética, cola de tareas y pantalla de revisión | Integrado (la evaluación con Claude real está aplazada por presupuesto, antes de la 1.0.0) |
| 5 | Búsqueda híbrida (RAG): troceado, embeddings locales, búsqueda de texto y vectorial con RRF, evaluación de la recuperación | Integrado (el umbral de recall@5 se exige de extremo a extremo en el Bloque 6) |
| 6 | Agente y consultas de lectura (total facturado, ranking de clientes, facturas, trabajos parecidos), cifras calculadas por el servidor, seudonimización y defensa frente a inyección en el chat, `PendingAction` sin escrituras, límites de uso y chat con streaming | Integrado (las evaluaciones con Claude real, de coste, latencia y recall de extremo a extremo, están aplazadas por presupuesto, antes de la 1.0.0) |
| 7 | Presupuestos: estados, versiones y numeración por cuenta, propuesta de precios desde el histórico con su origen a la vista, catálogo de conceptos, PDF y compartir, propuesta del agente en el chat con confirmación, registro de eventos | Integrado (quedan el menú de compartir en un móvil real y la propuesta del agente con Claude real, antes de la 1.0.0) |
| 8 | Facturas: «Mis datos», emisión con número correlativo y registro encadenado, facturación de un presupuesto por fases, cobros, devoluciones y saldo común con las rectificativas, PDF y libro de facturas en Excel o CSV, propuestas del agente (factura, rectificativa y cobro) con confirmación | Integrado (el envío a la AEAT llega en el Bloque 12; quedan las propuestas del agente con Claude real, antes de la 1.0.0) |
| 9 | Voz: dictado en el chat con transcripción local (faster-whisper) en un contenedor aislado, audio solo en memoria, cola propia, límite diario de audio por cuenta y texto que se revisa antes de enviarlo | Integrado (quedan la medida con grabaciones reales, que fija el modelo, y la prueba en un móvil real, antes de la 1.0.0) |
| 9b | Fotos de documentos, que se enderezan, se convierten en PDF sin metadatos y se borran, y compras a proveedores: separadas de las ventas por el NIF, con confirmación rápida, aviso de posible duplicado, listado y consultas del agente (total comprado y precio de coste) | Integrado (quedan la medida con fotos reales, que fija el umbral de «Repite la foto», la prueba en un móvil real y las preguntas de compras con Claude real, antes de la 1.0.0) |
| 10 | Frontend completo, PWA y preparación de producción. Hecho: acceso con recuperación de contraseña, sesiones abiertas y segundo factor, superadministración por consola, demostración que se carga y se vacía desde la app, PWA que se instala y avisa de una versión nueva, estados de vacío, carga y error, y arranque local desde cero | En curso (quedan el pago con Stripe y los textos legales, las pantallas de superadministración, el asistente de primer arranque, los catálogos y la gestión de proveedores, la exportación de datos, el cierre de cuenta, la prueba de carga, las copias, la observabilidad y la prueba en móviles reales) |
| 11 | Pulido y documentación de portafolio | Pendiente |
| 12 | Módulo Verifactu y primer despliegue | Pendiente |

Algunas cifras:

- Recuento del 31/12/2026: 6705 pruebas del backend, con PostgreSQL real, 1222 de la SPA con Vitest y 26 recorridos de navegador con Playwright (13, en escritorio y con tamaño de móvil); cobertura de `domain/` del 99 %.
- Búsqueda del Bloque 5, medida a ciegas sobre 40 consultas de prueba: recall@5 de 0,793 con `jina-embeddings-v2-base-es`, el modelo elegido, con la búsqueda sola.
- Aplazado por presupuesto, antes de la 1.0.0 (excepción aprobada, [`docs/pendientes.md`](docs/pendientes.md)): las evaluaciones con Claude real. Son el recall@5 de extremo a extremo con la consulta reformulada por el agente (umbral de 0,85, sin medir), el coste medio por consulta, la latencia, el escenario de inyección con el modelo real y la evaluación de la extracción del Bloque 4. Los datasets y las herramientas de medida ya están (96 preguntas del agente y 40 consultas de recuperación escritas a ciegas), y el CI usa un LLM falso. Por eso este README no da cifras de coste ni de latencia: no se han medido.
- Aplazado, antes de la 1.0.0 (excepción aprobada): la medida de la voz con 40 frases de oficio grabadas, que da el error de cada modelo de Whisper y decide cuál se usa. La herramienta de medida ya está; mientras tanto, la imagen lleva `base`.
- Lectura de fotos, medida solo con fotos simuladas: el 77,9 % de los campos críticos bien leídos en los documentos propios (200 fotos; el 93,5 % en las que pasan el umbral de calidad) y el 75,7 % en los de proveedor (160 fotos). Falta repetirla con fotos reales.

Hasta el Bloque 12 no se despliega nada. La 1.0.0 será la demo que supere la verificación previa a la release ([plan de verificación](docs/plan-verificacion-kapataz.md)). Publicarla no abre el registro ni hace reales las facturas mientras quede algún pendiente legal (validación de un asesor fiscal, declaración responsable de Verifactu, revisión legal de las condiciones). Pendientes abiertos: [`docs/pendientes.md`](docs/pendientes.md).

## Stack

| Capa | Tecnología |
|---|---|
| Backend | Python 3.12, uv, FastAPI, Pydantic v2 |
| Persistencia | PostgreSQL 16, SQLAlchemy 2, Alembic, Row Level Security |
| Búsqueda | Búsqueda de texto de PostgreSQL + pgvector, fusión RRF; embeddings con fastembed (ONNX en CPU) |
| IA | API de Claude con el SDK oficial `anthropic` (`claude-opus-5-6`); bucle de agente propio con tool use |
| Privacidad | Presidio con spaCy `es_core_news_md` y patrones propios |
| Documentos | pdfplumber y Tesseract (entrada), ReportLab y XlsxWriter (salida) |
| Voz | faster-whisper en el servidor |
| Tareas en segundo plano | Cola en PostgreSQL con procrastinate y un proceso worker |
| Frontend | Vue 3, Vite, TypeScript, Tailwind CSS, Pinia, Vue Router, vue-i18n, pdf.js; cliente generado desde OpenAPI |
| Móvil | PWA instalable (`vite-plugin-pwa`); sin conexión, abre y lo dice, pero no guarda datos |
| Autenticación | Sesión en cookie `HttpOnly`, Argon2id, TOTP |
| Pagos | Pendiente: Stripe Checkout y Billing (tarjeta y PayPal) |
| Facturación legal | Registros encadenados según los esquemas de la AEAT. Pendiente: el envío VERI\*FACTU mediante un proveedor externo por API |
| Infraestructura | Docker Compose, logs JSON con structlog. Pendiente: el despliegue en un VPS de la UE |
| Calidad | ruff, mypy `--strict`, import-linter, pytest, hypothesis, mutmut, schemathesis, freezegun; vue-tsc, ESLint, Prettier, Vitest, Playwright. Pendiente: axe-core y k6 (carga) |
| Seguridad en CI | bandit, pip-audit, npm audit, Semgrep, gitleaks, Trivy, ShellCheck |
| CI | GitHub Actions con PostgreSQL real y LLM falso determinista |

Lo pendiente entra con el bloque que lo usa (ver [Estado del proyecto](#estado-del-proyecto)). El porqué de cada elección está en el [plan maestro](docs/00-plan-maestro.md), §2, y en [`docs/adr/`](docs/adr/).

## Arquitectura

Hexagonal ligera, en cuatro capas (ADR-001):

```text
api/  ──►  application/  ──►  domain/
 │              │                ▲
 └──────►  infrastructure/  ─────┘   (implementa los puertos del dominio y de la aplicación)
```

- **`domain/`**: entidades, objetos de valor, reglas de negocio y puertos. Python puro; el tiempo entra por `Clock`.
- **`application/`**: casos de uso y orquestador del agente.
- **`infrastructure/`**: PostgreSQL, API de Claude, seudonimización, embeddings, PDF, OCR, voz, ficheros, email y cola, detrás de puertos con su versión falsa para las pruebas. De los pagos y del envío VERI\*FACTU, de momento, solo el puerto y su versión falsa.
- **`api/`**: routers FastAPI, contexto de cuenta, errores RFC 9457 y SSE para el chat.

En ejecución son cuatro contenedores: la api (FastAPI, que también sirve el build de Vue en el mismo origen), el worker, el de la voz (`kapataz-voz`, con Whisper) y PostgreSQL con pgvector. La base de datos y el contenedor de la voz están solo en una red interna sin salida a internet. Diagramas C4, modelo de datos y flujos en [`docs/02-arquitectura.md`](docs/02-arquitectura.md).

## Cómo se ha construido

El desarrollo se hace con Claude Code. Hasta mediados del Bloque 7, un hilo principal delegaba en diez agentes especializados (arquitectura Python y Vue, backend, IA, QA, plataforma, UI/UX, documentación, seguridad y revisión de código), hoy archivados salvo los dos que revisan ([`.claude/agents/`](.claude/agents/)). Al medir el gasto se vio que los que escriben código dedicaban el 19 % de sus tokens a ponerse al día y que el 63 % del tiempo solo trabajaba uno. Desde entonces desarrolla el hilo principal y los agentes se reservan para las revisiones, que necesitan una mirada independiente. En cada PR hay una revisión de seguridad (STRIDE, OWASP Top 10 y OWASP Top 10 para LLM) y una revisión de código; los agentes que las hacen son de solo lectura: registran hallazgos, no corrigen. Ninguna regla de negocio, requisito ni ADR aceptado cambia sin propuesta explícita y aprobación del autor. Método completo en el [plan maestro](docs/00-plan-maestro.md), §6 y §7.

## Arrancarlo en local

Requisitos: Docker Desktop (o Docker Engine con Compose v2) y, en Windows, Git Bash.

```sh
cp .env.local.example .env.local   # la primera vez; solo datos sintéticos
sh deploy/local-up.sh              # construye, migra y arranca; espera a los health checks
sh deploy/local-demo.sh            # crea una cuenta con datos de ejemplo y enseña cómo entrar
```

La app queda en `http://localhost:8000`. La primera vez descarga y construye las imágenes (unos 3,6 GB en disco, más la caché de Docker): tarda desde dos o tres minutos, según la conexión. Entra con el email y la contraseña que enseña el último paso y, en «Cuenta» («Más» en el móvil), pulsa «Demostración»: hay clientes, presupuestos, facturas y compras inventados. Sin una clave de la API de Claude, la IA es simulada: el chat contesta siempre lo mismo y los documentos que subas no se leen.

Para pararla y borrar sus datos, `docker compose --env-file .env.local -f docker-compose.yml -f docker-compose.local.yml --profile https down -v`; las imágenes se quedan, y `docker image rm kapataz:local` quita la de la app. Para probar desde un móvil por HTTPS en la red local, `sh deploy/local-up.sh --https <IP del portátil>`. Guía completa en [`docs/operacion/despliegue.md`](docs/operacion/despliegue.md) y [`docs/operacion/https-local.md`](docs/operacion/https-local.md).

Comprobaciones de calidad:

```sh
# Backend
cd backend
uv run pytest -m "not llm"
uv run ruff check
uv run mypy --strict src tools
uv run lint-imports
uv run python tools/traceability.py --check

# Frontend
cd frontend
npm run type-check && npm run lint && npm run test:unit && npm run build
# Con el build hecho y un PostgreSQL de pruebas (.claude/skills/kapataz-verificar, §4)
npm run test:e2e
```

Las evaluaciones con Claude real (`uv run pytest -m llm`) usan la API de pago y nunca corren en el CI.

## Documentación

La documentación vive en [`docs/`](docs/):

| Documento | Contenido |
|---|---|
| [`00-plan-maestro.md`](docs/00-plan-maestro.md) | Visión, alcance, stack, plan de construcción por bloques |
| [`01-especificacion.md`](docs/01-especificacion.md) | Requisitos funcionales y no funcionales, reglas de negocio y glosario |
| [`02-arquitectura.md`](docs/02-arquitectura.md) | Arquitectura, modelo de datos, flujos y Definición de Terminado |
| [`03-modelo-amenazas.md`](docs/03-modelo-amenazas.md) | Modelo de amenazas: STRIDE y OWASP Top 10 para LLM |
| [`04-evaluacion-ia.md`](docs/04-evaluacion-ia.md) | Evaluación de la IA: métricas, datasets y resultados |
| [`05`](docs/05-diseno-importacion.md) a [`11`](docs/11-diseno-cuenta-y-plataforma.md) | Diseño de cada función: importación, chat, presupuestos, facturas, voz, compras y cuenta |
| [`datos-sinteticos.md`](docs/datos-sinteticos.md) | El dataset sintético: qué hay, cómo se genera y cómo se carga la demo |
| [`adr/`](docs/adr/) | Las 39 decisiones de arquitectura |
| [`operacion/`](docs/operacion/) | Despliegue, HTTPS local, copias de seguridad |
