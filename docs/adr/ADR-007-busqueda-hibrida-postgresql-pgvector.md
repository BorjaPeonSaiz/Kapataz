# ADR-007 — Búsqueda híbrida con PostgreSQL y pgvector

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-01. Borja aprueba, en la fase 1 del Bloque 5, los ajustes de «Ajustes aprobados el 01/12/2026»: embedding de la consulta en la api, tablas `chunks` y `chunk_embeddings`, búsqueda exacta sin HNSW y alcance del índice. Sigue aceptado; se cierra con los resultados en la fase 4 del Bloque 5. 2026-12-02: «Implementación, fase 2» recoge cómo se ha construido, sin cambiar la decisión ni los ajustes.
- **Modificado:** 2026-12-02 (cierre). Borja aprueba que el Bloque 5 se cierre con una excepción al umbral recall@5 ≥ 0,85: la búsqueda sola queda medida y anotada, y el umbral se exige de extremo a extremo en el Bloque 6, con la consulta reformulada por el agente. Elige `jina-embeddings-v2-base-es` como modelo de producción, con el límite de memoria del worker y de `kapataz-tools` en 2 GiB. Ver «Cierre en el Bloque 5».
- **Modificado:** 2026-12-09. Medida del Bloque 6 (decisión D10): la api, con jina y spaCy cargados, no cabe en 1,5 GiB con margen y pasa a 2 GiB, como aprobó Borja el 04/12/2026 para ese caso (ver «Medida del Bloque 6»).
- **Modificado:** 2026-12-15. «Bloque 7» recoge cómo se indexan los presupuestos que emite la app (decisión D10 del bloque, aprobada por Borja el 10/12/2026). No cambia la decisión ni los ajustes.
- **Modificado:** 2026-12-16. «Bloque 8» recoge cómo se indexan las facturas que emite la app (propuesta 02, aprobada por Borja). No cambia la decisión ni los ajustes.
- **Modificado:** 2026-12-17. Fase 2.8a del Bloque 8: Borja decide que la obra presupuestada y facturada con la app sale dos veces, sin agrupar, y «Bloque 8» recoge cómo se ha programado (migración 0024). No cambia la decisión ni los ajustes.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-CO-03, RF-CO-04, RF-CO-06, RF-PR-02, RN-06, RN-08, RN-10, RNF-01, RNF-13
- **Se cierra en:** Bloque 5. Cerrado el 02/12/2026 (ver «Cierre en el Bloque 5»).

## Contexto

El agente busca trabajos parecidos (`buscar_trabajos_similares`, RF-CO-04) y propone presupuestos a partir de otros similares (RF-PR-02). Las consultas mezclan dos tipos de texto:

- Nombres propios y términos exactos: clientes, calles, «magnetotérmico», «diferencial».
- Descripciones libres que cambian de palabras: «baño completo», «cuadro eléctrico comunidad».

Una búsqueda solo por vectores falla con los nombres exactos; una solo por texto falla con las paráfrasis.

Restricciones:

- Anthropic no ofrece embeddings. Usar otro proveedor añadiría a alguien más que trata datos (RNF-01).
- Ninguna búsqueda cruza datos entre cuentas (RN-10, RNF-13).
- Solo cuentan los documentos revisados y aprobados; retirar uno lo saca de todo en la misma transacción (RN-08).

## Opciones consideradas

1. **Híbrida en PostgreSQL:** búsqueda de texto en español con `unaccent` más pgvector, fusionadas con RRF; embeddings con un modelo abierto multilingüe en nuestro servidor (fastembed, ONNX en CPU).
   - Ventajas: un solo almacén; RLS también protege los fragmentos; filtros por cuenta y metadatos en SQL; la retirada de un documento entra en la misma transacción; ningún proveedor nuevo.
   - Inconvenientes: los embeddings consumen CPU del servidor; la calidad del modelo abierto y la fusión hay que medirlas y ajustarlas.
2. **Solo vectores**
   - Ventajas: más sencilla; buena con paráfrasis.
   - Inconvenientes: falla con nombres propios y términos exactos.
3. **Solo búsqueda de texto**
   - Ventajas: sin embeddings ni CPU extra.
   - Inconvenientes: falla con sinónimos y descripciones distintas del mismo trabajo.
4. **Base de datos vectorial aparte y embeddings por API externa**
   - Ventajas: servicio especializado.
   - Inconvenientes: otro servicio que operar y copiar; aislamiento fuera de RLS; los textos salen hacia otro proveedor.

