# ADR-017 — Separación entre histórico importado y facturas emitidas

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-11-19. Borja aprueba que el cierre pase al Bloque 4, que es el que crea el histórico; el Bloque 2 verifica el lado de las facturas emitidas.
- **Modificado:** 2026-11-23. Cierre de diseño en el Bloque 4 (arquitecto-python): modelo del dominio, traducción del total impreso y requisitos de la migración. Las propuestas A y B de «Cierre de diseño en el Bloque 4» esperan la aprobación de Borja.
- **Modificado:** 2026-11-29. Borja aprueba que `test_total_facturado_dos_fuentes.py` y `test_exclusion_recalcula.py` pasen al Bloque 6, que construye las herramientas de lectura que suman y excluyen (`total_facturado`, precio habitual) sobre la búsqueda del Bloque 5. `test_historico_solo_lectura.py` es estructural y no necesita base de datos: va en `tests/unit/application/`.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-IN-06, RF-IN-08, RF-IN-09, RF-CO-02, RF-CO-03, RF-CO-04, RN-07, RN-08, RN-F-01, RN-F-02, RN-F-07, RN-F-08, RN-F-13
- **Se cierra en:** Bloque 4. Diseño cerrado el 23/11/2026; falta la verificación de base de datos, que llega con la migración de la fase 2 del bloque.

## Contexto

El usuario importa facturas y presupuestos de antes de usar la app (RF-IN-01). Esos documentos los emitió otro sistema, con su propia numeración, y puede que con varios tipos de IVA en una misma factura.

Fuerzas:

- El histórico es de solo lectura: no se renumera ni se mezcla con la serie emitida por la app (RF-IN-09, RN-F-08).
- Las reglas de las facturas emitidas no aplican al histórico: numeración sin huecos (RN-F-01), inmutabilidad por trigger (RN-F-02), cadena de `BillingRecord` (RN-F-07) y un solo tipo de IVA por factura (RN-F-13). El histórico conserva sus facturas como son.
- Las consultas sí necesitan los dos: total facturado, precio habitual y trabajos parecidos (RF-CO-04, RN-07), citando cada fuente (RF-CO-03).
- Solo cuenta lo revisado y aprobado; excluir un documento lo retira de todo en la misma transacción (RN-08).

## Opciones consideradas

1. **Tablas distintas** (`historical_invoices` y `historical_lines`, separadas de `invoices` e `invoice_lines`); las consultas agregan ambas con el origen marcado.
   - Ventajas: las reglas fiscales de las emitidas no necesitan excepciones; imposible que un documento importado entre en la serie o en la cadena; esquemas libres de adaptarse a cada caso.
   - Inconvenientes: estructuras de línea parecidas en dos sitios; cada consulta agregada debe unir las dos fuentes.
2. **Una sola tabla `invoices` con una columna de origen**
   - Ventajas: una sola consulta para agregar.
   - Inconvenientes: cada regla (numeración, trigger, cadena, tipo único de IVA) necesita una excepción por origen; un error en una de ellas mete histórico en la serie o en la cadena.
3. **Histórico solo como extracciones**, sin tablas normalizadas
   - Ventajas: nada que duplicar.
   - Inconvenientes: agregaciones sobre JSON, sin índices útiles; consultas lentas y frágiles.

## Decisión

Opción 1.

- Al aprobar una extracción (RF-IN-06), sus datos pasan a `historical_invoices` (o `historical_quotes`, si es un presupuesto) y `historical_lines`, enlazados con su `source_documents` para citarlos.
- El histórico no usa `series_counters`, no genera `billing_records` y no tiene los triggers de factura emitida. Solo se puede excluir o borrar, con recálculo en la misma transacción (RN-08).
- Los clientes son comunes a ambos y se deduplican por NIF o por similitud confirmada (RF-IN-08).
- Las consultas agregadas combinan las dos fuentes en un único módulo de persistencia. Cada resultado lleva su origen (emitida por la app o histórico) y el enlace a su documento.
- Las dos fuentes comparten objetos de valor del dominio (`Money`, `Quantity`, `Percentage`), no tablas. El histórico tiene su propia línea (`HistoricalLine`).

El Bloque 2 fija el lado de las facturas emitidas: la serie y la cadena no se enlazan con ninguna tabla ajena. El Bloque 4, que crea `historical_invoices` y `historical_lines` al aprobar extracciones, cierra este ADR con sus migraciones y sus pruebas.

## Consecuencias

