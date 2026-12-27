# Diseño de las fotos y las compras (Bloque 9b, fase 1)

> Amplía §Diseño de [`02-arquitectura.md`](./02-arquitectura.md), que sigue mandando en paleta, tipografía, componentes y accesibilidad general, y el diseño de la importación de [`05-diseno-importacion.md`](./05-diseno-importacion.md): aquí solo se escribe lo que añaden las fotos, los documentos de proveedor, la confirmación rápida y la pantalla de compras. Alcance y decisiones D1 a D8, en la [propuesta 01](./propuestas/01-fotos-y-compras.md). Requisitos: RF-IN-01, RF-IN-02, RF-IN-05, RF-IN-06, RF-IN-10, RF-CM-01, RF-CM-02, RF-MO-02, RN-14, RN-15, RN-16, RNF-09, RNF-10. Fuera de alcance (D2): tiques, libro de gastos, IVA deducible, pagos a proveedores, tarifas en Excel o de más de 50 páginas, y el precio de coste en el editor de presupuestos (D6).

Los puntos marcados **C1 a C9** son decisiones que se tomaron al escribir este diseño y que Borja confirmó tal como están el 23/12/2026 (apartado 12).

## 1. Decisiones que conviene conocer

1. **El usuario no dice qué es.** Sube un PDF o hace una foto; la app lo clasifica (RF-IN-02) y él lo confirma o lo cambia. No hay una pantalla «Subir factura de proveedor».
2. **Una foto por hoja, un documento por factura.** Las fotos de una misma factura se juntan en una hoja antes de subirlas (apartado 3.2). Cada subida de fotos es un solo documento.
3. **Lo dudoso no se enseña como si fuera cierto.** Una foto que no se lee bien no llega a la revisión: queda fallida con «Repite la foto» (RF-IN-10). Un documento de emisor dudoso no lleva clase preseleccionada como «propia» ni «de proveedor»: el usuario la elige (RN-14).
4. **Confirmar rápido solo si no hay nada que mirar (D3).** Un PDF con texto, sin ningún motivo de revisión y con el NIF de la otra parte se confirma desde su tarjeta del listado. Una foto, un escaneado o un documento con avisos o sin ese NIF se abre siempre en la revisión con el original al lado.
5. **Compras y ventas nunca se parecen.** La insignia de un documento de proveedor es «Compra», con otro icono (carrito) y otro tono que «Del histórico». La revisión de una compra dice «Proveedor», no «Cliente», y el precio de coste no aparece en ninguna pantalla de presupuestos ni facturas (RN-15).
6. **Textos por código**, como en 05 a 09: clases (`kind`), motivos (`code`) y fallos (`failure`) se traducen en `es-ES`; el `detail` del servidor solo se usa con un código desconocido. Los importes llegan calculados de la API (la SPA no suma).

## 2. Qué necesita cada pieza del servidor

No fija la forma del JSON; es la información que hace falta. Los tipos de error nuevos sí se fijan aquí (`/problemas/<código>`, RFC 9457).

| Pieza | Información |
|---|---|
| Subir fotos | `POST` multipart con 1 a 5 imágenes en orden, que forman un documento. Responde como la subida de PDF (`items[].outcome`), con un solo elemento. Si las mismas fotos ya eran un documento fallido por ellas, es `imported` con ese documento, otra vez en la cola |
| Documento | El listado y el detalle añaden: `origin` (`pdf`, `scan`, `photo`), la clase nueva (`kind`: `factura`, `presupuesto`, `factura_proveedor`, `albaran_proveedor`, `oferta_proveedor`, `otro`), `quick_confirm` (si admite la confirmación rápida) y un resumen para la tarjeta (`card`: emisor, número, fecha y total impreso). El detalle añade `duplicate_of`, el otro documento del aviso «Posible duplicado» |
| Confirmación rápida | La misma acción de aprobar (`docs/05` §5.3), con la extracción que se enseñó en la tarjeta (`quick_extraction_id`, que sale de `card.extraction_id`). El servidor vuelve a comprobar que el documento la admite y que sus datos siguen siendo esos (S9b-23); si no, 409 `confirmacion-rapida-no-admitida` |
| Filtro por clase | `GET /api/documents` admite `kind` repetido, para «Compras» |
| Aviso del papel | `GET /api/documents/photos/notice` dice si toca enseñarlo |
| Cambiar la clase | La corrección de la extracción admite la clase. Pasar de propia a proveedor, o al revés, cambia el bloque de la parte (cliente ↔ proveedor) y se vuelve a validar |
| Reclasificar un descartado | Acción sobre un `discarded`: con la clase elegida, se vuelve a extraer (consume IA, ADR-036, «Decisiones de la fase 1», 5) |
| Compras | Listado paginado por cursor con filtros de proveedor, clase y periodo; cada fila con clase, proveedor, número, fecha, total impreso y enlace al documento. Totales del periodo filtrado (base, cuota y total), calculados por el servidor solo con facturas (RN-16). `GET /api/purchases` con `supplier_id`, `kind`, `from` y `to` (las dos fechas o ninguna); los totales no dependen de `kind` y solo van en la primera página |
| Proveedores | Búsqueda por una parte del nombre o por el NIF completo, para el filtro de compras (`GET /api/suppliers?q=`, como mucho 20) |