## Decisión

Opción 1.

- `SearchPort` → `HybridPostgresSearch` (texto + pgvector + RRF).
- `EmbeddingPort` → `LocalEmbeddings` (fastembed); `FakeEmbeddings` en CI (ADR-008).
- Tabla `chunks` con columnas `tsvector` y `vector`, con `tenant_id` y política RLS.
- Troceado por documento y por línea significativa, con metadatos: cliente, fecha, tipo e importe.
- Indexación incremental al aprobar un documento; la retirada lo elimina en la misma transacción.

El enfoque queda aceptado. El Bloque 5 completa este ADR con los resultados: modelo de embeddings elegido por evaluación, recall@5 y MRR, y tiempo de reindexado.

## Consecuencias

- **Positivas**
  - Precisión con nombres propios y con descripciones libres.
  - El aislamiento y la coherencia con RN-08 los da la base de datos.
  - Los textos no salen del servidor para indexarse.
- **Negativas y mitigación**
  - CPU compartida con OCR y Whisper → embeddings en el worker (ADR-026), indexación incremental.
  - Calidad del modelo abierto → se elige por evaluación en el Bloque 5, con umbral recall@5 ≥ 0,85. Desde el cierre, el umbral se exige de extremo a extremo en el Bloque 6 («Cierre en el Bloque 5»).
- **Qué haría reconsiderarla**
  - No alcanzar recall@5 ≥ 0,85 con ningún modelo abierto evaluado. Se dio con la búsqueda sola; desde el cierre, cuenta la medida de extremo a extremo del Bloque 6 («Cierre en el Bloque 5», «Qué la reconsideraría desde el cierre»).
  - Que el reindexado completo de la demo supere 2 min en el servidor de referencia.

## Verificación

- **import-linter:** `fastembed` solo se importa desde `kapataz.infrastructure.embeddings`, y `pgvector` solo desde `kapataz.infrastructure.persistence` (fase 2.3).
- `tests/integration/search/test_aislamiento_busqueda.py`: la cuenta A no recupera fragmentos de la B. `@pytest.mark.req("RN-10")`.
- `tests/integration/search/test_retirada_documento.py`: excluir un documento elimina sus fragmentos en la misma transacción. `@pytest.mark.req("RN-08")`.
- `tests/integration/search/test_busqueda_hibrida.py`: con `FakeEmbeddings` de vectores fijados por la prueba, la fusión RRF devuelve tanto el documento que solo encuentra la búsqueda de texto como el que solo encuentra la vectorial. `@pytest.mark.req("RF-CO-04")`.
- **Evaluación de recuperación** en el Bloque 5: recall@5 ≥ 0,85 y MRR sobre consultas de referencia; reindexado de la demo < 2 min. Hecha el 02/12/2026 sin llegar al umbral; el umbral pasa a la evaluación de extremo a extremo del Bloque 6 («Cierre en el Bloque 5»).

## Ajustes aprobados el 01/12/2026

Propuesta de `ingeniero-ia` en la fase 1 del Bloque 5; Borja aprobó las diez recomendaciones el 01/12/2026. Precisan la decisión sin cambiar el enfoque (opción 1). Las de la evaluación (recall@5 capado, MRR@5, RRF con k = 60, tamaño del dataset, candidatos y medida del reindexado) están en `docs/04-evaluacion-ia.md` §4.3. El estado sigue siendo «Aceptado»: el ADR se cierra en la fase 4 del Bloque 5, con el modelo elegido, recall@5, MRR y el tiempo de reindexado.

1. **Embedding de la consulta en la api** (decisión 3). El indexado sigue en el worker (ADR-026), pero la consulta se vectoriza en la api, en la misma petición: mandarla a la cola añadiría la espera del worker a cada búsqueda del agente. Para no competir con el resto de la api:
   - el modelo es pequeño (el tamaño cuenta al elegirlo, §4.3 de `docs/04`) y es el mismo con el que se indexó, porque los vectores solo se comparan dentro del mismo modelo;
   - corre con 1 hilo de ONNX;
   - se carga de forma perezosa, en la primera búsqueda, y no al arrancar;
   - si no carga o falla al calcular, la búsqueda sigue **solo por texto** y lo registra sin el texto de la consulta. Una búsqueda peor es mejor que ninguna, y la parte de texto es la que encuentra los nombres propios.
