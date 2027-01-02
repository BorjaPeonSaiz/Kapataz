# ADR-036 — Compras separadas de las ventas y precio de coste

- **Estado:** Aceptado
- **Fecha:** 2026-12-23
- **Decide:** hilo principal (aprueba: Borja)
- **Requisitos relacionados:** RF-IN-02, RF-IN-03, RF-IN-05, RF-IN-06, RF-CM-01, RF-CM-02, RF-CM-03, RF-CM-04, RF-CF-03, RN-06, RN-07, RN-08, RN-10, RN-14, RN-15, RN-16 (ADR-017, ADR-023, ADR-024, ADR-030)
- **Se cierra en:** Bloque 9b
- **Modificado:** 2026-12-25. Revisión del PR de las fases 1 a 3b (aprobado por Borja): un NIF del emisor que no se reconoce en un documento de proveedor es «emisor dudoso»; los abonos y la unidad en el precio de coste; el total comprado es base más cuota; el precio unitario pasa a cuatro decimales en la fase 4. Sigue aceptado.
- **Modificado:** 2026-12-26. Cierre de la fase 4 (aprobado por Borja): un documento propio cuyo destinatario tiene el NIF del profesional también es «emisor dudoso» (S9b-18). Sigue aceptado.
- **Modificado:** 2026-12-26. Fase 6 (aprobado por Borja): un documento propio sin el NIF del cliente tampoco admite la confirmación rápida (S9b-32). Sigue aceptado.

> Recoge las decisiones D4 (compras aparte, con un ADR propio) y D5 (el precio de coste es el último de cada proveedor) de la [propuesta 01](../propuestas/01-fotos-y-compras.md), aprobadas por Borja el 16/12/2026. El detalle se escribe en la fase 1 del bloque y se revisa en la fase 2, al programarlo. Lo que no venía en la propuesta está en «Decisiones de la fase 1», confirmadas por Borja el 23/12/2026.

## Contexto

Hasta el Bloque 9, la ingesta solo guarda lo que emite el profesional. Las facturas y los albaranes de un proveedor se reconocen y se descartan con su motivo (`OtherDocumentKind.SUPPLIER_INVOICE` y `SUPPLIER_DELIVERY_NOTE`). El Bloque 9b los guarda para responder cuánto se ha comprado y a cuánto sale un material.

Fuerzas:

- **Una compra tomada por venta es el error más dañino.** Falsea lo facturado (RF-CO), el precio habitual (RN-07) y los precios que propone el agente (RN-06), que acaban en presupuestos para clientes.
- **Los documentos de un proveedor no tienen la forma de los propios.** Un albarán puede no llevar precios; un abono lleva importes negativos; un proveedor puede no tener NIF español (una tienda de otro país de la UE).
- **El mismo NIF puede ser cliente y proveedor.** Un almacén al que el electricista compra material y al que también le hace una instalación.
- **Muchos proveedores son autónomos**, con nombre y NIF personales: son datos personales, como los de los clientes (RN-11, RNF-17).
- **Solo cuenta lo confirmado, y excluir retira de todo** en la misma transacción (RN-08).

## Opciones consideradas

1. **Tablas propias para las compras** (`suppliers`, `purchase_documents`, `purchase_lines`, `purchase_vat_rows`), aparte del histórico de ventas y de las facturas emitidas.
   - Ventajas: ninguna consulta de ventas puede sumar una compra por un filtro olvidado; el esquema admite lo que el histórico no (líneas sin precio, negativos, NIF extranjero) sin relajar las restricciones del histórico.
   - Inconvenientes: una tercera estructura de documento y de línea; un módulo de consultas más.
2. **El histórico con una columna de dirección** (venta o compra) en `historical_invoices` y `historical_lines`.
   - Ventajas: reutiliza tablas, conversor y pantallas.
   - Inconvenientes: cada consulta de ventas (total facturado, precio habitual, trabajos parecidos, propuestas de precio) depende de filtrar bien la dirección. Es el mismo riesgo que ADR-017 rechazó al separar el histórico de las emitidas. Además, los `CHECK` del histórico (precio obligatorio, importes no negativos) necesitarían excepciones por dirección.
3. **Los proveedores como clientes con un rol.**
   - Ventajas: una sola deduplicación por NIF.
   - Inconvenientes: un NIF que es las dos cosas obliga a una fila con dos papeles; las búsquedas de clientes del agente y de la pantalla tendrían que excluir proveedores siempre.

