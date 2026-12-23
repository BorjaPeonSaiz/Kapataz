# Propuesta 01 — Fotos de documentos y compras a proveedores

- **Estado:** aprobada por Borja el 16/12/2026, con las recomendaciones D1 a D8. Es el Bloque 9b del plan maestro. La especificación y los ADR cambiaron en la fase 1 del bloque (23/12/2026): ADR-036 y `docs/10-diseno-compras.md`.
- **Fecha:** 16/12/2026
- **Origen:** petición de Borja del 16/12/2026: subir cualquier factura, presupuesto o documento de precios, propio o de un proveedor, en PDF o con una foto; que la app lo identifique y lo guarde donde toca, con confirmación justo antes de guardar.

## 1. Resumen

Hoy solo se importan PDF, y solo cuentan las facturas y los presupuestos que emite el profesional. Lo de los proveedores se reconoce y se descarta (RF-IN-02).

Se propone:

1. **Admitir fotos.** Se convierten en PDF en nuestro servidor y siguen el camino de los escaneados: OCR, seudonimización, extracción y revisión. A Claude sigue llegando solo texto (RN-11).
2. **Guardar las compras.** Facturas, albaranes, presupuestos y tarifas de proveedores, en tablas propias, separadas de las ventas.
3. **Confirmar antes de guardar.** Con un toque si todo cuadra; con la revisión completa si algo falla.
4. **Consultar lo comprado en el chat:** cuánto se ha comprado a un proveedor y a cuánto sale un material.

Es un bloque nuevo, el 9b, entre el 9 (voz) y el 10. Por número de fases se parece al Bloque 7 y retrasa la 1.0.0 en esa medida.

## 2. Decisiones

Aprobadas por Borja el 16/12/2026, todas según la recomendación.

| # | Pregunta | Decisión |
|---|---|---|
| D1 | ¿Cuándo? | Bloque nuevo «9b», tras la voz. No renumera los demás, que están citados en los ADR y en `docs/pendientes.md`. |
| D2 | ¿Qué queda fuera de la versión 1? | Tiques, libro de gastos, IVA deducible, pagos a proveedores y tarifas en Excel o de más de 50 páginas. |
| D3 | ¿Cuándo basta la confirmación de un toque? | Con PDF digitales sin ningún motivo de revisión, también los propios. Las fotos y los escaneados pasan siempre por la revisión completa, al menos hasta medir su acierto. |
| D4 | ¿Las compras, junto al histórico de ventas o aparte? | Aparte, con un ADR nuevo (036). Evita que una compra sume como venta. |
| D5 | ¿Cómo se da el precio de coste? | El último de cada proveedor, con su fecha y su documento. Sin mediana: interesa lo que cuesta hoy. |
| D6 | ¿Se enseña el coste en el editor de presupuestos? | Todavía no. Primero en el chat; el editor, después de la 1.0.0. Nunca en el PDF del cliente. |
| D7 | ¿Se corrige la perspectiva de la foto de forma automática? | Empezar sin ello y medir. Hacerlo bien pide una dependencia nueva (OpenCV), que se consultaría entonces. |
| D8 | ¿Quién hace fotos reales de prueba? | Borja: unas 20 fotos de documentos **sintéticos** impresos, con su móvil. Las fotos simuladas no bastan para decidir. |

## 3. Cómo funciona para el usuario

1. En «Documentos» elige «Subir PDF» o «Hacer foto». No dice qué es.
2. Si la factura tiene varias hojas, añade una foto por hoja, las ordena y las sube como un solo documento.
3. La app la lee en segundo plano y la identifica: «Factura de compra · Suministros Pérez · 12/11/2026 · 184,30 €».
4. El usuario confirma, cambia el tipo, corrige los datos o la descarta.
5. Solo al confirmar se guarda y empieza a contar (RN-08).

