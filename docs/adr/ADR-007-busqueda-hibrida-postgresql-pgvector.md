# ADR-007 — Búsqueda híbrida con PostgreSQL y pgvector

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-01. Borja aprueba, en la fase 1 del Bloque 5, los ajustes de «Ajustes aprobados el 01/12/2026»: embedding de la consulta en la api, tablas `chunks` y `chunk_embeddings`, búsqueda exacta sin HNSW y alcance del índice. Sigue aceptado; se cierra con los resultados en la fase 4 del Bloque 5. 2026-12-02: «Implementación, fase 2» recoge cómo se ha construido, sin cambiar la decisión ni los ajustes.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-CO-03, RF-CO-04, RF-PR-02, RN-06, RN-08, RN-10, RNF-01, RNF-13
- **Se cierra en:** Bloque 5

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
  - Calidad del modelo abierto → se elige por evaluación en el Bloque 5, con umbral recall@5 ≥ 0,85.
- **Qué haría reconsiderarla**
  - No alcanzar recall@5 ≥ 0,85 con ningún modelo abierto evaluado.
  - Que el reindexado completo de la demo supere 2 min en el servidor de referencia.

## Verificación

- **import-linter:** `fastembed` solo se importa desde `kapataz.infrastructure.embeddings`, y `pgvector` solo desde `kapataz.infrastructure.persistence` (fase 2.3).
- `tests/integration/search/test_aislamiento_busqueda.py`: la cuenta A no recupera fragmentos de la B. `@pytest.mark.req("RN-10")`.
- `tests/integration/search/test_retirada_documento.py`: excluir un documento elimina sus fragmentos en la misma transacción. `@pytest.mark.req("RN-08")`.
- `tests/integration/search/test_busqueda_hibrida.py`: con `FakeEmbeddings` de vectores fijados por la prueba, la fusión RRF devuelve tanto el documento que solo encuentra la búsqueda de texto como el que solo encuentra la vectorial. `@pytest.mark.req("RF-CO-04")`.
- **Evaluación de recuperación** en el Bloque 5: recall@5 ≥ 0,85 y MRR sobre consultas de referencia; reindexado de la demo < 2 min.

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
7. **Sin red y sin telemetría.** Los ficheros del modelo van en la imagen, de solo lectura, y `LocalEmbeddings` comprueba su tamaño y su SHA-256 antes de cargarlos; si no coinciden, no se carga (LLM03), y el fallo se recuerda hasta reiniciar. El proceso corre con `HF_HUB_OFFLINE=1`, `TOKENIZERS_PARALLELISM=false` y `ORT_DISABLE_TELEMETRY=1`: onnxruntime 1.32 trae telemetría hacia Microsoft, y la api y el worker tienen salida a internet (RNF-01). `LocalEmbeddings` fija las tres también fuera de Docker.
8. **Fronteras.** import-linter limita `fastembed` a `kapataz.infrastructure.embeddings` (ya en «Verificación») y, desde la fase 2.3, `pgvector` a `kapataz.infrastructure.persistence`: los vectores viajan como texto en SQL. `SqlSearchIndexRepository` y `HybridPostgresSearch` leen `historical_invoices` y `historical_quotes` con SQL de texto, solo para leer (el `FOR SHARE` y la unión con `chunks`), lo que ADR-017 permite; la fase 2.3 amplía su guarda estructural para rechazar escrituras de texto sobre `historical_*` fuera de su repositorio.