2. **Dos tablas: `chunks` y `chunk_embeddings`** (decisión 5). Sustituye a la tabla única `chunks` con columnas `tsvector` y `vector` de «Decisión».
   - `chunks`: el fragmento (texto, `tsvector` en español con `unaccent` y metadatos: cliente, fecha, tipo e importe), con `tenant_id`, RLS y el documento del que sale, que lo borra en cascada.
   - `chunk_embeddings`: el vector de un fragmento con un modelo, con `tenant_id` y RLS. La columna es `vector` **sin dimensión fija** y cada fila lleva el **modelo** que la calculó. Así cambiar de modelo es reindexar, no migrar; dos modelos pueden convivir mientras se mide; y la búsqueda filtra por el modelo en uso, que es lo que pide LLM08 (el modelo y su dimensión se guardan con el índice).
   - La migración es de la fase 2.1 del Bloque 5; `docs/02-arquitectura.md` §5.3 la describe.
3. **Búsqueda exacta, sin HNSW** (decisión 6). Con los filtros de cuenta y de modelo en SQL, cada búsqueda recorre solo los fragmentos de una cuenta, y a la escala de un autónomo eso es rápido y da el resultado exacto; un índice aproximado añadiría error de recuperación que habría que medir aparte y, con un vector sin dimensión fija, no se puede crear sobre la columna tal cual. **Se revisa** si una cuenta pasa de 20.000 fragmentos o si la búsqueda pasa de 200 ms en p95.
4. **Solo el histórico importado en el Bloque 5** (decisión 7). Se indexan los documentos aprobados del histórico (`historical_invoices` y `historical_quotes`, ADR-017), con su asunto (ADR-017, «Ajuste del Bloque 5»). Las facturas y los presupuestos que emite la app se indexan en los Bloques 7 y 8, que los construyen.

## Implementación, fase 2

Fases 2.1 y 2.2 del Bloque 5 (01 y 02/12/2026). Precisan cómo se cumplen la decisión y los ajustes; no cambian ninguno, salvo el matiz del punto 5 sobre el ajuste 2. El detalle está en `docs/02-arquitectura.md` (§4.2, §5.3 y §8, «Colas del worker») y en `docs/operacion/despliegue.md` §12. El modelo elegido, recall@5, MRR y el tiempo de reindexado siguen pendientes de la fase 4.

1. **Puertos.** `SearchPort.search(tenant_id, query)` y `EmbeddingPort` (`model`, `embed_documents` y `embed_query`) viven en `application/ports`. La cuenta es un argumento explícito, siempre la del usuario autenticado o la de la tarea, nunca un dato de la consulta (RN-10). El indexado escribe con `SearchIndexRepository` y encola con `IndexingQueue`, los dos en la unidad de trabajo.
2. **Búsqueda** (`HybridPostgresSearch`):
   - el vector de la consulta se calcula **fuera de la transacción**, para no tener una conexión ocupada mientras trabaja la CPU;
   - después, una transacción de solo lectura con la cuenta fijada: RLS más un filtro explícito por `tenant_id` en cada consulta;
   - **texto en «O»:** `plainto_tsquery('kapataz_es', …)` con sus `&` cambiados por `|`, ordenado por `ts_rank`. En «Y», una consulta de cuatro palabras dejaría fuera casi todo;
   - **vectores:** distancia coseno exacta, solo con los vectores del modelo en uso y de su dimensión (`model` y `vector_dims`, LLM08);
   - cada lista trae como mucho 3 fragmentos por documento y 100 en total; después, RRF con k = 60 agrupado por documento (`application/search/fusion.py`, con un desempate total y puntuación exacta con `Fraction`);
   - si el embedding de la consulta falla, o no hay modelo, la búsqueda sigue solo por texto y lo dice (`SearchMode.TEXT_ONLY`; ajuste 1).