- **Positivas**
  - Las garantías fiscales de las emitidas no dependen de filtrar bien el origen.
  - El histórico puede guardar lo que hay en el documento, aunque no cumpla las reglas actuales.
- **Negativas y mitigación**
  - Dos estructuras de línea → mismos objetos de valor y un único conversor por tabla.
  - Olvidar el histórico en una consulta → un solo módulo de agregación con pruebas que incluyen ambas fuentes.
- **Qué haría reconsiderarla**
  - Que las consultas agregadas sean demasiado lentas al unir las dos fuentes.
  - Que la normativa obligue a tratar el histórico importado como parte del sistema de facturación.

## Verificación

**Bloque 2** (lado de las facturas emitidas; el histórico aún no existe):

- `tests/integration/persistence/test_historico_separado.py` (`test_la_serie_y_la_cadena_no_se_enlazan_con_ninguna_tabla_ajena`): desde el catálogo de PostgreSQL, el núcleo fiscal (facturas, líneas, rectificaciones, contadores y cadena de registros) solo apunta a la cuenta, a sus clientes y a sus presupuestos, y solo lo apuntan sus propias tablas y los cobros. Una tabla del histórico o de la ingesta enlazada con él hace fallar la prueba. `@pytest.mark.req("RN-F-08")`, `@pytest.mark.req("RF-IN-09")`.
- `tests/integration/persistence/test_historico_separado.py` (`test_un_registro_de_facturacion_solo_puede_citar_una_factura_de_invoices`): un `BillingRecord` solo puede citar una factura de `invoices`. `@pytest.mark.req("RN-F-08")`.

**Bloque 4** (cierre, con el histórico ya creado):

- `tests/integration/documents/test_historico_no_toca_serie.py`: aprobar una factura histórica numerada «F-2025-0099» no cambia `series_counters` ni el siguiente número de la serie F. `@pytest.mark.req("RN-F-08")`.
- `tests/integration/documents/test_historico_sin_registro.py`: aprobar una factura histórica no genera ningún `BillingRecord`. `@pytest.mark.req("RN-F-08")`.
- `tests/unit/application/test_historico_solo_lectura.py` (estructural, con `ast` e `inspect`): el puerto `HistoricalRepository` solo crea, lee, retira al excluir y reasigna el cliente; sus implementaciones no añaden métodos; el adaptador solo hace `UPDATE` de `customer_id` y solo al reasignar; ningún caso de uso ni endpoint lo modifica (crear, solo al aprobar y en la demo; retirar, solo al excluir; reasignar, nadie hasta que exista la fusión de clientes ya existentes), y fuera del repositorio nadie usa sus tablas. `reassign_customer` se queda: es la modificación que admite la decisión 2 del cierre y el trigger. `@pytest.mark.req("RF-IN-09")`, `@pytest.mark.req("RN-F-08")`.

**Bloque 6** (con las herramientas de lectura que suman las dos fuentes; aprobado por Borja el 29/11/2026):

- `tests/integration/queries/test_total_facturado_dos_fuentes.py`: `total_facturado` suma emitidas e histórico, y cada fuente lleva su origen y su enlace. `@pytest.mark.req("RF-CO-03")`.
- `tests/integration/queries/test_exclusion_recalcula.py`: excluir un documento lo retira de totales, precios y búsqueda en la misma transacción. `@pytest.mark.req("RN-08")`.

## Cierre de diseño en el Bloque 4

### Lo construido en el dominio

- `backend/src/kapataz/domain/documents/historical.py`: `HistoricalInvoice`, `HistoricalQuote`, `HistoricalLine`, `HistoricalVatRow`, `HistoricalShare`, `HistoricalParty` y `historical_from`, que traduce una `Extraction` aprobada.
- `SourceDocument.approve` (`source_document.py`) es el único camino que crea un histórico: recalcula los motivos de revisión, exige que no quede ninguno que bloquee ni ninguno sin aceptar y devuelve el documento aprobado junto con su histórico.
- Solo lectura en el dominio: los tipos son `frozen`, no tienen ningún método público que devuelva otro histórico y no tienen serie, contador, estado fiscal, tipo de factura de la AEAT ni `BillingRecord`. El número es el texto impreso, no un `DocumentNumber`: «F-2025-0099» no es la serie F de la app.
- Corregir un histórico aprobado es excluir el documento, reabrirlo, corregir la extracción y aprobarlo otra vez: se borra el histórico anterior y se crea otro. Ningún camino lo modifica (RF-IN-09).

### Traducción del total impreso