## Decisión

Opción 1, con los proveedores en su propia tabla.

### Clases de compra (`PurchaseKind`)

| Clase | Documento | Total comprado (RN-16) | Precio de coste (RF-CM-04) |
|---|---|---|---|
| `invoice` | Factura del proveedor; un abono es una factura con importes negativos | Suma; el abono resta | «Pagado» |
| `delivery_note` | Albarán | Nunca: la misma compra llega después en la factura | «Pagado», solo si la línea trae precio |
| `offer` | Presupuesto o tarifa del proveedor | Nunca | «Oferta» |

La clasificación de la ingesta (RF-IN-02) pasa a tener tres clases nuevas en `DocumentKind`, una por cada una de estas. `OtherDocumentKind` deja de tener las dos de proveedor, que eran motivos de descarte. Un documento ya descartado como factura o albarán de proveedor se recupera con «No es esto: reclasificar» (`docs/05` §6), sin volver a subirlo: se vuelve a extraer con su clase nueva.

### ¿Propio o de un proveedor? (RN-14)

No lo decide solo el clasificador. Una función pura del dominio (`domain/documents`) compara, ya normalizados, el NIF del emisor y el del destinatario que se han extraído con el NIF del profesional («Mis datos», Bloque 8):

| Clase propuesta | Coincide | Va a revisión con «emisor dudoso» |
|---|---|---|
| Propia (factura o presupuesto) | El emisor tiene el NIF del profesional y el destinatario, otro o ninguno | El NIF del emisor no se lee o es otro, o el destinatario también tiene el del profesional |
| De un proveedor | El emisor tiene otro NIF, español válido o NIF-IVA de la UE, y el destinatario, si consta, el del profesional | El NIF del emisor no se lee, es el del profesional o no es ninguno de esos dos, o el destinatario tiene otro NIF |
| Cualquiera | | El profesional no tiene NIF registrado |

- Es un motivo de revisión más (`ReviewReasonCode.UNCERTAIN_ISSUER`), que impide la confirmación rápida (RF-IN-06). Lo resuelve el usuario al elegir la clase en la revisión; elegirla es la decisión, sin una casilla aparte.
- Un NIF del emisor que no es español válido ni un NIF-IVA de la UE, con el formato de su país, puede ser el del profesional mal leído por el OCR, y por eso es dudoso. También lo es el de un proveedor de fuera de la UE: el usuario lo confirma en la revisión.
- Nadie se factura a sí mismo: un documento propio dirigido al profesional puede ser una compra con los NIF mal leídos o preparada para pasar por venta.
- El documento no cuenta en ningún sitio, ni como venta ni como compra, hasta que se confirma.
- Un albarán sin NIF del destinatario no es dudoso por eso: muchos no lo llevan.

### Tablas (migración de la fase 2)

- **`suppliers`:** nombre, NIF (opcional), `tax_id_type` y `tax_id_country`, como en `customers`, pero aquí sí se admite un NIF extranjero, porque no se emite nada a un proveedor. Dirección opcional. Único por cuenta y NIF cuando existe. Se crean al confirmar una compra y se deduplican como los clientes (RF-IN-08): por NIF y, si no hay, con una fusión que propone la revisión y confirma el usuario.
- **`purchase_documents`:** clase, proveedor, número, fecha, retención si consta y total impreso, en céntimos enteros (ADR-009), que pueden ser negativos. La base y la cuota no son columnas: se suman del desglose, como en el histórico. Una por documento fuente (`source_document_id` único).
- **`purchase_lines`:** posición, concepto, referencia del artículo, cantidad, unidad, precio unitario, descuento e importe. Precio e importe pueden faltar (albaranes). El precio unitario se guarda en euros con cuatro decimales (`numeric(12, 4)`, migración 0030), porque los proveedores imprimen precios como 0,1234 €/m; en el dominio es `UnitPrice`, que no redondea al construirse.
- **`purchase_vat_rows`:** desglose por tipo de IVA (base y cuota).
- Todas con `tenant_id`, RLS (ADR-024) y claves foráneas compuestas con `tenant_id`, como el histórico. De solo lectura: un trigger impide `UPDATE` salvo el enlace al proveedor tras una fusión, y solo se borran al excluir el documento (RN-08), en la misma transacción.

### Precio de coste (D5)

