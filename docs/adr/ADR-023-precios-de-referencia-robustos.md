# ADR-023 — Precios de referencia robustos

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-23. Aclaración del Bloque 9b: las compras no son muestras del precio habitual ni origen de un precio propuesto (RN-14). Sin cambios en la decisión.
- **Modificado:** 2026-12-25. Los nombres de las pruebas citadas pasan a ser los reales. La decisión no cambia.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RN-06, RN-07, RN-08, RN-10, RN-14, RF-CO-04, RF-PR-02, RF-CF-02
- **Se cierra en:** Bloque 7

## Contexto

El agente propone precios a partir del histórico del profesional: «¿qué suelo cobrar por cambiar un cuadro eléctrico?» o un presupuesto con «tres puntos de luz». Ese precio de referencia entra en presupuestos que el profesional envía a sus clientes, así que un valor malo cuesta dinero.

El histórico tiene ruido: una factura con un precio absurdo, un error de extracción que se coló, un trabajo especial cobrado muy por encima de lo normal o un descuento puntual. Además, una factura importada puede estar diseñada para envenenar el precio (OWASP LLM04).

RN-07 fija la regla: el precio habitual es la mediana sin atípicos (MAD), se muestra con su número de muestras y su rango, y con menos de 3 muestras se avisa y no se propone de forma automática. RN-06 exige que todo precio propuesto indique su origen. RN-08 dice que solo cuentan los documentos revisados y aprobados.

## Opciones consideradas

1. **Media aritmética.**
   - Ventajas: sencilla y conocida.
   - Inconvenientes: un solo atípico la mueve; es la más fácil de envenenar.
2. **Mediana simple.**
   - Ventajas: robusta frente a atípicos aislados; fácil de explicar.
   - Inconvenientes: el rango (mínimo y máximo) sigue mostrando los atípicos; con pocas muestras sigue siendo frágil.
3. **Mediana tras excluir atípicos por MAD (desviación absoluta mediana), con muestras mínimas.**
   - Ventajas: robusta también en el rango; el criterio de exclusión es explicable; encaja con RN-07.
   - Inconvenientes: hay que fijar el umbral de exclusión; con muy pocas muestras la MAD no es fiable.
4. **Exclusión por rango intercuartílico (IQR) o recorte por percentiles.**
   - Ventajas: métodos estándar y robustos.
   - Inconvenientes: necesitan más muestras que la MAD para ser estables; RN-07 ya nombra la MAD.

## Decisión

Propuesta: opción 3, que es la que fija RN-07.

- El precio de referencia se calcula en el dominio (`catalog`) como función pura sobre `Decimal`, nunca con `float` (RN-01).
- Solo entran líneas de documentos revisados y aprobados, de la cuenta actual (RN-08, RN-10).
- Se excluyen los atípicos por MAD y se calcula la mediana del resto.
- Se devuelve el precio con su número de muestras, su rango y su origen (catálogo, mediana del histórico o presupuesto similar concreto, RN-06).
- Con menos de 3 muestras se avisa y no se propone de forma automática. Sin origen, la línea queda sin precio y marcada (RN-06).
- Excluir o borrar un documento recalcula los precios que dependían de él en la misma transacción (RN-08).

## Consecuencias

- **Positivas:**
  - Un atípico o una factura envenenada no mueve el precio propuesto.
  - El profesional ve de dónde sale cada precio y con cuántas muestras.
- **Negativas y mitigación:**
  - Con pocas muestras no hay propuesta automática. Se mitiga con el catálogo editable (RF-CF-02), que el profesional rellena a mano.
  - La MAD puede excluir precios legítimos de trabajos especiales. Se mitiga mostrando el rango y las muestras y dejando que el profesional corrija el precio.
- **Qué haría reconsiderarla:** que con los datos sintéticos o con las pruebas de Borja la mediana sin atípicos dé precios que el profesional no reconoce como suyos.

## Pendiente para cerrar

Se decide en el Bloque 7 con los datos sintéticos del Bloque 3 y con el criterio de Borja:

- **Umbral de exclusión por MAD:** cuántas MAD desde la mediana se consideran atípico. Se elige probándolo sobre los datos sintéticos con atípicos sembrados.
- **Qué es «el mismo concepto»:** si se agrupan líneas por `CatalogItem`, por texto normalizado o por similitud (búsqueda del Bloque 5), y qué pasa con unidades distintas (unidad, metro, hora).
- **Rango:** RF-CO-04 pide mediana, mínimo, máximo y número de apariciones, y RN-07 pide número de muestras y rango. Falta decidir si el mínimo y el máximo se calculan antes o después de excluir atípicos, y si se muestra cuántos se excluyeron.
- **Antigüedad:** si los precios antiguos pesan igual que los recientes o se limita el periodo.
- **Prioridad de orígenes:** qué gana cuando hay a la vez precio de catálogo, mediana del histórico y presupuesto similar.
- **Descuentos:** si se usa el precio unitario antes o después del descuento de línea.

## Precisiones del Bloque 7 (Borja, 10/12/2026)

Respuestas P1 y P2 de la fase 1 del Bloque 7. Resuelven parte de lo pendiente; el resto, en «Cierre en el Bloque 7».