ADR-020 (decisión 4) dejó al Bloque 4 traducir el `total` impreso (base + cuota − retención de IRPF) a los importes del dominio. Decisión:

- **Se guarda lo impreso, por filas:** cada fila del desglose de IVA (tipo, base y cuota), la retención de IRPF y la de garantía (importe y, si consta, tipo), el total impreso (`printed_total`) y el líquido impreso (`printed_amount_due`).
- **Los importes del dominio se derivan, con los nombres de `InvoiceTotals`,** para que las consultas traten igual las dos fuentes:
  - `base` y `tax`: suma de las filas;
  - `total_amount` = base + cuota, el ImporteTotal de la AEAT;
  - `collectible` = `total_amount` − IRPF, que equivale al total impreso;
  - `amount_due` = `collectible` − garantía, que equivale al líquido impreso.
- **Si el total impreso no cuadra** y el usuario lo aprobó manteniéndolo («Mantener el total tal como está»), `printed_total` ≠ `collectible` (`matches_printed_total` es falso). Las consultas usan los importes derivados, porque base y cuota son lo que se declaró y lo que respalda cada fila; la cita al documento enseña lo impreso.
- No se reutiliza `InvoiceTotals`: su `TaxBreakdown` exige un `TaxRate`, la lista cerrada de lo que la app emite, y un 18 % de una factura de hace años no cabe. Por lo mismo, el tipo de IVA del histórico es un `Percentage`.

### Decisiones del cierre, dentro de la decisión aceptada

1. **Un histórico por documento:** `source_document_id` es único en el histórico. Un documento reabierto y aprobado otra vez crea un histórico nuevo después de borrar el anterior.
2. **Enlace con el cliente:** `customer_id` se fija al aprobar (RF-IN-08: el cliente existente con ese NIF o uno nuevo). Una fusión de clientes confirmada después solo puede cambiar `customer_id`; nada más del histórico es modificable.
3. **El NIF del papel es texto:** `HistoricalParty.tax_id` guarda lo impreso, válido o no; para enlazar se usa `valid_tax_id`. Así un NIF mal impreso y aceptado en la revisión no se pierde.
4. **Lo que el histórico necesita para existir** (número, fecha, nombre del cliente, al menos una línea con concepto e importe, al menos una fila con base y cuota, total, e importe de toda retención con tipo) bloquea la aprobación con el motivo `falta_dato` mientras falte. El resto, como el NIF o el domicilio, puede faltar.

### Propuestas aprobadas por Borja (23/11/2026)

- **A. Presupuestos importados.** La ingesta importa facturas y presupuestos (§1.3, RF-IN-02, RF-IN-03), y RF-PR-02 usa los presupuestos parecidos del histórico. La decisión de este ADR solo nombra `historical_invoices`, y meter un presupuesto importado en `quotes` lo mezclaría con la serie P y con los presupuestos pendientes de respuesta (RF-CO-04). Propuesta: `HistoricalQuote` en el dominio (ya escrito, con los mismos importes que `HistoricalInvoice` y `valid_until` en lugar de `due_date`) y una tabla `historical_quotes` con las mismas reglas de solo lectura. Sus líneas y filas de IVA irían en `historical_lines` y `historical_vat_rows` con dos claves foráneas excluyentes (`CHECK (num_nonnulls(historical_invoice_id, historical_quote_id) = 1)`), para no duplicar las tablas de líneas.
- **B. Objetos de valor compartidos.** Donde la decisión dice «Las dos fuentes comparten objetos de valor del dominio (`LineItem`, `Money`)», se propone «comparten `Money`, `Quantity` y `Percentage`». `LineItem` recalcula la base de la línea, que en el histórico es impresa y puede haberse aceptado sin cuadrar; exige precio y cantidad, que una partida alzada no trae, y lleva marcas de la emisión (material, fuera de obra, origen) que un documento ajeno no tiene. `HistoricalLine` es la línea del histórico.

### Qué necesita la migración de la fase 2

Importes en céntimos `INTEGER` y porcentajes en `numeric(5,2)` (ADR-009); `tenant_id` y política RLS en cada tabla (ADR-024), y claves foráneas compuestas con `tenant_id`, como en el núcleo fiscal.