3. **Troceado** (`application/search/chunking.py`, función pura): un fragmento por documento (tipo, asunto, cliente y conceptos, hasta 2.000 caracteres, con los conceptos al final para que un modelo que recorte pierda esos y no el asunto) y uno por línea significativa, hasta 50. En el texto no entran NIF (los impresos y cualquiera con forma de NIF se quitan) ni importes: el importe va como metadato (`amount`, la base aprobada). Los criterios se ajustan solo con las 20 consultas de desarrollo.
4. **Indexado** (`IndexHistoricalDocument`), en dos transacciones con el cálculo de los vectores en medio: lee el histórico; trocea y vectoriza sin transacción abierta; bloquea el histórico con `FOR SHARE` y sustituye sus fragmentos, o no escribe nada si ya no es el mismo histórico. La exclusión borra el histórico con el documento bloqueado `FOR UPDATE`, así que en ningún orden quedan fragmentos de un documento excluido (RN-08). Si el modelo falla, se indexa solo el texto.
   - **Cola «indexado»**, tarea `kapataz.index_document`: comparte el cerrojo de la cuenta con la ingesta (una tarea de cada cuenta a la vez, ADR-026), 1 reintento ante un fallo inesperado y como mucho 300 s.
   - `ApproveDocument` encola la tarea en su misma transacción, y la carga del espacio de demostración, por cada aprobado. «Indexación incremental al aprobar» es, por tanto, asíncrona: el documento entra en la búsqueda cuando el worker procesa la tarea. La retirada sí es en la misma transacción, por la cascada.
   - `seed_demo` indexa además en el momento (`ReindexAccount`), para dejar la demo lista.
   - El indexado «en el worker» del ajuste 1 se refiere al de cada aprobación. `kapataz-admin reindex` y `seed_demo` indexan desde `kapataz-tools`, que tiene los mismos límites de CPU y memoria que el worker.
5. **Reindexar** (`kapataz-admin reindex --account-id <uuid>`) sustituye los fragmentos de cada documento aprobado de la cuenta, y eso borra en cascada sus vectores **de cualquier modelo**. Por eso no conviven dos modelos indexados a la vez, y los candidatos de `docs/04-evaluacion-ia.md` §4.3 se miden uno detrás de otro, cada uno con su imagen y su reindexado. Matiza «dos modelos pueden convivir mientras se mide» del ajuste 2: la tabla lo permite (clave `(chunk_id, model)`), pero el reindexado no lo usa.
6. **Modelo en uso.** `EMBEDDINGS_MODEL` lo fija la imagen: el Dockerfile tiene una etapa por modelo, generada desde `infrastructure/embeddings/pinned_models.toml` (`deploy/embeddings_dockerfile.py`), y `EMBEDDINGS_MODEL_KEY` elige cuál lleva. Va en la configuración del despliegue y no en `platform_settings`, porque cambiarlo obliga a reindexar. Vacío significa sin embeddings: la búsqueda va solo por texto y el indexado guarda solo el texto. El identificador que se guarda con cada vector es `<nombre>@<revisión>`: otra revisión es otro modelo.
7. **Sin red y sin telemetría.** Los ficheros del modelo van en la imagen, de solo lectura, y `LocalEmbeddings` comprueba su tamaño y su SHA-256 antes de cargarlos; si no coinciden, no se carga (LLM03), y el fallo se recuerda hasta reiniciar. El proceso corre con `HF_HUB_OFFLINE=1`, `TOKENIZERS_PARALLELISM=false` y `ORT_DISABLE_TELEMETRY=1`: onnxruntime 1.32 trae telemetría hacia Microsoft, y la api y el worker tienen salida a internet (RNF-01). `LocalEmbeddings` fija las tres también fuera de Docker. Desde la revisión de seguridad del cierre (S5-05), también `HF_HUB_DISABLE_TELEMETRY=1`, con las mismas comprobaciones.
8. **Fronteras.** import-linter limita `fastembed` a `kapataz.infrastructure.embeddings` (ya en «Verificación»; desde el cierre, un contrato `forbidden` hace lo mismo con `onnxruntime`, `huggingface_hub` y `tokenizers`, R5-09) y, desde la fase 2.3, `pgvector` a `kapataz.infrastructure.persistence`: los vectores viajan como texto en SQL. `SqlSearchIndexRepository` y `HybridPostgresSearch` leen `historical_invoices` y `historical_quotes` con SQL de texto, solo para leer (el `FOR SHARE` y la unión con `chunks`), lo que ADR-017 permite; la fase 2.3 amplía su guarda estructural para rechazar escrituras de texto sobre `historical_*` fuera de su repositorio.

## Cierre en el Bloque 5

Cerrado el 02/12/2026, en la fase 4 del Bloque 5. El enfoque (opción 1) no cambia. La búsqueda sola no llega al umbral recall@5 ≥ 0,85, que era el primer motivo para reconsiderarla; Borja decide mantenerla y exigir el umbral de extremo a extremo en el Bloque 6 (decisión 1 de abajo). El detalle de las mediciones está en `docs/04-evaluacion-ia.md` §7.3, §7.4 y §7.5, y los JSON de cada ejecución, en `evals/retrieval/results/`.

### Precisiones de la fase 3