- **Prioridad de orígenes (P1):** presupuesto parecido pedido de forma explícita por el usuario > concepto del catálogo > mediana del histórico > sin precio. Es la función pura `domain/catalog/price_proposal.py::propose_price`. Un concepto del catálogo archivado o sin precio no se propone.
- **Antigüedad (P2):** cuentan las 200 muestras más recientes (`MAX_PRICE_SAMPLES`) de los últimos 36 meses (`SAMPLE_WINDOW_MONTHS`), contados en días de España desde hoy. Todas pesan igual dentro de esa ventana.
- **Mínimo:** con menos de 3 muestras que cuentan **tras quitar los atípicos** no se propone la mediana: se enseña con aviso (RN-07) y la línea queda sin precio si no hay otro origen.
- **Solo facturas:** las muestras salen de facturas emitidas ordinarias y de facturas del histórico aprobado (RN-08). Un presupuesto es una oferta, no lo que se cobró: no es muestra, aunque puede citarse como presupuesto parecido.
- **Unidad:** solo cuentan las muestras de una unidad compatible con la de la línea, tras normalizarla (`domain/catalog/units.py`: mayúsculas, tildes, espacios y sinónimos como `ud`/`unidad` o `m2`/`m²`). Una muestra o una línea sin unidad no excluye. Lo mismo vale para el catálogo y el presupuesto parecido: un precio por metro no vale para una línea por unidad.
- **Rango:** el mínimo y el máximo son los de las muestras que quedan tras excluir atípicos, y se guarda y se enseña cuántas se excluyeron (`excluded_count` en el origen del precio).
- **Descuentos:** el precio de la muestra es el unitario antes del descuento de la línea, porque el descuento es de ese cliente y no del concepto.

## Cierre en el Bloque 7 (aprobado por Borja el 15/12/2026)

Resuelve las dos cosas que quedaban: el umbral de exclusión y qué es «el mismo concepto».

- **Umbral:** una muestra es atípica si cumple las dos condiciones (`domain/catalog/usual_price.py`):
  - su puntuación z modificada pasa de **3,5** (`MAD_THRESHOLD`);
  - se aleja de la mediana más de un **15 %** (`MIN_OUTLIER_DEVIATION`). Esta condición es nueva.
- **Por qué el margen del 15 %:** con pocas muestras o con precios redondeados que se repiten, la MAD sale casi cero y quedaban fuera precios normales un 5 % más caros. Medido sobre los datos sintéticos (`docs/04` §7.8), el margen baja los precios normales excluidos del 1,90 % al 0,02 % sin perder ninguna detección.
- **Lo que no detecta:** un precio a menos de un 15 % de la mediana nunca es atípico, y uno ×0,7 o ×1,3 se excluye en torno al 85 % de las veces. Son precios ambiguos (un trabajo especial, un descuento puntual), no errores, y la mediana apenas se mueve con ellos.
- **«El mismo concepto», según para qué:**
  - *Muestras de precio:* las líneas que contienen todas las palabras del concepto pedido, con la búsqueda de texto en español sin acentos. Sin embeddings: el precio de «punto de luz» no puede salir de líneas que solo se le parecen. Es la misma regla del chat (`precio_habitual`), así que el chat y el editor dan la misma cifra.
  - *Catálogo y sugerencias:* el mismo texto sin mayúsculas, tildes, espacios de más ni puntuación final (`domain/catalog/concepts.py::same_concept`). Si encajan varios conceptos, no se elige ninguno.
- **Quién calcula:** siempre el servidor. La pantalla pide la propuesta (`use_proposal`) y nunca manda la mediana ni su rango.
- **Cuándo se pide en el editor:** al terminar de escribir el concepto o cambiar la unidad de una línea sin precio. Un precio escrito no se sustituye. Si después se cambia el texto de una línea que ya tiene precio, conserva el precio y su origen: el origen dice de dónde salió el precio cuando se puso.
- **Límite conocido:** las facturas emitidas no guardan la unidad de la línea, así que sus muestras cuentan para cualquier unidad (`docs/pendientes.md`, Bloque 8).

## Verificación

- `test_llm04_atipico_no_altera_mediana` (`@pytest.mark.req("RN-07")`).
- `test_llm09_precio_incluye_muestras_y_rango` y `test_llm09_pocas_muestras_avisa` (`req("RN-07")`).
- `tests/integration/queries/test_propuesta_de_precios_sql.py` (lo que está en revisión no cuenta para los precios) y `test_excluir_retira_el_documento_de_totales_precios_y_busqueda` (`tests/integration/queries/test_exclusion_recalcula.py`).
- Prueba de propiedades con hypothesis: el precio no depende del orden de las muestras, nunca sale del rango de las muestras no excluidas y un único valor extremo añadido queda excluido.
- Escenario «Presupuesto por voz con precios del histórico»: la línea indica «mediana de 12 facturas» (`req("RN-06")`).

## Aclaración del Bloque 9b: el precio de coste no es precio de referencia (23/12/2026)

La decisión no cambia.

- Las líneas de las compras a proveedores (ADR-036) no son muestras de `precio_habitual` ni de `UsualPrice`, y el precio de coste no es un `PriceSource`: una línea de presupuesto nunca toma su precio de una compra (RN-06, RN-14).
- El precio de coste es otra cifra, con otra regla: el último de cada proveedor, sin mediana (D5 de la propuesta 01). Usa la misma regla de «el mismo concepto» que esta (todas las palabras, sin acentos), para que una misma pregunta encuentre las mismas líneas en ventas y en compras.
- Verificación: la prueba de integración de ADR-036 que comprueba que una compra confirmada no cambia `precio_habitual` ni la propuesta de precio de una línea.