- **Qué es:** por cada proveedor y unidad, el último precio unitario de un concepto, sin IVA y con el descuento de la línea aplicado, con su fecha, su clase («pagado» u «oferta») y su documento. Sin mediana: interesa lo que cuesta hoy. A igual fecha, el último confirmado.
- **La unidad** se compara en su forma normalizada, como en el precio habitual (ADR-023): «m», «ml» y «M.» son la misma. Se enseña la impresa.
- **Un abono no es un precio:** una línea con el precio o el importe en negativo no fija el precio de coste.
- **«El mismo concepto»:** la misma regla que el precio habitual (ADR-023, «Cierre en el Bloque 7»): las líneas que contienen todas las palabras pedidas, con la búsqueda de texto en español sin acentos. Si se pide por referencia de artículo, la referencia exacta.
- **No se guarda:** se calcula al consultar, así que excluir un documento lo retira en la misma transacción (RN-08).
- **Interno (RN-15):** solo lo devuelve la herramienta `precio_de_coste`, en el chat. Ningún renderizador de PDF ni esquema de presupuesto o factura lo recibe. El editor de presupuestos no lo enseña hasta después de la 1.0.0 (D6).

### Total comprado (RN-16)

Suma de las compras de clase `invoice` cuya fecha cae en el periodo: base, cuota y total, que es base más cuota («Decisiones de la fase 1», 4) y no el total impreso, con los abonos restando. Se agrupa por proveedor o por mes si se pide. Cada cifra lleva los documentos que la forman (RF-CM-03).

### Lo que las compras no tocan

- No crean clientes, no entran en `chunks` ni en la búsqueda de trabajos parecidos, no son muestras de `precio_habitual` ni sugerencias del catálogo, y no usan series, contadores ni la cadena de registros de facturación.
- Las consultas de ventas (`total_facturado`, `ranking_clientes`, `precio_habitual`, `buscar_trabajos_similares`, `pendientes_de_cobro`) no leen ninguna tabla de compras. Las de compras viven en su propio módulo de persistencia.

### Seudonimización

Los proveedores entran en el diccionario de la cuenta como `[PROVEEDOR_n]` (`AliasKind.SUPPLIER`, que ya existe) en la ingesta y en el chat. RNF-17 se amplía a sus nombres y NIF (ADR-030).

## Consecuencias

- **Positivas**
  - Lo facturado, el precio habitual y las propuestas de precio no pueden incluir una compra sin cambiar una consulta de otro módulo.
  - El esquema guarda lo que trae un documento de proveedor sin relajar el del histórico.
- **Negativas y mitigación**
  - Tercera estructura de línea → los mismos objetos de valor (`Money`, `Quantity`, `Percentage`) y un conversor por tabla, como en ADR-017.
  - Más motivos de revisión con «Mis datos» sin NIF → la revisión dice cómo resolverlo («Añade tu NIF en Mis datos»), y el asistente de primer arranque (Bloque 10) lo pide.
  - Confundir «lo que me ha facturado Pérez» con «lo que le he facturado a Pérez» → herramientas con nombres y descripciones distintas, y pares de preguntas así en el dataset de RNF-07 (`docs/04`).
- **Qué haría reconsiderarla**
  - Un libro de gastos con IVA deducible (§1.4), que podría pedir otra forma de guardar las compras.
  - Que la comprobación por NIF mande a revisión demasiados documentos legítimos en la medida del bloque.

## Decisiones de la fase 1 (confirmadas por Borja el 23/12/2026)

Puntos que no venían en la propuesta y que se fijaron al escribir este ADR. Borja los confirmó tal como están.

1. Con el profesional sin NIF registrado, todo documento va a revisión con «emisor dudoso», también los propios. Hoy, sin «Mis datos», una factura propia no se marca por eso.
2. El albarán cuenta como «pagado» en el precio de coste (lo dice RF-CM-04), aunque todavía no se haya facturado.
3. El precio de coste es neto de descuento y sin IVA, por proveedor y unidad.
4. El total comprado no resta la retención de IRPF que pudiera traer una factura de un proveedor profesional: es base más cuota, como `total_amount` en las emitidas.
5. Reclasificar un descartado vuelve a extraerlo con Claude, así que consume del límite de IA (ADR-028).

## Lo que fijó la fase 4 (migraciones 0030 y 0031)

Concreta la decisión sin cambiarla:

- **La clase elegida se recuerda** (`source_documents.kind_chosen`). La duda del emisor se guarda con su causa (`issuer_doubt`), se vuelve a calcular en cada corrección y desaparece si los NIF casan o si el usuario elige la clase, aunque sea la misma. Un `CHECK` impide que un documento dudoso esté listo o aprobado. Rescatar un descartado no cuenta como elegirla: aún no se han leído los NIF, así que, si después no casan con la clase indicada, el emisor es dudoso (S9b-17).
- **El NIF del profesional se lee al registrar la extracción,** en la misma transacción. Se compara otra vez al abrir, corregir, reabrir y aprobar el documento, por si «Mis datos» ha cambiado o el documento es anterior a la 0030 (S9b-19).
- **RN-08 con dos salidas:** un documento aprobado tiene su histórico, si es propio, o su compra, si es de un proveedor, y nunca las dos (`KZF08`). Una compra solo nace de un documento aprobado de su clase.
- **Qué se exige para confirmar:** una factura de compra lleva proveedor, número, fecha, desglose, total e importe en cada línea; si una línea no imprime importe, lo calcula el dominio con la cantidad, el precio y el descuento. Un albarán o una oferta, solo proveedor, fecha y concepto.
- **Un abono** cuadra con el precio impreso en positivo o en negativo, porque el que manda es el importe.
- **Las compras no se indexan** para la búsqueda de trabajos parecidos.
- **Los descartados como factura o albarán de proveedor antes de la 0030** pasan a «desconocido»: ya no es un motivo de descarte. Se recuperan indicando la clase.
- **Posible duplicado (RF-IN-05):** mismo emisor (su NIF o, si no se ha leído, su nombre), número y fecha que otro documento de la cuenta, sin mirar la clase. Cuentan los aprobados y, de los que siguen en revisión, los que se subieron antes: de dos iguales, avisa el segundo. Se busca al extraer, corregir, reabrir y aprobar, y también al abrir el detalle. Si en uno se lee el NIF y en el otro solo el nombre, no se encuentran: es un límite conocido. No bloquea: se acepta con «No es el mismo». El contador del listado es el del último guardado: si el otro se excluye, se corrige al abrir o aprobar este.
- **Confirmación rápida (RF-IN-06):** solo un PDF con texto y sin ningún motivo, tampoco informativo. Una compra sin el NIF del proveedor tampoco: crearía o enlazaría uno solo por el nombre (S9b-23). Un documento propio sin el NIF del cliente, tampoco, por lo mismo: se abre en la revisión, donde sale la propuesta de fusión (RF-IN-08, S9b-32). El servidor lo comprueba otra vez al aprobar.
- **El total del listado** suma solo facturas del proveedor y el periodo pedidos, aunque se filtre por otra clase (RN-16). La base de datos suma el desglose de cada factura, y una prueba compara el total con `purchase_totals`.
- **Los proveedores entran en el diccionario de seudónimos** (ADR-030), con un tope de 10 000 como los clientes. `UnitOfWorkAccountDictionary` recibe por eso una `PurchaseUnitOfWork`.

## Lo que fijó la fase 6 (migración 0032)

Concreta la decisión sin cambiarla:

- **Puerto aparte** (`PurchaseQueries`, en `PurchaseUnitOfWork`): los ejecutores de ventas no pueden leer compras ni al revés (RN-14). El de compras solo lo montan los tres ejecutores de lectura.
- **`total_comprado`** suma facturas y resta abonos, con el mismo tope de 5.000 documentos que `total_facturado`: por encima no da un total parcial, pide acotar. Se desglosa por proveedor, mes, trimestre o año, con un máximo de 50 proveedores; el total los cuenta a todos y `hay_mas_grupos` avisa si falta alguno. Cita como mucho 50 facturas y avisa si hay más.
- **`precio_de_coste`** busca primero la referencia exacta del artículo y, si no hay ninguna, las líneas con todas las palabras del concepto. Mira las 500 líneas valoradas más recientes (un albarán sin precios no ocupa sitio) y enseña como mucho 20 precios, uno por proveedor y unidad; si se queda algo fuera, lo dice (`hay_mas`). Cada precio va con su fecha, si es pagado u oferta, y su documento. Si ese proveedor tiene otro artículo que también encaja, lo dice (`hay_otros_articulos`).
- **Precios de hasta cuatro decimales** («0,1234 €»): el marcador de cifras y la comprobación de lo que escribe el modelo los admiten igual que los importes (RN-02).
- **Referencias propias para el modelo:** `v1` es un proveedor y `m1`, una compra. Ninguna herramienta de escritura las admite, así que una compra no puede ser el origen de los precios de un presupuesto (RN-15).
- **El coste es interno también en el texto:** el prompt (versión 5) prohíbe escribirlo en una propuesta y el servidor lo comprueba (`proposal_texts.py`). En el asunto, la descripción, los conceptos y las unidades de un presupuesto o una factura rechaza los marcadores de cifras, los importes con moneda que no haya escrito el usuario y las cifras sin moneda que sean un precio de coste consultado en ese turno. **Límite:** no detecta un coste sin moneda consultado en un turno anterior ni uno escrito con letras; la tarjeta enseña el texto antes de confirmar.
- **Datos ocultos en la búsqueda:** si `concepto` llega con un seudónimo de nombre, se restituye. Una referencia de artículo con forma de teléfono o de NIF no se restituye (P-06): la herramienta dice que no puede buscarla, en vez de responder que no hay compras.
- **Sospechosos:** un proveedor cuenta como sospechoso si alguna de sus compras lo es, como los clientes. Tras un resultado así no se propone nada en la conversación (ADR-019).
- **Fuentes en el chat:** una compra enlaza a su documento con su clase, su proveedor y la insignia «Compra» (`docs/06`, CA-CH-24b).