Se hicieron mirando solo las consultas de desarrollo, antes de medir la prueba (`docs/04-evaluacion-ia.md` §4.3, «Ajustes de la fase 3»). Precisan los puntos 2 y 3 de «Implementación, fase 2»:

1. **Desempate estable en las dos listas.** A igual puntuación, cada lista de `HybridPostgresSearch` pone primero el trabajo más reciente (fecha de emisión y, el mismo día, número) y después la posición del fragmento. Antes desempataba el UUID del fragmento, que cambia en cada carga: las líneas con el mismo texto en varias facturas empatan siempre, y la misma consulta daba otro orden tras reindexar, así que la medida no se podía repetir. La fecha es estable, pero no es relevancia: solo decide entre empatados.
2. **Troceado con contexto.** Cada fragmento de línea lleva delante el asunto del trabajo, si consta («Reforma de baño. Alicatado de paredes»), limpio de NIF como el del documento. Sin él, la misma línea era el mismo texto y el mismo vector en facturas de trabajos distintos, y esa era la primera causa de fallo de la primera medida (§7.3). Fue la única mejora aprobada (Borja, 02/12/2026) y la única variante probada que mejora la híbrida de los tres modelos a la vez. Sustituye a «uno por línea significativa: el concepto» del punto 3.
3. **Retirada del ajuste de cobertura mínima** (Borja, 02/12/2026). Exigía que un fragmento tuviera al menos la mitad de los lexemas de la consulta para entrar en la lista de texto de la híbrida. Mejoró las consultas de desarrollo y en prueba anuló aciertos completos del texto: era sobreajuste. No se adoptaron, ni están aprobados, la normalización de `ts_rank`, unir plurales en «-d» ni mpnet.
4. **Consultas de desarrollo.** Los criterios del troceado se ajustaron con las 60 de desarrollo, no con 20 como dice el punto 3: las 40 de prueba de la primera medida se miraron al analizar sus fallos y pasaron a desarrollo, y `qa-testing` escribió a ciegas 40 de prueba nuevas (Borja, 02/12/2026).

### Resultados

Prueba final, medida una sola vez el 02/12/2026 con las 40 consultas de `evals/retrieval/queries-test.json` (34 con relevantes; huella `da9c25d7…`, comprobada antes de medir), con el desempate estable, el troceado con contexto y sin el ajuste de cobertura. RRF con k = 60 y 5 resultados. recall@5 capado:

| Modelo | Dimensión | Híbrida | Sin capar | MRR@5 | Solo texto | Solo vectores | Reindexado de la demo (electricista / albañil) |
|---|---|---|---|---|---|---|---|
| `jina-embeddings-v2-base-es` | 768 | 0,793 | 0,700 | 0,745 | 0,647 | 0,718 | 86 s / 109 s |
| MiniLM-L12 multilingüe | 384 | 0,732 | 0,659 | 0,745 | 0,647 | 0,396 | 16 s / 15 s |
| `potion-multilingual-128M` | 256 | 0,715 | 0,644 | 0,689 | 0,647 | 0,599 | 8 s / 7 s |

- **Por tipo de consulta,** en híbrida: los nombres propios dan 1,0 con los tres modelos, y los conceptos técnicos, entre 0,825 y 0,95. Fallan las paráfrasis coloquiales (de 0,475 a 0,613) y las de trabajo con clase de cliente (0,5).
- **Desarrollo** (60 consultas, 51 con relevantes): la híbrida de jina da 0,850 (0,8497), y la de MiniLM y potion, 0,773 y 0,783.
- **Reindexado:** provisional, en el portátil y en contenedor con los límites del worker (1 CPU), con la carga del modelo incluida (decisión 9 del 01/12/2026). La demo tiene 45 y 39 documentos, con 271 y 256 fragmentos. Con jina queda a 11 s del límite de 2 min.
- **Latencia** (búsqueda completa por `SearchPort`): con jina, 52 ms de p50 y 61 ms de p95, de los que el embedding de la consulta son unos 26 ms. Muy por debajo de los 200 ms que obligarían a revisar la búsqueda exacta (ajuste 3).
- **Memoria con jina:**
  - en la api, el modelo cargado añade 714 MiB (pico 859). Con el resto del presupuesto de la api (130 MiB en reposo, 256 MiB de tmpfs y 256 MiB de spaCy desde el Bloque 6), son 1.356 MiB, con pico de 1.501, sobre un límite de 1.536: 35 MiB de margen en el peor caso;
  - en el reindexado, con el límite de 1.536 MiB del worker, el proceso llega a 1.427 MiB (VmHWM) y el contenedor tocó el límite 704 veces, sin OOM. Con spaCy en el worker (256 MiB), no cabría al indexar.