- **`source_documents`:** `filename`, `content_hash char(64)` con `UNIQUE (tenant_id, content_hash)` (RF-IN-07), `status`, `kind`, `text_source`, `discarded_as`, `failure`, `suspicious_content` (`jsonb`, lista de `{source, page}`), `uploaded_at`, `approved_at` y `current_extraction_id`. La clave del fichero en `FileStoragePort` no se guarda: se deriva de la cuenta, el espacio de ficheros y el id del documento, nunca del nombre (Borja, 24/11/2026). `CHECK` con los invariantes de `SourceDocument`: `status = 'discarded'` si y solo si hay `discarded_as` y `kind = 'otro'`; `status = 'failed'` si y solo si hay `failure`; `status = 'approved'` si y solo si hay `approved_at`; extracción vigente en `needs_review`, `ready`, `approved` y `excluded`, y en ningún otro estado. Ajuste aprobado por Borja el 25/11/2026 (migración 0011): también se excluyen un `failed` y un `discarded`; el excluido conserva exactamente una de las tres cosas (extracción, `failure` o `discarded_as`), y fuera de `excluded` cada una va solo con su estado.
- **`extractions`:** `origin` (`model`, `review`), `kind` y `created_at`. Solo se insertan: la del modelo y cada corrección son filas nuevas (RF-IN-06), y la del modelo queda para medir RNF-06 y RF-IN-04.
- **`extraction_fields`:** `path` (la ruta de `Extraction.fields`, única por extracción), `value` en texto canónico (importe con dos decimales y punto, fecha ISO, `true` o `false`), `confidence` (`high`, `medium`, `low`) y la posición opcional (`page`, `x0`, `top`, `x1`, `bottom`: todas o ninguna).
- **`historical_invoices`** (y `historical_quotes`): `source_document_id` único, `customer_id`, `number`, `issue_date`, `due_date` (o `valid_until`), emisor y cliente impresos (nombre, NIF y domicilio), `reverse_charge`, retención de IRPF y de garantía (tipo e importe), `printed_total_cents`, `printed_amount_due_cents` y `approved_at`. Ninguna columna `series`, ningún contador y ningún enlace con `billing_records`.
- **`historical_vat_rows`** (nueva): tipo (nulo con inversión del sujeto pasivo), base y cuota, únicas por documento y tipo. El histórico puede traer varios tipos en una factura (RN-F-13), y una columna por importe no basta.
- **`historical_lines`:** posición, concepto, cantidad (`numeric(9,3)`), unidad, precio, descuento, importe y tipo de IVA; solo el concepto y el importe son obligatorios.
- **Triggers** (código `KZF08`, por RN-F-08):
  - un `UPDATE` de `historical_invoices` o `historical_quotes` falla salvo que solo cambie `customer_id`;
  - un `UPDATE` de `historical_lines` o `historical_vat_rows` falla siempre;
  - un `INSERT` en el histórico exige que su documento sea de la misma cuenta, esté `approved` y sea de la clase de la tabla (`factura` o `presupuesto`);
  - un `UPDATE` de `extractions` o `extraction_fields` falla siempre;
  - `TRUNCATE` falla con `KZF00`, como en el núcleo fiscal.

  El `DELETE` del histórico queda permitido: es la exclusión de RN-08, en la misma transacción que el paso del documento a `excluded`.

### Verificación del cierre

En verde, en el dominio (`backend/tests/unit/domain/`):

- `test_historical.py`: traducción del total, varios tipos e inversión por filas, líneas impresas y calculadas, solo lectura (inmutable, sin métodos públicos, sin serie, estado ni registro) y datos obligatorios. `req("RF-IN-09")`, `req("RN-F-08")`.
- `test_source_document.py`: estados, matriz de transiciones, aprobación bloqueada o con motivos aceptados, exclusión y reapertura. `req("RF-IN-06")`, `req("RN-08")`.

Pendientes, con la migración de la fase 2 (`backend/tests/integration/documents/`), además de las tres pruebas del Bloque 4 de «Verificación»:

- `test_historico_trigger_solo_lectura.py`: un `UPDATE` por SQL directo de cualquier columna del histórico salvo `customer_id`, o de una línea o una fila de IVA, falla con `KZF08`. `req("RF-IN-09")`, `req("RN-F-08")`.
- `test_historico_alta_atada.py`: no se inserta un histórico de un documento sin aprobar, de otra cuenta o de otra clase. `req("RN-F-08")`.
- `test_documento_duplicado_sql.py`: el mismo `content_hash` en la misma cuenta falla y en otra cuenta pasa. `req("RF-IN-07")`.
- `test_extracciones_solo_insercion.py`: una extracción y sus campos no se modifican. `req("RF-IN-06")`.
- La prueba de RLS de la arquitectura (§5.4) incluye las tablas nuevas, y `test_historico_separado.py` sigue en verde con ellas creadas.