## Lo que fijó la fase 7

Concreta la decisión sin cambiarla:

- **Red de textos de una propuesta (RN-15; S9b-41, R9b-56):** un precio de coste del turno también se reconoce redondeado a dos o tres decimales, pegado a otra cosa («PVP12,50», «3x12,50») o con apóstrofo decimal («12'50»). Una cifra seguida de una medida (mm, cm, W, kW o %) no se toma por un precio: «tubo de 20 mm» entra aunque el tubo cueste 20 €. **Límites que se suman a los de la fase 6:** no detecta un precio en céntimos («85 céntimos»), con otro redondeo, ni una cifra de `total_comprado` sin moneda.
- **Barrera de las tablas (S9b-42):** el contrato de import-linter incluye el catálogo y la persistencia de ventas, y una prueba estructural (`test_compras_separadas_de_las_ventas.py`) comprueba que solo los módulos de compras usan sus tablas, porque el contrato no ve ni las filas ni el SQL de texto.

## Precisiones de la fase 7a del Bloque 10 (02/01/2027, migración 0041)

Concreta la decisión sin cambiarla. Un proveedor ya se puede corregir, fusionar con otro y borrar (`docs/11` §6.3).

- **Una compra sigue sin cambiar:** fusionar solo reasigna su `supplier_id`, que es lo que ya dejaba el trigger. El total comprado no varía.
- **Borrar, solo sin compras.** Lo comprueba el caso de uso y lo impide la clave foránea.
- **Carreras con una aprobación:** fusionar y borrar bloquean la fila del proveedor antes de mirar sus compras, y esperan a la que se esté aprobando. Si el proveedor desaparece después de que la aprobación lo haya elegido, esta falla con `409 datos-modificados`, el documento sigue en revisión y se puede repetir.
- **Los datos anteriores salen del diccionario de seudónimos** (ADR-030) al corregirlo o fusionarlo, como los de un cliente renombrado: desde entonces solo los tapan los formatos de NIF y el reconocimiento de nombres. Se resolverá guardando los anteriores (S10-54, `docs/pendientes.md`; Borja, 02/01/2027).

## Verificación

Pruebas que se escriben en el bloque:

- Dominio: la tabla de «propio o de proveedor», con todos sus casos y con hypothesis sobre la normalización del NIF (`req("RN-14")`); el precio de coste, el último por proveedor y unidad, sin mediana (`req("RF-CM-04")`); el total comprado solo con facturas y con el abono restando (`req("RN-16")`).
- Integración con PostgreSQL: una factura de compra confirmada no cambia `total_facturado`, `precio_habitual` ni la propuesta de precio de una línea (`req("RN-14")`); excluirla la retira del total comprado y del precio de coste en la misma transacción (`req("RN-08")`); RLS y acceso desde otra cuenta en las cuatro tablas (`req("RN-10")`); el trigger de solo lectura.
- Arquitectura: ningún renderizador de PDF ni esquema de presupuesto o factura importa el módulo de compras (`req("RN-15")`), comprobado con import-linter o con una prueba estructural.
- Medida del bloque: cero compras guardadas como ventas en el dataset, con el LLM falso para las reglas del servidor (propuesta 01, §7).