- **Fase 4: indexado de uno en uno y sin la arena de onnxruntime** (Borja, 02/12/2026; `docs/operacion/despliegue.md` §12.5). Con jina, el reindexado de la demo baja a 28-30 s / 32 s y el worker, tras indexar, retiene 872-895 MiB en vez de 1.423-1.452; los vectores y las métricas no cambian, ni la latencia de la consulta. Sustituye a los tiempos de reindexado de jina de esta sección y de «Qué la reconsideraría desde el cierre».

El detalle de memoria y del método está en `docs/operacion/despliegue.md` §12.5 y en `docs/04-evaluacion-ia.md` §7.3 a §7.5.

### Decisiones de Borja (02/12/2026)

1. **Excepción aprobada al criterio de terminado del Bloque 5.** La búsqueda sola queda documentada con sus cifras, y el umbral recall@5 ≥ 0,85 se exige **de extremo a extremo en el Bloque 6**: el agente reformula la consulta del usuario con palabras de oficio antes de llamar a `buscar_trabajos_similares`, y se mide sobre `evals/retrieval/`, con las consultas tal como las escribiría el usuario y reformuladas por el agente.
   - Motivo: lo que falla son las paráfrasis coloquiales, y en el producto la búsqueda nunca recibe la consulta directamente del usuario, sino del agente.
   - Esa evaluación usa la API de pago y va con el presupuesto que apruebe Borja, como las demás de pago (`docs/04-evaluacion-ia.md` §2 y §3.7).
2. **Modelo en producción: `jina-embeddings-v2-base-es`** (dimensión 768; `jinaai/jina-embeddings-v2-base-es@8e2d780d…` en `pinned_models.toml`), el que mejor busca: el mejor recall@5 en prueba (0,793) y en desarrollo (0,850), y el mejor MRR@5 en desarrollo (0,818). En prueba, su MRR@5 empata con el de MiniLM (0,745).
   - **La regla de `docs/04-evaluacion-ia.md` §4.3 no elige ninguno:** su paso 1 descarta a los tres por recall, y a potion además por no caber en la memoria de la api. La elección es de Borja, entre los que caben en la api; la regla de desempate por memoria y latencia (paso 3) no se aplica.
   - **Memoria:** el límite del worker y de `kapataz-tools` (que comparten `x-kapataz-worker-resources`) pasa a 2 GiB, para que el indexado de jina quepa con spaCy y Tesseract. `plataforma-entrega` cambia a la vez el modelo por defecto de la imagen (`ARG EMBEDDINGS_MODEL_KEY`) y los límites de Compose, y actualiza `docs/operacion/despliegue.md` §12.
   - **La api se queda en 1,5 GiB.** Es un **riesgo que se vigila**: con jina y spaCy, el peor caso deja 35 MiB de margen, y es una estimación, porque spaCy aún no se carga en la api. Se mide de verdad en el Bloque 6.
   - mpnet multilingüe no se midió: Borja no lo aprobó (02/12/2026), y con jina la api ya va justa de memoria.

### Consultas sin documentos relevantes

Seis de las 40 de prueba no tienen ningún documento relevante (comprueban que la búsqueda no inventa). La híbrida devuelve siempre 5 resultados, porque la lista vectorial nunca está vacía: en cuatro de ellas, los cinco llegan solo por vectores, sin ninguna coincidencia de texto. La búsqueda no decide si «no hay datos»; lo trata el Bloque 6 (`docs/pendientes.md`), con un umbral de similitud o con la calibración de «no hay datos» de RF-CO-06, y sin perder las paráfrasis buenas, que también llegan solo por vectores.

### Qué la reconsideraría desde el cierre

Sustituyen a los dos motivos de «Consecuencias»:

- **No llegar a recall@5 ≥ 0,85 de extremo a extremo** (medida aplazada del Bloque 6 a la campaña de evaluación de pago, 09/12/2026), con las consultas reformuladas por el agente. Entonces se vuelve a abrir la decisión con Borja, empezando por la búsqueda: lo que no se aprobó en la fase 3 (normalizar `ts_rank`, los plurales en «-d», mpnet) o cambiar cómo se fusionan las listas.
- **Que el reindexado completo de la demo supere 2 min en el servidor de referencia** (Bloque 12). Con jina, en el portátil y con los límites del worker, tarda 28-32 s desde la fase 4 (antes, con los lotes de 32, 109 s; despliegue §12.5); si en el servidor no baja de 2 min, se vuelve a elegir modelo.
- **La memoria:** que la api con jina y spaCy no quepa en 1,5 GiB en la prueba del Bloque 6 (no cupo con margen y pasó a 2 GiB; ver «Medida del Bloque 6»); que el worker no quepa en 2 GiB con jina, spaCy, Tesseract y, desde el Bloque 9, Whisper; o que el servidor de referencia no tenga memoria para esos límites.
- Sigue en pie el ajuste 3: se revisa la búsqueda exacta si una cuenta pasa de 20.000 fragmentos o la búsqueda, de 200 ms en p95.

### Queda para otros bloques

- **Bloque 6:** qué hace `buscar_trabajos_similares` con las consultas sin relevantes (umbral 0,13) y la medida real de la memoria de la api con jina y spaCy cargados a la vez (hechas; ver «Medida del Bloque 6»). La evaluación de extremo a extremo con el umbral pasa a la campaña de evaluación de pago (Borja, 09/12/2026; `docs/pendientes.md`).
- **Bloques 7 y 8:** indexar las facturas y los presupuestos que emite la app (ajuste 4). Los presupuestos, hechos (ver «Bloque 7»); las facturas, en el Bloque 8.
- **Bloque 10:** el reindexado de todas las cuentas (`--all`).
- **Bloque 12:** repetir el reindexado con jina en el servidor de referencia, por debajo de 2 min, y dimensionarlo para un worker de 2 GiB y una api de 2 GiB (1,5 GiB hasta la medida del Bloque 6).

Todo está en `docs/pendientes.md`, en la sección de cada bloque.

## Medida del Bloque 6

Medido el 09/12/2026, en la fase 4 del Bloque 6 (decisión D10), en local y sin gasto: `LLM_BACKEND=fake` y nunca la API de Claude. Método y cifras completas en `docs/operacion/despliegue.md` §12.5, «Medida del Bloque 6».

- **Cómo:** dentro del servicio `kapataz` de Compose, con sus límites, sus tmpfs y la imagen de producción (jina). Se construye la app real con `FakeLlm` guionizado, que en cada turno llama a `buscar_trabajos_similares` y `pendientes_de_cobro`, y con el seudonimizador de producción (spaCy). Los turnos van por `StreamChatReply`, sobre las demos del electricista y del albañil indexadas con jina en una base de datos desechable. Cinco ejecuciones; en tres, los tmpfs de subida (256 MiB) ya están llenos al cargar los modelos.
- **Reposo:** 137 MiB la api real tras arrancar (`memory.current`; 132 MiB en `docker stats`).
- **Con jina y spaCy cargados:** 1.157-1.245 MiB. Los dos modelos añaden 1.030-1.120 MiB, frente a los 970 estimados; la cifra cambia hasta 90 MiB de una ejecución a otra. La carga tarda 7,5-8,2 s en el primer turno y es el pico: los turnos, seguidos o cuatro a la vez, apenas suben 15 MiB.
- **Pico:** con los tmpfs llenos, 1.428-1.518 MiB, a 18-108 MiB del límite de 1.536. Sin OOM y sin tocar el límite, pero en el peor caso el margen es menor que la variación entre ejecuciones.
- **Decisión:** la api pasa a **2 GiB** (`docker-compose.yml`), como aprobó Borja el 04/12/2026 si no cabía en 1,5 GiB. Con 2048 MiB, las cifras no cambian y quedan unos 530 MiB de margen sobre el peor caso medido.
- **Servidor:** los límites de Kapataz suman 5 GiB (api 2, worker 2 y PostgreSQL 1), y 2 más mientras corre `kapataz-tools`. El servidor de referencia aún no está fijado (`docs/pendientes.md`, Bloque 12): allí se comprueba que caben junto a KronoQR y se repite esta medida.

## Bloque 7: presupuestos de la app

Fase 2.6 del Bloque 7 (15/12/2026, migración 0020). Aplica el ajuste 4 a los presupuestos; las facturas quedan para el Bloque 8.

