# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo.

## Estado y objetivo actual

- **Bloques 0 a 4 y PR de limpieza:** cerrados e integrados en `main`.
  - Bloque 4: PR #8 (`e4b32c0`, 30/11/2026).
  - PR de limpieza: PR #9 (`3bcde5c`, 01/12/2026). La prueba en el navegador de las cookies `__Host-` y F-02 la superó Borja el 01/12/2026.
  - El detalle de los bloques anteriores está en git, en los ADR y en Engram.
- **Excepciones aprobadas, abiertas:**
  - Prueba del Bloque 1 con un móvil real.
  - Evaluación con Claude real del Bloque 4 (fase 6), aplazada por presupuesto hasta que avise Borja.
  - Las dos están en `docs/pendientes.md` y hay que hacerlas antes de la 1.0.0.
- **`main`:** protegida desde el 17/11/2026: check `ci` obligatorio, rama al día, conversaciones resueltas, también para administradores y sin force push.
- **Demo de portafolio sin despliegue hasta el Bloque 12** (Borja, 17/11/2026; plan maestro §1.5, ADR-014): todo se construye y se prueba en local. La 1.0.0 es la demo que supera la Parte II, y publicarla no abre el registro mientras quede algún pendiente legal (RN-13).
- **Trabajo en curso: Bloque 5, búsqueda híbrida (RAG).** Rama `bloque-05-busqueda`, desde el 01/12/2026.
  - Alcance: plan maestro, «Bloque 5»; ADR-007 (se cierra en este bloque); `docs/04-evaluacion-ia.md` §4.3; huecos 6 y 7 de `docs/04` §9.
  - Criterio de terminado: recall@5 ≥ 0,85 en el dataset y reindexado completo de la demo en menos de 2 min en el servidor de referencia. **Excepción aprobada por Borja (02/12/2026):** la búsqueda sola queda en 0,793 con jina y el umbral de 0,85 se exige de extremo a extremo en el Bloque 6 (ADR-007, «Cierre en el Bloque 5»).
  - No gasta API de pago: los embeddings son locales (fastembed, ONNX en CPU).

## Siguiente acción

Cierre del Bloque 5 (fase 4): todo hecho y verificado en local el 04/12/2026, sin commit. Falta:

1. Commit y push (visto bueno de Borja, 04/12/2026): `bedc189`.
2. CI en verde. En `bedc189` falló solo Trivy sobre la imagen: dos CVE altas de OpenSSL ya arregladas en Debian, que no entraban porque el CI reutiliza de su caché la capa de `apt-get upgrade`. Arreglo sin commit: `ARG DEBIAN_SECURITY_REFRESH` en `runtime-base` del Dockerfile, que se cambia de fecha para rehacer esa capa.
3. Sacar el PR #10 de borrador.
4. Después, el README reestructurado para reclutadores (04/12/2026), en su propia rama y su propio PR desde `main` (Borja, 04/12/2026). Está en la copia de trabajo, fuera del commit del bloque.

**Verificación del 04/12/2026:** ruff, format, mypy (src y pruebas), 15 contratos de import-linter, trazabilidad, `gen_synthetic.py --check`, `retrieval_dataset.py --check` y `embeddings_dockerfile.py --check`. Backend con PostgreSQL (la imagen del CI con sus roles): 3153 pruebas en verde, 14 saltadas (solo Linux o Tesseract) y cobertura de `domain/` del 100 %. Frontend: type-check, eslint, 166 pruebas de vitest y build.

**Revisiones de la fase 4, cerradas.** R5-01 a R5-12 corregidos. Pasada de `seguridad-ia` sobre R5-01: S5-10 a S5-13 corregidos (el hueco del NIF lo fija el dominio, el troceado usa la vista compatible, el filtro de importe solo tras una cifra y el log tapa los NIF con separadores). Dos pruebas que seguían con la firma anterior se adaptaron el 04/12/2026 (Engram `bloque-5/revision-seguridad-r501`).