| Código | HTTP | Cuándo |
|---|---|---|
| `foto-no-admitida` | 415 | Una de las imágenes no es JPEG ni PNG por su contenido |
| `foto-demasiado-grande` | 413 | Una imagen pasa de 8 MiB |
| `demasiadas-fotos` | 422 | Más de 5 imágenes en un documento, o ninguna |
| `documento-sin-pdf` | 404 | Se pide el PDF de un documento de fotos que no se han convertido |
| `confirmacion-rapida-no-admitida` | 409 | El documento tiene motivos de revisión, no es un PDF con texto, no lleva el NIF del cliente o del proveedor, o sus datos ya no son los que se enseñaron |

| Fallo (`failure`) | Cuándo | Reintento |
|---|---|---|
| `photo_unreadable` | La confianza media del OCR queda por debajo del umbral en alguna página, también si es una cara en blanco | No: se repite la foto o se vuelve a subir |
| `photo_too_large` | Una foto pasa de 50 megapíxeles al decodificarla | No: igual |
| `photo_invalid` | La imagen está dañada o no se puede decodificar, o el servidor falló antes de convertirla | No: igual |

## 3. Pantalla Documentos: subida

### 3.1 Dos botones

```
+--------------------------------------+
| Documentos                           |
| +- - - - - - - - - - - - - - - - - + |
| |  Sube facturas, presupuestos o   | |
| |  tarifas, tuyos o de proveedores | |
| |  [*Hacer foto*]  [Subir PDF]     | |
| |  PDF de hasta 20 MB; fotos, 5    | |
| |  por documento                   | |
| +- - - - - - - - - - - - - - - - - + |
```

- **Móvil:** «Hacer foto» es el primario; «Subir PDF», el secundario. **Escritorio:** al revés, y la zona de arrastre admite PDF y fotos; varias fotos soltadas a la vez abren la hoja de fotos (3.2) con ellas (C1).
- «Hacer foto» es un `input type="file" accept="image/jpeg,image/png"` con `capture="environment"`: en el móvil abre la cámara trasera y en el escritorio, el selector. No pide permiso de cámara (ADR-010). Con pantalla táctil, una foto cada vez: pedir varias puede abrir la galería en vez de la cámara.
- **Aviso del papel**, la primera vez que se sube una foto en la cuenta (lo dice el servidor, no el navegador, para que salga una vez por cuenta y no por dispositivo, C2): hoja con «Guarda el papel: esta copia no lo sustituye» y una línea de explicación, con «Entendido». El texto definitivo depende del asesor (`docs/pendientes.md`). No se guarda nada nuevo: toca enseñarlo mientras la cuenta no tenga ningún documento de fotos, que no se borran (fase 5).

### 3.2 Hoja de fotos

Se abre tras la primera foto. Una hoja inferior en el móvil y un diálogo en el escritorio.

```
+--------------------------------------+
| Fotos de este documento (2 de 5)     |
| +------+ +------+ +- - - -+          |
| | [1]  | | [2]  | |  +    |          |
| | img  | | img  | | Añadir|          |
| +------+ +------+ +- - - -+          |
|  [<][>][x]  [<][>][x]                |
| Una foto por hoja, de cerca y con    |
| buena luz. Que se lea todo el texto. |
| No fotografíes las caras en blanco.  |
| [*Subir documento*]   [Cancelar]     |
+--------------------------------------+
```