- **Solo la última versión enviada.** Un borrador no se busca. Mientras se prepara una versión nueva, sigue indexada la que vio el cliente. El estado no cuenta: uno rechazado o caducado sigue siendo un trabajo parecido, y el resultado trae su estado.
- **Enlace:** `chunks.quote_version_id`, con clave foránea a `quote_versions` y `ON DELETE CASCADE`. Es posible porque los presupuestos no son núcleo fiscal. Las facturas sí lo son, y sus fragmentos no podrán enlazarlas así (`test_historico_separado`).
- **Mismo troceado** que un presupuesto del histórico, sin NIF y sin las condiciones. La fecha es la del envío en España y los importes los calcula el dominio.
- **Cuándo:** `SendQuote` encola el indexado en su transacción. `kapataz-admin reindex` incluye los presupuestos, y con esa orden entran los enviados antes de la migración.
- **Concurrencia:** al escribir se bloquea el presupuesto con `FOR SHARE` y se comprueba que la versión troceada sigue siendo la última enviada. Si no lo es, no se escribe nada, porque el otro envío encola su propio indexado.
- **En los resultados** compiten con el histórico en las mismas listas. El agente los recibe con referencia de presupuesto (`p1`), válida como `presupuesto_parecido` en `proponer_presupuesto` (RF-PR-02).
- **Contenido sospechoso:** un presupuesto de la app no tiene documento de origen, pero lleva el nombre del cliente. Se marca como sospechoso si el histórico de ese cliente viene de un documento sospechoso (S6-06).
- **Sin medir:** los arneses de `docs/04` §4.3 siguen midiendo solo el histórico, porque sus consultas se escribieron contra él. Las cifras del cierre del Bloque 5 no dicen nada de la búsqueda con los dos orígenes juntos.

## Bloque 8: facturas de la app

Precisión del 16/12/2026 (propuesta 02, §4). Termina de aplicar el ajuste 4. Se programa en la fase 2.8.

- **Solo las facturas completas y las finales.** Un anticipo no lleva trabajos, y una certificación repetiría los de la final. Las rectificativas por diferencias tampoco se indexan; la que sustituye a una factura indexada, sí (abajo).
- **De la final, los trabajos realizados:** no se indexan las líneas que restan fases anteriores.
- **Enlace sin clave foránea.** Las facturas son núcleo fiscal y sus fragmentos no pueden apuntar a ellas (`test_historico_separado`). `chunks` lleva el id de la factura en una columna sin FK. No queda huérfana, porque una emitida no se borra; el vaciado de un espacio de demostración tendrá que borrar también sus fragmentos.
- **Cuándo:** la emisión encola el indexado en su transacción, y `kapataz-admin reindex` las incluye.
- **Sustituida:** deja de salir. Se indexa la rectificativa que la sustituye solo si la original era completa o final.
- **Al cambiar el nombre de un cliente** se encola, en la misma transacción, el reindexado de sus documentos: histórico, presupuestos y facturas.
- **La misma obra, dos veces** (Borja, 17/12/2026): una obra presupuestada y facturada con la app sale como presupuesto y como factura, sin agrupar. Los dos hacen falta, porque `proponer_presupuesto` solo cita presupuestos. La factura que viene de un presupuesto lleva en el resultado la referencia de ese presupuesto, para que el modelo vea que son la misma obra. A cambio, una obra puede ocupar dos de los cinco resultados.

Fase 2.8a del Bloque 8 (17/12/2026, migración 0024):

- **`chunks.invoice_id`**, sin FK, es el cuarto origen de un fragmento (`one_document`) y cuenta en `uq_chunks_position`; un fragmento de factura es de clase `factura`. `test_historico_separado` sigue igual.
- **Mismo troceado** que un presupuesto, con el asunto de la factura, el nombre de ahora del cliente y sin NIF (ni el del cliente ni el copiado en la factura). La fecha es la de expedición. La base del documento es la suma de los trabajos: en una final, lo que vale la obra y no lo que queda por cobrar.
- **Sustitución en cadena:** una rectificativa por sustitución se indexa si lo que sustituye se indexaba, también si es otra sustitución. Al escribirla se borran los fragmentos de las que sustituye.
- **Concurrencia:** el indexado bloquea la factura y las que sustituye con `FOR NO KEY UPDATE`, por orden de id, y mira entonces si ya está sustituida. `FOR SHARE` no basta: dos `FOR SHARE` no se esperan, y quedarían los fragmentos de la sustituida. No choca con el `FOR KEY SHARE` de la clave foránea de un cobro.
- **En los resultados** compiten con el histórico y los presupuestos en las mismas listas, con su número y referencia de factura (`f1`), y se marcan sospechosas con el mismo criterio que un presupuesto (S6-06).
- Las facturas emitidas antes de la migración las recoge `kapataz-admin reindex`.