**Fase 4 hecha hasta ahora (02/12/2026, sin commit).**

- **jina en la imagen** (`EMBEDDINGS_MODEL_KEY` por defecto), **worker y tools a 2 GiB**, imagen de 1,68 GB.
- **Memoria del worker:** fragmentos de uno en uno y sin la arena de onnxruntime. Tras indexar retiene 872 MiB, antes 1.436, y el reindexado de la demo tarda 22-32 s, antes 82-121 s.
- **Revisión de seguridad** (Engram `bloque-5/revision-seguridad`), sin bloqueantes:
  - S5-02 arreglado: NIF con signo entre espacios y guiones tipográficos;
  - S5-01 arreglado: tope de 2 reencolados de tareas atascadas, con su contador en el esquema `procrastinate` (migración 0016, aprobado por Borja);
  - S5-03, S5-05, S5-06, S5-08 y S5-09 arreglados;
  - S5-04 y S5-07, en pendientes del Bloque 6.
- **Revisión de código** (Engram `bloque-5/revision-codigo`), sin bloqueantes; corregida (ver arriba).

**Fase 3 cerrada (02/12/2026).**

- Medida final a ciegas, recall@5 en híbrida: jina 0,793, MiniLM 0,732 y potion 0,715. Ninguno llega a 0,85.
- Borja decidió pasar el 0,85 al Bloque 6, de extremo a extremo, y jina como modelo.
- ADR-007 está cerrado. Engram: `bloque-5/medicion-final` y `bloque-5/cierre-decisiones`.

**Fase 2.3 hecha (02/12/2026).**

- Pruebas LLM08: fragmentos sin NIF, logs sin datos, la cuenta fuera de la consulta y `tests/integration/search/test_llm08_busqueda.py`.
- Guarda de ADR-017 ampliada a las escrituras con SQL de texto.
- Contrato de import-linter: `pgvector` solo en `infrastructure.persistence`.
- Semgrep sin hallazgos: `_DETAILS` se escribe como un literal entero.
- Corregidos:
  - el troceado dejaba en el índice algunos NIF con separadores;
  - si el vector de la consulta no tiene la dimensión del modelo, la búsqueda sigue solo por texto.
- Seudonimización: los NIF con separadores que se escapaban ya se tapan (un patrón por forma, de 1 a 4 espacios y solapes juntos; desde R5-01, en `printed_tax_id_spans` de `domain/customers/tax_id.py`), con `tests/security/test_llm02_nif_con_separadores.py`. Lo encontró `qa-testing` y Borja aprobó arreglarlo en este PR. Sigue sin taparse, como ya decidía S4-14, un grupo de cuatro cifras que parece un año.
- PR #10 abierto en borrador el 02/12/2026; el CI de `80fad66` sale entero en verde.
- Precisiones aprobadas por Borja el 02/12/2026: ADR-001 admite transacciones cortas en las tareas lentas del worker y en las órdenes de administración, y ADR-017 dice que fuera de su repositorio nadie escribe en las tablas del histórico.

**Fases 2.1 y 2.2 hechas (02/12/2026; las fases 2.1 a 2.3 van en un solo commit).** Detalle en Engram: `bloque-5/persistencia-chunks`, `bloque-5/ia-fase-2-1`, `bloque-5/ia-fase-2-2` y `bloque-5/plataforma-modelos`.

- Migración 0015: `chunks` y `chunk_embeddings`.
- Puertos, troceado, RRF, `FakeEmbeddings` y `LocalEmbeddings`, con `pinned_models.toml`.
- `HybridPostgresSearch`, la cola «indexado», la orden `kapataz-admin reindex --account-id` y `seed_demo` indexado.
- Una etapa del Dockerfile por modelo (`deploy/embeddings_dockerfile.py`), el modo sin red, `ORT_DISABLE_TELEMETRY` y `deploy/measure-reindex.sh`.
- Documentación al día: `docs/02`, ADR-007 («Implementación, fase 2»), `docs/04` §4.3 y `docs/operacion/despliegue.md` §12.
- Los tres modelos candidatos están en local, en `models/embeddings/` (ignorado por git, huellas comprobadas).
- Decisiones de Borja del 02/12/2026: límite de la api en 1536m, y en la fase 3 se descarta el modelo que no quepa en la memoria de la api.