- Miniaturas en orden, cada una con su número de hoja. **Ordenar con botones** «Antes» y «Después» (44 px), no solo arrastrando (WCAG 2.5.7). «Quitar» en cada una.
- «Añadir hoja» abre la cámara otra vez. Con 5 fotos se oculta y se explica «Como mucho 5 hojas por documento».
- La SPA reduce cada foto a 3.000 px de lado mayor y la pasa a JPEG antes de subirla (ADR-010). Mientras reduce, la miniatura muestra un esqueleto. Una foto que no se puede abrir («No se ha podido abrir esta foto. Hazla otra vez.») no se añade.
- «Subir documento» sube las fotos en una petición, con el mismo tratamiento de huecos, 429 y 413 que los PDF (`docs/05` §3.1). Al terminar, la hoja se cierra y el resultado aparece en la lista de resultados de la subida.
- «Cancelar» con fotos ya hechas pide confirmación («¿Descartar 2 fotos?»), porque se pierden. «Atrás» también la pide. Mientras se suben no se cierra con ninguno de los dos: si la subida falla, las fotos solo están ahí.
- Las fotos solo existen en la memoria de la pestaña: no se guardan en el navegador (ni en IndexedDB ni en el service worker). Si se recarga la página, se pierden, y la hoja lo dice al abrirse (C3).

## 4. Listado

- **Clase en la fila:** «Factura», «Presupuesto», «Factura de proveedor», «Albarán», «Presupuesto o tarifa de proveedor», «Otro». Los de proveedor llevan la insignia «Compra» al aprobarse, en lugar de «Del histórico».
- **Origen:** las fotos llevan un icono de cámara junto al nombre, con texto oculto «Foto». El nombre de un documento de fotos es «Foto del 23-12-2026, 2 hojas» (C4), porque las fotos de la cámara no traen un nombre útil. Con guiones: el nombre de un documento no admite `/`, porque también es el de la descarga del PDF (fase 3).
- **«Repite la foto»:** un documento `failed` con `photo_unreadable` lleva el chip «Repite la foto» (tono warning, no danger: no es un error del usuario ni del sistema). Abierto, explica qué hacer (apartado 7) con el botón primario «Hacer otra foto», que abre la hoja de fotos. El documento fallido se puede quitar de la lista.
- **Filtros:** se añade «Compras» a las fichas de filtro (documentos de proveedor en cualquier estado). Los demás no cambian.

## 5. Confirmación rápida (D3)

En la fila de un documento con `quick_confirm`, la tarjeta se amplía con el resumen y dos acciones:

```
+--------------------------------------+
| factura-perez-nov.pdf                |
| Factura de proveedor                 |
| Suministros Pérez · 12/11/2026       |
| 184,30 €                             |
| [*Confirmar*]   [Revisar]            |
+--------------------------------------+
```

- **«Confirmar»** aprueba el documento sin abrirlo. Es reversible con «Excluir», como aprobar en la revisión (`docs/05` §1, decisión 2), así que no pide una segunda confirmación. Tras confirmar, la fila muestra «Confirmado» con «Deshacer» (excluir), que no desaparece solo.
- **«Revisar»** abre la revisión con el original al lado, como hoy.
- **Sin el NIF del cliente o del proveedor** solo sale «Revisar», aunque no haya ningún aviso: confirmarlo crearía o enlazaría uno solo por el nombre, sin que se vea. En la revisión sale la propuesta de fusión (S9b-23, S9b-32).
- El resumen dice siempre la clase en palabras: es lo que más daño hace si está mal (RN-14).
- Con varios documentos listos, no hay «Confirmar todos» (C5): cada uno se confirma mirando su resumen.
- Si el servidor responde 409 `confirmacion-rapida-no-admitida` (el documento cambió en otra pestaña), se relee la fila y se ofrece solo «Revisar».

## 6. Revisión de un documento de proveedor

Misma pantalla que `docs/05` §4 y §5, con estos cambios:

- **Clase, arriba del panel de datos:** un selector con las seis clases, agrupadas en «Tuyo» (factura, presupuesto), «De un proveedor» (factura, albarán, presupuesto o tarifa) y «Otro (no se importa)». Cambiarla es una corrección más: pasa a «Guardar cambios» y el servidor revalida.
- **Proveedor en lugar de cliente:** el bloque de la parte se titula «Proveedor» y lleva nombre, NIF (que puede ser extranjero) y dirección. La deduplicación y la propuesta de fusión son las de los clientes (`docs/05` §5.5), contra los proveedores de la cuenta.
- **Líneas:** añaden «Referencia» cuando consta. En un albarán, precio e importe pueden estar vacíos sin que eso sea un aviso.
- **Aviso «Emisor dudoso»** (warning, bloquea aprobar hasta elegir la clase): «No está claro si este documento es tuyo o de un proveedor. Elige qué es antes de confirmarlo.» Si la causa es que «Mis datos» no tiene NIF, añade «Añade tu NIF en Mis datos y no volverá a pasar» con enlace. El selector de clase recibe el foco al pulsar «Elegir qué es». Hasta que se elige, ni la cabecera ni los campos dan por cierta la clase leída, y no se ofrecen clientes ni proveedores.
- **Aviso «Posible duplicado»** (warning): «Ya tienes un documento de {emisor} con el número {número} y la fecha {fecha}. [Ver el otro]». Se resuelve con «No es el mismo» o descartando este.
- **Nota de compra:** «Es una compra: cuenta en lo que has comprado, no en lo que has facturado.» Sustituye a la nota «Del histórico» de `docs/05` §1.
- **Fotos:** el visor muestra el PDF generado, una página por foto; el resaltado de campos funciona igual (`docs/05` §7).

## 7. Errores y avisos

| Situación | Dónde | Texto |
|---|---|---|
| `photo_unreadable` | Fila y detalle | «No se lee bien la foto. Hazla otra vez: de cerca, con buena luz, sin sombras y con el papel plano. No fotografíes las caras en blanco.» [Hacer otra foto] |
| `photo_too_large` / `photo_invalid` | Fila y detalle | «No se ha podido usar esta foto. Hazla otra vez con la cámara del móvil.» |
| `foto-no-admitida` (415) | Resultado de la subida | «Solo se admiten fotos en JPEG o PNG.» |
| `foto-demasiado-grande` (413) | Resultado de la subida | «Una de las fotos es demasiado grande. Hazla otra vez desde la app.» |
| `demasiadas-fotos` (422) | Resultado de la subida | «Un documento lleva como mucho 5 fotos.» |
| Sin conexión al subir | Hoja de fotos | «Sin conexión. Las fotos siguen aquí: súbelas cuando vuelva.» La hoja no se cierra |

## 8. Compras (RF-CM-01)

Pantalla nueva, ruta `/compras`. Entra por «Más» en el móvil y, hasta el menú completo del Bloque 10, también por «Más» en el escritorio (C6).

```
+--------------------------------------+
| Compras                              |
| Proveedor [Todos        v]           |
| Periodo   [Este trimestre v]         |
| (Todas) (Facturas) (Albaranes) (...) |
| Facturas del periodo                 |
| Base 1.520,00 € · IVA 319,20 €       |
| Total 1.839,20 €                     |
| +----------------------------------+ |
| | Suministros Pérez                | |
| | Factura 2026/118 · 12/11/2026    | |
| | 184,30 €                     >   | |
| +----------------------------------+ |
| [Ver más]                            |
+--------------------------------------+
```

- **Totales del periodo**, solo con facturas y con los abonos restando (RN-16), con el texto «Solo cuentan las facturas: los albaranes y las ofertas no suman». Los calcula el servidor.
- **Filas:** proveedor, clase y número, fecha y total impreso; un abono lleva el importe en negativo y la etiqueta «Abono». Cada fila abre la revisión del documento en solo lectura, con el original.
- **Filtros:** proveedor (búsqueda), periodo (este mes, este trimestre, este año, el año pasado, todas las fechas, o entre dos fechas; de partida, este trimestre) y clase, como fichas de filtro (`aria-pressed`). Paginación con «Ver más», como en Documentos. Los filtros viven en la URL, con el id del proveedor y nunca su nombre, y se conservan al volver de la revisión.
- **Estados:** vacío («Todavía no tienes compras. Haz una foto a una factura de un proveedor o sube su PDF desde Documentos.» con enlace), vacío por filtro, cargando, error y solo lectura (RN-12), como `docs/05` §3.3.
- **Sin precio de coste en esta pantalla** (C7): el precio de coste se pregunta en el chat (RF-CM-04). La pantalla enseña los documentos y sus líneas, que ya traen el precio pagado.