Si la foto no se lee bien, se avisa en la lista con «Repite la foto», en lugar de enseñar datos dudosos. El aviso llega al terminar la lectura, no al disparar.

En el chat, un botón para adjuntar lleva a esta misma pantalla. El agente no importa documentos por su cuenta: la identificación la hace el clasificador de la ingesta, y la confirmación es la de RF-IN-06, no una `PendingAction`.

### Dónde va cada documento

| Documento | Destino | Cuenta para |
|---|---|---|
| Factura propia | Histórico de ventas, como hoy | Facturado, precio habitual, trabajos parecidos |
| Presupuesto propio | Histórico de ventas, como hoy | Trabajos parecidos |
| Factura de proveedor | Compras | Total comprado y precio de coste |
| Albarán de proveedor | Compras | Precio de coste, si trae precios. Nunca suma en el total comprado |
| Presupuesto o tarifa de proveedor | Compras | Precio de coste, marcado como «oferta» y no como «pagado» |
| Tique, carta, parte de trabajo, hoja de pedido | Se descarta con su motivo, como hoy | Nada |

El albarán no suma porque la misma compra llega después en la factura: contarla dos veces inflaría el total.

### ¿Propio o de proveedor?

Es el error más dañino: una compra tomada por venta falsea lo facturado y los precios. Por eso no lo decide solo el modelo:

- El servidor compara el NIF del emisor y el del destinatario con el del profesional.
- Si el resultado contradice al clasificador, o el NIF no se lee, el documento va a revisión y lo decide el usuario.
- **Dependencia:** hace falta que el profesional tenga su NIF registrado, y hoy no hay pantalla para ello (RF-CF-01, Bloque 10). El Bloque 8 también necesita esos datos para emitir (RN-F-06). Conviene resolverlo en su fase 1; si no, entra aquí.

## 4. Cambios en la especificación

### Requisitos que cambian

| ID | Cambio propuesto |
|---|---|
| RF-IN-01 | El usuario puede importar PDF, **o fotos en JPEG o PNG**, arrastrándolos en el portátil, seleccionándolos **o haciendo la foto** desde el móvil. **Varias fotos pueden formar un solo documento.** |
| RF-IN-02 | Se clasifica como factura o presupuesto **propios; factura, albarán, presupuesto o tarifa de proveedor;** u otro. Solo se descarta lo último, con un motivo visible. |
| RF-IN-03 | Se añade: **en los documentos de proveedor, el proveedor (nombre y NIF) y, si consta, la referencia del artículo.** |
| RF-IN-05 | Se añaden dos motivos de revisión: **posible duplicado** (mismo emisor, número y fecha que otro documento) y **emisor dudoso** (no está claro si es propio o de un proveedor). |
| RF-IN-06 | El documento cuenta cuando el usuario lo confirma. **Si no tiene motivos de revisión y es un PDF con texto, puede confirmarlo desde un resumen; en los demás casos, en la pantalla con el original al lado.** |
| RF-CF-03 | La exportación incluye **las compras y los proveedores**. |
| RF-MO-02 | Se añade la foto de documentos a las funciones del móvil. |
| §1.4 | «Fotos de tiques» pasa a «Tiques y libro de gastos»: la captura ya existiría. |

RF-IN-07 no cambia, pero no basta para las fotos: dos fotos de la misma factura son ficheros distintos. De ahí el motivo «posible duplicado».

### Requisitos nuevos: compras (RF-CM)

| ID | Requisito |
|---|---|
| RF-CM-01 | El usuario ve sus compras por proveedor, tipo y periodo, con el documento original. |
| RF-CM-02 | Los proveedores se crean al confirmar una compra y se deduplican como los clientes (RF-IN-08). |
| RF-CM-03 | El agente responde cuánto se ha comprado, por proveedor y periodo, solo con facturas de compra y citándolas. |
| RF-CM-04 | El agente responde el precio de coste de un concepto: el último de cada proveedor, con su fecha, si es pagado u oferta, y su documento. |