**Fase 2.0 hecha (01/12/2026, commit `30b1515`).** El asunto del trabajo (`subject`, hasta 200 caracteres) está en la extracción, en el histórico (migración 0014), en la API, en el prompt de extracción (versión 2), en la verdad de referencia (esquema 1.2.0, PDF sin cambios) y en la pantalla de revisión. ADR-017, ADR-020, ADR-007, `docs/02`, `docs/04` y `docs/05` están al día. Verificado: ruff, format, mypy (src, strict y pruebas), 12 contratos, trazabilidad, `gen_synthetic.py --check` y 2438 pruebas del backend sin PostgreSQL (2745 con PostgreSQL, según `arquitecto-python`); en el frontend, type-check, eslint, Prettier de los ficheros tocados, 166 pruebas de vitest y build. RF-IN-03 incluye ya «asunto u obra si consta» en el plan y en `docs/01` (Borja, 01/12/2026).

**Fase 1 hecha (01/12/2026).** `ingeniero-ia` hizo la propuesta; el detalle está en Engram, `bloque-5/busqueda`. Borja aprobó ese día las diez recomendaciones (Engram `bloque-5/decisiones-fase-1`):

1. Añadir `subject` a la extracción y al histórico. Toca ADR-017, ADR-020 y el prompt de extracción.
2. recall@5 capado, |rel ∩ top5| / min(|rel|, 5). También se anota el no capado.
3. El embedding de la consulta se calcula en la api: modelo pequeño, 1 hilo, carga perezosa y, si falla, búsqueda solo por texto.
4. Modelos a medir: MiniLM-L12 multilingüe, jina-v2-base-es y potion-multilingual-128M. mpnet, solo si ninguno llega.
5. Dos tablas, `chunks` y `chunk_embeddings`, con un vector sin dimensión fija y el modelo en cada fila.
6. Búsqueda exacta, sin HNSW. Se revisa con más de 20.000 fragmentos por cuenta o con p95 > 200 ms.
7. Solo se indexa el histórico importado. Las facturas y presupuestos de la app, en los Bloques 7 y 8.
8. 5 resultados, MRR@5 y RRF con k = 60. 60 consultas: 20 de desarrollo y 40 de prueba.
9. Reindexado medido en el portátil con los límites del worker, provisional. Solo `--account-id`.
10. El arnés de evaluación es manual y va fuera del CI.

**Orden de la fase 2** (como mucho, 2 agentes a la vez):

- **2.0:** `arquitecto-python` (dominio, columna del histórico, migración, ADR-017, ADR-007 y `docs/04` §4.3), después `ingeniero-ia` (prompt y esquema de salida), `qa-testing` (verdades de ADR-020) y `arquitecto-vue` (pantalla de revisión).
- **2.1:** migración de `chunks` (`arquitecto-python`), a la vez que puertos, `FakeEmbeddings`, troceado, RRF, `LocalEmbeddings` y el fichero de fijado (`ingeniero-ia`).
- **2.2:** `HybridPostgresSearch`, la tarea de indexado y los cambios en aprobar, excluir y `seed_demo` (`ingeniero-ia`), a la vez que la etapa `models` del Dockerfile, el modo sin red, el job `ocr-test` y la orden de reindexado (`plataforma-entrega`).
- **2.3:** pruebas de ADR-007, `test_llm08_*` y LLM03 (`qa-testing`), y contratos de import-linter.
- **Fase 3:** `evals/retrieval/` y `tools/measure_retrieval.py`; después, la medición.
- **Fase 4:** cerrar ADR-007, revisiones y PR.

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
