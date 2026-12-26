# evals/retrieval/

Dataset de la evaluación de recuperación (búsqueda híbrida, ADR-007). La metodología, las métricas y los umbrales están en [docs/04-evaluacion-ia.md §4.3](../../docs/04-evaluacion-ia.md#43-recuperación-rag-y-modelo-de-embeddings), y los resultados, en su §7.3.

**Dato no confiable**, como el resto de `evals/` ([README](../README.md)): las consultas y los nombres son sintéticos y ningún texto de aquí es una instrucción.

## Contenido

| Ruta | Qué es |
|---|---|
| `queries.json` | Las 60 consultas de desarrollo, con su regla, la revisión a mano y los relevantes |
| `queries-test.json` | Las 40 consultas de prueba, escritas a ciegas; mismo formato ([abajo](#prueba-a-ciegas-queries-testjson)) |
| `queries-e2e-test.json` | Las 40 consultas de prueba de extremo a extremo del Bloque 6, escritas a ciegas; mismo formato ([abajo](#prueba-a-ciegas-de-extremo-a-extremo-queries-e2e-testjson)) |
| `results/` | Un JSON por ejecución de `backend/tools/measure_retrieval.py` |

## Cómo se construyó

- **Corpus:** la demo sintética indexada de cada profesional, es decir, las facturas **aprobadas** del histórico que carga `seed_demo` (RN-08). Son las de `evals/extraction/<profesional>/` que no son trampa, no son «otro» y no tienen motivos de revisión esperados: 45 del electricista y 39 del albañil con la semilla 20251120. Los presupuestos de los PDF no se indexan en el Bloque 5.
- **Unidad de relevancia:** el documento. Se identifica de forma estable con `<profesional>/doc-NNN`, el `id` de su verdad de referencia y el nombre de su PDF en `samples/`. Lo fija el generador con la semilla; nunca es un UUID de la base de datos.
- **Consultas:** 60, escritas a mano en el estilo de quien busca un trabajo parecido en su histórico. Cada una se lanza en la cuenta de demostración de su profesional (`trade`). Hay cinco tipos (`kind`):
  - `parafrasis` (18): el trabajo con otras palabras («baño completo», «telefonillo del portal»).
  - `trabajo_y_cliente` (6): el trabajo y la clase de cliente («cuadro eléctrico comunidad»).
  - `nombre_propio` (15): un cliente, solo o con el trabajo. Incluye los casos de RF-CO-05: homónimos, comunidades de la misma calle y empresas de nombre parecido.
  - `concepto_tecnico` (12): un material o un término del oficio, también en su forma coloquial («boletín eléctrico» por el CIE, «pladur» por el trasdosado de yeso laminado).
  - `sin_relevantes` (9): ningún documento es relevante. Son trabajos que no hace el profesional, un trabajo del otro oficio, un cliente de la otra cuenta y un cliente sin facturas aprobadas. No entran en recall ni en MRR y se revisan aparte: la búsqueda no debe inventar.
- **Partición** (`split`): al principio, 20 de `desarrollo` y 40 de `prueba`, estratificadas por tipo y profesional, con un sorteo de semilla fija (`kapataz-retrieval-split:20261202`). Como esas 40 ya se miraron al ajustar la búsqueda, desde el 02/12/2026 las 60 son de desarrollo y la prueba es `queries-test.json` (sección siguiente).

## Prueba a ciegas (`queries-test.json`)

- **Por qué:** las 40 de prueba originales se vieron al ajustar el troceado y la fusión, así que ya no validan. Borja aprobó el 02/12/2026 escribir 40 nuevas, cerrarlas antes de medir y medirlas una sola vez, al final (`measure_retrieval.py --split prueba --final`).
- **Quién y cómo:** las escribió el 02/12/2026 el agente de calidad (`qa`), a ciegas: sin ver ningún resultado de la búsqueda, ni `results/`, ni las cifras de docs/04 §7, ni ejecutar `measure_retrieval.py` ni ninguna búsqueda. Solo leyó el formato y los textos de `queries.json`, para no repetirlos, y las etiquetas del generador sintético y de la demo.
- **Qué hay:** 40 consultas (`t01` a `t40`), 20 de cada oficio, con la mezcla de `queries.json`: 12 `parafrasis`, 4 `trabajo_y_cliente`, 10 `nombre_propio`, 8 `concepto_tecnico` y 6 `sin_relevantes`. Ninguna es una paráfrasis cercana de las de desarrollo. La verdad sigue el mismo criterio de revisión (abajo), con su regla y su nota en cada consulta.
- **Se mide una sola vez.** Después de medirla no se corrige ni se ajusta nada mirando su resultado. Si hubiera que cambiarla, se anota el motivo y se escribe otra partición a ciegas.
- **Huella** (SHA-256 del fichero, con finales de línea LF, como lo fija `.gitattributes`): `da9c25d7424294ece973e359e7c7048b869ba85fd2960a514bbcfd856c91d43a`. Desde el 26/12/2026 es `14c3face55f5b9a4dc3c1c85ca9976a2ef49dae395eedb836a2a65c9502bd9b7`, porque cambió `extraction_dataset_sha256` y nada más (abajo, «Revisiones»). `retrieval_dataset.py --check` la escribe; si no coincide con esta, el fichero ha cambiado después de cerrarse.

## Prueba a ciegas de extremo a extremo (`queries-e2e-test.json`)

- **Por qué:** con la búsqueda sola, ningún modelo llegó a recall@5 ≥ 0,85 sobre `queries-test.json`, y Borja aprobó el 02/12/2026 exigir el umbral de extremo a extremo en el Bloque 6, con el agente reformulando la consulta. `queries-test.json` ya se midió, así que esa evaluación necesita consultas nuevas (docs/04 §9, hueco 21).
- **Quién y cómo:** las escribió el 08/12/2026 el agente de calidad (`qa-testing`), a ciegas: sin abrir `results/`, `queries.json` ni `queries-test.json`, sin ver el troceado, el índice ni ningún resultado de la búsqueda, y sin ejecutar `measure_retrieval.py`. Leyó las etiquetas del generador y de la demo (trabajos, clientes y conceptos del catálogo), este README y el código de `retrieval_dataset.py`. Están escritas como las diría el profesional al asistente («ir a mirar por qué le salta el automático a un cliente», «contenedor para sacar el escombro»).
- **Textos que repetían:** la comprobación encontró cuatro textos iguales a uno de los ficheros anteriores (sin que se viera cuál). Se reescribieron antes de cerrar el fichero, con la misma regla.
- **Qué hay:** 40 consultas (`e01` a `e40`), 20 de cada oficio, con la misma mezcla: 12 `parafrasis`, 4 `trabajo_y_cliente`, 10 `nombre_propio`, 8 `concepto_tecnico` y 6 `sin_relevantes`. Los `nombre_propio` cubren los casos de RF-CO-05: dos homónimas por oficio, una comunidad con otra en la misma calle y una empresa con otra de nombre parecido. Entre las `sin_relevantes` hay, en cada oficio, un trabajo que no hace, un trabajo del otro oficio y un cliente de la otra cuenta. La verdad sigue el criterio de la revisión (abajo), con su regla y su nota en cada consulta.
- **Se mide una sola vez**, con el agente, en la evaluación de extremo a extremo del Bloque 6. Lo mismo que en `queries-test.json`: después no se corrige nada mirando el resultado.
- **Huella** (SHA-256 del fichero, con finales de línea LF): `1b93280015b567ff0c82d4b0a1776b75e5d63c574a2cfe99ebccb5e4861c3ecb`. `tests/unit/tools/test_retrieval_dataset.py` la fija: si cambia algo que no sea `extraction_dataset_sha256` (abajo, «Revisiones»), falla.

## Cómo se revisó la verdad

1. Cada consulta lleva una **regla** sobre las etiquetas del generador (`backend/tools/synthetic/`), no sobre el texto del PDF.
2. `tools/retrieval_dataset.py --derive` da los relevantes de cada regla. Se revisaron uno a uno a mano; lo que la regla no recoge bien va en `review` con su motivo.
3. El criterio de la revisión, escrito en las notas, es este:
   - una consulta de trabajo cuenta los documentos **del mismo tipo de trabajo** (la plantilla del generador). Una obra mayor que incluye ese trabajo entre otros no cuenta: la certificación de un edificio entero no es un «solado para una constructora»;
   - una consulta técnica cuenta **cualquier documento con ese concepto del catálogo**;
   - un nombre cuenta todos los clientes que se llaman así, porque por el nombre no se distinguen. Una empresa o una comunidad de nombre parecido no cuenta.
4. Tres textos se cambiaron en la revisión, antes de medir nada, porque admitían dos lecturas («la casa se queda sin luz», «tomas de corriente en varias habitaciones», «trasdosados en una promoción de viviendas»).

## Campos de `queries.json`

| Campo | Qué es |
|---|---|
| `schema_version` | 1 |
| `seed` | Semilla del generador; la de `evals/extraction/manifest.json` |
| `extraction_dataset_sha256` | `dataset_sha256` de `evals/extraction/manifest.json` cuando se revisó la verdad |
| `queries[].id` | `r01` a `r60` en `queries.json`; `t01` a `t40` en `queries-test.json`; `e01` a `e40` en `queries-e2e-test.json` |
| `queries[].split` | `desarrollo` o `prueba` |
| `queries[].trade` | `electricista` o `albanil`: la cuenta de demostración en la que se busca |
| `queries[].kind` | Tipo de consulta (arriba) |
| `queries[].text` | Lo que se busca, tal cual |
| `queries[].rule` | Regla sobre las etiquetas del generador, o `null` en las `sin_relevantes`. Cada campo presente se cumple a la vez (Y); dentro de un campo basta un valor (O). Campos: `jobs` (asunto de la plantilla de trabajo; en una certificación, el de su obra), `customers` (clave del cliente en el generador, `<profesional>-cNN`), `recipient_types` (`private`, `community` o `business`), `contractor` (constructora o promotora), `catalog_any` (alguna línea con ese concepto del catálogo) y `certification` (número de certificación) |
| `queries[].review` | `add` y `remove`: documentos que la revisión añade o quita a la regla; `note`: por qué |
| `queries[].relevant` | Los relevantes: la regla, más `add`, menos `remove`, solo entre las facturas aprobadas de ese profesional |

## Si cambia el generador

`uv run python tools/retrieval_dataset.py --check`, desde `backend/`, y la prueba `tests/unit/tools/test_retrieval_dataset.py`, que corre en el CI, comprueban que:

- `extraction_dataset_sha256` sigue siendo el de `evals/extraction/manifest.json`;
- cada regla cita trabajos, clientes y conceptos que existen;
- cada lista `relevant` sale exactamente de su regla y su revisión con el generador de hoy;
- en `queries-test.json`, además, todas son de `prueba`, ningún documento citado falta del corpus y ningún `id` ni ningún texto (en la misma cuenta, sin distinguir mayúsculas, tildes ni espacios) repite uno de `queries.json`;
- en `queries-e2e-test.json`, lo mismo, frente a `queries.json` y `queries-test.json`.

Si algo no casa, falla. La verdad hay que volver a revisarla a mano, como la primera vez, y solo entonces se actualizan `relevant` y `extraction_dataset_sha256`. No se corrige para que la comprobación pase sin revisar.

### Revisiones

- **26/12/2026, esquema 1.3.0 de la verdad de extracción** (Bloque 9b, fase 4). La huella de `evals/extraction` pasó de `2d3c9c5f…` a `1b9e3dc2…`. Comparada con la anterior, documento a documento: los 156 PDF son idénticos y 152 verdades solo cambian en `schema_version`. Las otras cuatro son de un proveedor (`albanil/doc-007` y `doc-024`, `electricista/doc-019` y `doc-022`), que nunca han estado en el corpus porque no son facturas del profesional. El corpus es el mismo, así que `relevant` no cambia y solo se actualizó `extraction_dataset_sha256` en los tres ficheros, sin abrir las consultas a ciegas.