### Reglas nuevas

| ID | Regla |
|---|---|
| RN-14 | Las compras y las ventas no se mezclan: un documento de proveedor no suma en lo facturado, no es muestra del precio habitual (RN-07) ni origen de un precio propuesto (RN-06). |
| RN-15 | El precio de coste es información interna: no aparece en ningún documento para el cliente. |
| RN-16 | Solo las facturas de compra suman en el total comprado; los albaranes, presupuestos y tarifas, no. Un abono del proveedor resta. |

### Historias nuevas

| ID | Historia |
|---|---|
| HU-22 | Como autónomo de oficio, quiero hacer una foto a una factura en papel y que la app la lea, para no tener que escanearla ni copiarla. |
| HU-23 | Como autónomo de oficio, quiero guardar lo que compro a mis proveedores, para saber cuánto gasto y a cuánto me sale el material. |

## 5. Solución técnica

### Fotos

Las cifras son propuestas de partida, para ajustar al medir.

- **Captura:** el selector de ficheros del navegador, que en el móvil ofrece la cámara. No usa la API de cámara, así que la cabecera `Permissions-Policy: camera=()` no debería cambiar.
- **Formatos:** JPEG y PNG, comprobados por el contenido. HEIC no: Safari convierte a JPEG las fotos del iPhone cuando el campo solo acepta `image/jpeg` ([WebKit 303803](https://bugs.webkit.org/show_bug.cgi?id=303803)). La fuente es un informe de error, no documentación: se comprueba con un iPhone real.
- **Límites:** 5 fotos por documento y 8 MiB por foto. Caben en los 41 MiB por petición de ADR-010, sin tocar nginx ni el disco temporal.
- **Reducción previa:** la SPA baja cada foto a 3.000 px de lado mayor. Son unos 250 ppp en un A4, por encima de los 150 que exige el OCR.
- **Conversión:** en el worker, dentro del proceso aislado que ya lee los PDF, con Pillow, que ya es dependencia. Aplica el giro, limita los píxeles, mejora el contraste y genera un PDF con una página por foto.
- **Privacidad:** al recodificar se pierden los metadatos, incluida la ubicación GPS. Solo se conserva el PDF; la foto original se borra al convertirla, también si falla.
- **Calidad:** Tesseract da una confianza por palabra. Por debajo de un umbral, el documento queda fallido con «Repite la foto» y no se llama a Claude.

El visor, el resaltado de campos y el OCR no cambian, porque reciben un PDF.

### Compras

- **Tablas nuevas:** `suppliers`, `purchase_documents` (con su clase), `purchase_lines` y `purchase_vat_rows`. Todas con `tenant_id` y RLS (ADR-024), enlazadas con su `source_documents` y de solo lectura, como el histórico.
- **Proveedores aparte de los clientes:** el mismo NIF puede ser las dos cosas.
- **Más flexibles que el histórico:** líneas sin precio (albaranes), importes negativos (abonos) y proveedores sin NIF español.
- **El precio de coste no se guarda:** se calcula al consultar. Así, excluir un documento lo retira de todo en la misma transacción (RN-08).
- **Lo ya descartado:** las facturas y albaranes de proveedor que la app descartó se pueden recuperar cambiando su tipo, sin volver a subirlos.

### Agente

- Tres herramientas de lectura: `buscar_proveedores`, `total_comprado` y `precio_de_coste`. Ninguna de escritura.
- **Riesgo principal:** confundir «¿cuánto me ha facturado Pérez?» con «¿cuánto le he facturado a Pérez?». El conjunto de preguntas de RNF-07 tiene que incluir esos pares.
- Las compras no entran en la búsqueda de trabajos parecidos.

### Seguridad

- **Imagen hostil** (bomba de descompresión, fallo del decodificador): proceso aislado, límite de píxeles y recodificación.
- **Instrucciones dentro de una foto:** las mismas defensas que en un PDF (RN-05, ADR-019), con trampas nuevas en el dataset.
- **Datos de proveedores:** muchos son autónomos, con nombre y NIF personales. Entran en el diccionario de seudónimos, que ya prevé `[PROVEEDOR_1]`. La medida de fugas (RNF-17) se amplía a ellos.

### ADR afectados

| ADR | Cambio |
|---|---|
| 036 (nuevo) | Compras separadas de las ventas y precio de coste |
| 010 | Fotos: formatos, límites, conversión y borrado del original |
| 019 y 030 | Trampas en fotos; proveedores en el diccionario |
| 020 | Dataset nuevo de compras y fotos, aparte de los 156 documentos actuales, que no cambian |
| 017 y 023 | Solo una aclaración: las compras no son histórico de ventas ni muestra de precio |

## 6. Legal

**La foto no sustituye al papel.** La digitalización que permite prescindir del original es la «certificada», con software homologado por la AEAT (art. 7 de la [Orden EHA/962/2007](https://www.boe.es/eli/es/o/2007/04/10/eha962) y [procedimiento de la AEAT](https://sede.agenciatributaria.gob.es/Sede/procedimientos/FZ01.shtml)). Kapataz no lo sería.

- La app lo dice al subir la primera foto: «Guarda el papel: esta copia no lo sustituye».
- Pendiente del asesor: confirmar que la norma sigue vigente en esos términos y el texto del aviso. No bloquea el desarrollo, igual que los demás pendientes legales (§1.5 del plan).

## 7. Cómo se mide

| Qué | Cómo | Cuándo |
|---|---|---|
| Lectura de fotos | Porcentaje de campos críticos (número, fecha, NIF, base, IVA, total) que aparecen bien en el texto del OCR, con fotos simuladas y con las de Borja (D8) | En el bloque, en local y sin coste |
| Propio o proveedor | Cero compras guardadas como ventas en el dataset | En el bloque, con el LLM falso para las reglas del servidor |
| Extracción de compras y clasificación | RNF-06, con Claude real | Campaña de pago, antes de la 1.0.0 |
| Tiempo | RNF-05: una foto de una página en menos de 30 s | En el bloque |

El umbral de acierto de las fotos se fija con la primera medida, no antes. Si sale mal, se valora D7.

## 8. Fases

Una por sesión, con `/clear` entre ellas.

1. **Especificación:** RF, RN, HU, glosario, ADR-036 y cambios en los demás, plan y diseño de pantallas.
2. **Dominio y base de datos** de las compras.
3. **Fotos:** subida, conversión, OCR, dataset y primera medida.
4. **Clasificación y extracción** de documentos de proveedor, con la comprobación del NIF.
5. **Pantallas:** hacer foto, confirmación rápida, revisión de compras y listado.
6. **Agente:** herramientas y preguntas de evaluación.
7. **QA, revisión de seguridad y cierre.**

**Criterio de terminado:** desde el móvil, una foto de una factura de proveedor acaba en compras tras confirmarla; el chat dice cuánto se ha comprado y a qué precio, citando el documento; y lo facturado y los precios propuestos no cambian.

## 9. Alternativas

- **Solo fotos, sin compras:** fases 1, 3, 5 y 7, recortadas. Más corta, pero las facturas de proveedor en papel se seguirían descartando, y son buena parte de lo que se pide.
- **Solo compras, sin fotos:** evita el riesgo de la calidad de imagen, pero deja fuera el papel.
- **Después de la 1.0.0:** no retrasa la demo, a cambio de presentarla sin ello.

## 10. Tras la aprobación

La fase 1 se hace al empezar el bloque. Hasta entonces solo cambian el plan maestro, que añade el bloque, `docs/pendientes.md` y la tabla de estado del `README.md`. El Bloque 8 sigue como estaba, salvo por los datos del profesional (§3).