## 9. Chat: botón de adjuntar

- Un botón «Adjuntar» (icono de clip, 44 px, con nombre accesible) junto al micrófono. Lleva a Documentos con la subida a la vista; en el móvil, abre la hoja de fotos directamente (C8).
- El agente no importa documentos ni ve lo adjuntado: la importación sigue su camino y se confirma en Documentos (ADR-019). El chat no muestra el documento en la conversación.
- En pantallas de 480 px o menos, adjuntar y dictar van en su propia fila, encima del campo: con los cuatro en una, no quedaba sitio donde escribir. Mientras se dicta, «Adjuntar» no se puede pulsar, y sin suscripción no aparece (RN-12).
- Con él, `ChatView.vue` se divide: la zona de avisos y el formulario pasan a componentes propios, y la guarda `getCurrentInstance` de `useVoice` se retira (R9-F-14).

## 10. Accesibilidad (WCAG 2.2 AA) específica

- Ordenar las fotos sin arrastrar (2.5.7), con botones de 44 px (2.5.8) y el anuncio «Hoja 2 movida a la posición 1» en una región `role="status"`.
- Cada miniatura tiene texto alternativo «Hoja {n} de {total}»; la foto no tiene un contenido que describir.
- La clase del documento no se distingue solo por el color: la insignia «Compra» lleva texto e icono.
- «Repite la foto» lleva texto, no solo un icono, y el botón «Hacer otra foto» recibe el foco al abrir el detalle.
- Los totales de compras se leen como texto, no como tabla visual sin encabezados.

## 11. Criterios de aceptación

- Desde el móvil, «Hacer foto» abre la cámara, se añaden 2 hojas, se reordenan con los botones y se suben como un solo documento; en la lista aparece «Foto del …, 2 hojas».
- Una foto con poca luz que el OCR no lee queda con «Repite la foto» y no se envía a Claude.
- Una factura de proveedor en PDF digital sin avisos se confirma desde la tarjeta y aparece en Compras, con el total del periodo actualizado; lo facturado no cambia.
- Una foto de una factura de proveedor nunca muestra «Confirmar» en la tarjeta: se abre la revisión.
- Un documento de emisor dudoso no se puede aprobar sin elegir su clase, y con «Mis datos» sin NIF el aviso lleva el enlace.
- Un descartado como «factura de proveedor» antes del Bloque 9b se reclasifica sin volver a subirlo.
- El aviso del papel sale una sola vez por cuenta, en la primera foto.
- Con el teclado solo, se hacen, ordenan y suben las fotos, y se confirma una compra.

## 12. Decisiones de la fase 1 (confirmadas por Borja el 23/12/2026)

| # | Decisión tomada al escribir esto | Alternativa |
|---|---|---|
| C1 | En el escritorio, varias fotos soltadas a la vez forman un documento en la hoja de fotos | Un documento por foto |
| C2 | El aviso del papel sale una vez por cuenta: lo decide el servidor, según si la cuenta ya tiene un documento de fotos (fase 5) | Una vez por dispositivo, en el navegador, sin tocar el servidor |
| C3 | Las fotos de la hoja solo viven en la pestaña; al recargar se pierden | Guardarlas en IndexedDB hasta subirlas, con su borrado |
| C4 | Nombre «Foto del {fecha}, {n} hojas» | Nombre a partir de la clase y el emisor cuando se lea |
| C5 | Sin «Confirmar todos» | Confirmar en bloque los que admiten la confirmación rápida |
| C6 | Compras en «Más» en todas las anchuras hasta el Bloque 10 | Enlace propio en la cabecera desde 640 px |
| C7 | Sin precio de coste en la pantalla de compras; solo en el chat | Una columna «Último precio» por concepto |
| C8 | En el móvil, «Adjuntar» del chat abre la cámara directamente | Lleva a Documentos, como en el escritorio |
| C9 | «Repite la foto» en tono warning, sin reintento | Danger, como los demás fallos |
