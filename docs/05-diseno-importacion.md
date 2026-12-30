# Diseño de la importación y revisión de documentos (Bloque 4, fase 5)

> Responsable: `ui-ux`. Implementa `arquitecto-vue`. Amplía §Diseño de [`02-arquitectura.md`](./02-arquitectura.md), que sigue mandando en paleta, tipografía, componentes y accesibilidad general, y concreta el boceto «Revisión de una extracción con el PDF al lado». Requisitos: RF-IN-01 a RF-IN-09, RN-08, RNF-09, RNF-10, RNF-11. Está en un fichero propio porque §Diseño ya es el apartado más largo de la arquitectura; allí se ha dejado un puntero.

## 1. Decisiones que conviene conocer

1. **Dos pantallas.** `Documentos` (subida + listado + progreso, ruta propuesta `/documentos`) y `Revisión` (`/documentos/:id`). No hay pantalla de «alta de cliente»: el cliente se crea al aprobar (ver 5.5).
2. **Aprobar no es un acto fiscal.** No emite nada y se deshace con Excluir. Lleva el botón primario normal, sin estilo «fiscal», sin candado y sin hoja de confirmación. La confirmación es cada casilla «Lo dejo así» que el usuario marca a propósito. El candado queda reservado a la factura emitida por Kapataz.
3. **Lo importado nunca se parece a lo emitido.** Un documento importado lleva la insignia neutra «Del histórico» (icono de archivo, sin candado, sin borde de documento emitido) y, en la revisión, una nota «Este documento no lo ha emitido Kapataz: es de tu histórico y no se puede editar una vez aprobado» (RF-IN-09).
4. **«Aprobar» nunca está deshabilitado por reglas que el usuario no ve.** La regla la decide el servidor (RN-08). El botón está activo; si faltan motivos por resolver, la API responde 409 `aprobacion-bloqueada` y la pantalla señala los pendientes y lleva el foco al primero. Encima del botón se resume el estado («Te quedan 2 avisos por resolver») calculado con la gravedad de `review_reasons`, solo como ayuda; el cliente no repite la lógica de aprobación.
5. **Un solo botón principal según el estado de edición.** Con cambios sin guardar el principal es «Guardar cambios» y «Aprobar» pasa a secundario; sin cambios, el principal es «Aprobar». Así el usuario ve los avisos recalculados por el servidor antes de aprobar, y no hay un «guardar y aprobar» que oculte resultados.
6. **Móvil: pestañas, no apilado.** El plan maestro dice «apilados en el móvil»; a 360 px, PDF y formulario apilados obligan a desplazarse una página entera para comparar un dato, así que se mantiene lo ya dibujado en §Diseño: pestañas «Datos» y «Documento». Es la única diferencia con el plan; si Borja prefiere apilado, solo cambia el contenedor. Cada campo dudoso lleva «Verlo en el documento», que cambia a la pestaña con el campo marcado, y el documento lleva «Volver a los datos».
7. **Textos por código, no por lo que escribe el servidor.** Los motivos (`code`), descartes (`discarded_as`) y fallos (`failure`) se traducen en `es-ES` con parámetros (`printed`, `expected`, `difference`). `detail`, `discard_reason` y `failure_message` solo se usan si llega un código desconocido (versión nueva del servidor). Los importes se formatean con el módulo único de `Intl`; el front no calcula.
8. **Marca de campo dudoso sin depender del color.** Contorno de 3 px sobre el PDF más insignia con texto («Revisa este dato») en el formulario; el campo activo es sólido y más grueso, los dudosos van discontinuos (ver 7).
9. **Sin avisos que se pierden.** El resultado de excluir lleva «Deshacer» y no desaparece solo; los éxitos de `role="status"` pueden retirarse a los 6 s pero quedan en la pantalla.

## 2. Mapa de estados

| `status` | Chip (`BaseBadge`) | Tono | En la lista | Al abrir |
|---|---|---|---|---|
| `uploaded` | Esperando | progress | Fila sin enlace al detalle de datos, con el PDF | Revisión con esqueleto de campos |
| `read` | Analizando | progress | igual | igual |
| `needs_review` | Para revisar | warning | enlace, N avisos si la API lo da (propuesta P2) | Revisión editable |
| `ready` | Listo para aprobar | success | enlace | Revisión editable (sin avisos de bloqueo; aprobar sigue siendo explícito, RF-IN-06) |
| `approved` | Aprobado | neutral (con «Del histórico») | enlace | Solo lectura; acción «Excluir» |
| `excluded` | Excluido | draft (borde discontinuo: «no cuenta») | enlace | Solo lectura; acción «Volver a revisar» |
| `discarded` | No importado | neutral | enlace | Motivo + «No es esto: reclasificar» |
| `failed` | No se ha podido leer | danger | enlace | Motivo + «Reintentar» si `failure_retriable` |

Tipo de documento (`kind`): «Factura emitida», «Presupuesto», «Otro». Filtros de la lista (`status` admite varios): **Para revisar** (`needs_review`, `ready`), **En proceso** (`uploaded`, `read`), **Aprobados**, **Con problemas** (`failed`, `discarded`), **Excluidos**. Las fichas son botones de filtro en una fila que salta de línea (sin desplazamiento horizontal), `aria-pressed`, 44 px. Por defecto, «Para revisar»; si no hay nada, «Aprobados»; si la cuenta no tiene documentos, estado vacío.

## 3. Pantalla Documentos

**Estructura (móvil, 360 px)**

```
+--------------------------------------+
| Documentos                           |
| [Banner IA: límite / no disponible]  |
| +- - - - - - - - - - - - - - - - - + |
| |  Sube tus facturas y presupuestos| |
| |  [*Elegir PDF*]                  | |
| |  Elige varios; 20 MB cada uno   | |
| +- - - - - - - - - - - - - - - - - + |
| (Para revisar) (En proceso) (...)    |
| Leyendo 3 de 12 documentos...        |
| +----------------------------------+ |
| | factura-ruiz.pdf                 | |
| | Factura · 14/03/2025             | |
| | (Para revisar)               >   | |
| +----------------------------------+ |
| [Ver más]                            |
+--------------------------------------+
```

En escritorio: zona de arrastre ancha arriba (borde discontinuo, «Suelta aquí tus PDF o elige archivos») y la lista como tabla (nombre, tipo, fecha, estado) con columna de acción. En móvil la fila es una tarjeta de 56 px mínimo con toda el área enlazada.

### 3.1 Subida (RF-IN-01, RF-IN-07)

- `input type="file" accept="application/pdf" multiple` detrás de un botón de 48 px; en escritorio, además, arrastrar y soltar. El arrastre nunca es la única vía (WCAG 2.5.7). La zona es un botón enfocable que abre el selector con Intro o Espacio.
- Cada petición lleva como máximo 2 ficheros (cuerpo de 41 MiB, cabe en el nginx de 50m; S4-01): se suben en tandas de 2 en secuencia, con el texto «Subiendo tanda 2 de 3». Los que no son `.pdf` se descartan antes de enviar y se listan como rechazados («No es un PDF»); el servidor comprueba el contenido y decide.
- Mientras sube: botón con `loading`, zona con `aria-busy`, texto «Subiendo 4 documentos…». La API no da progreso por bytes; no se simula una barra.
- **Resultado por fichero** (`items[].outcome`), lista visible bajo la zona, que no desaparece sola y se puede cerrar:
  - `imported`: «factura-ruiz.pdf: subido. Ahora se lee.» (tono success, sin icono de alerta).
  - `duplicate`: **no es un error**. Tono info: «factura-ruiz.pdf ya lo tenías: lo subiste el 02/11/2026. No se ha duplicado. [Ver el que ya está]» (enlace a `existing_document_id`).
  - `rejected`: tono danger, texto por el `type` del problema: `no-es-un-pdf` → «no es un PDF. Sube el archivo en formato PDF.»; `pdf-demasiado-grande` → «pesa más de 20 MB. Reduce el PDF o súbelo por partes.»
  - Resumen anunciado una sola vez (`role="status"`): «Subidos 3, repetidos 1, rechazados 1.»
- Antes de la **primera subida** de la cuenta se muestra la hoja del aviso de IA de §Microcopias (RNF-01: «el usuario lo sabe antes de usar la IA»); el texto añade que la importación también usa Claude con datos sustituidos. Es la misma hoja y la misma aceptación que en el chat, por usuario (`docs/11` §4.1).
- 429 `demasiadas-peticiones` (el servidor admite como mucho 4 subidas a la vez por proceso y espera hasta 30 s): la tanda se reintenta tras `Retry-After` (hasta 3 veces) con el estado «Hay muchas subidas en curso. Seguimos en unos segundos…». Si se agota, los ficheros de la tanda quedan como no subidos con el mensaje de `busy.giveUp`, no con el error de red.
- 413 (cuerpo demasiado grande, no debería llegar por las tandas): «La subida es demasiado grande. Sube menos documentos a la vez.»

### 3.2 Listado con progreso

- Carga inicial con `GET /api/documents` filtrado y paginado por cursor («Ver más» al final, 44 px; no hay desplazamiento infinito: pierde el foco y complica el teclado). Al cambiar de filtro se recarga y el foco pasa al encabezado de resultados.
- SSE `GET /api/documents/events`: `ready` → se relee el listado; `document` → se actualiza la fila (id, estado, tipo, descarte, fallo) sin moverla ni reordenar bajo el dedo; `resync` → se relee todo el listado visible. Si el flujo se corta, banner «Sin conexión» de §Diseño y un botón «Actualizar»; al volver el foco a la pestaña se vuelve a leer.
- **Resumen de progreso del lote** sobre la lista, con barra `role="progressbar"` (`aria-valuenow` documentos terminados, `aria-valuemax` del lote) y texto: «Leyendo 3 de 12 documentos». El lote son los ids devueltos por la última subida más los que están `uploaded` o `read` al cargar (`GET /api/documents?status=uploaded&status=read`), con independencia del filtro activo: se sigue por los eventos `document` del SSE, que llegan para toda la cuenta. Los avisos de IA («IA no disponible», «Límite alcanzado») salen de los documentos `failed` (`GET ?status=failed` al entrar y los eventos del SSE), también con cualquier filtro. Sin lote en curso, no se muestra.
- **Anuncios (`aria-live`)**: una única región `role="status"` (`aria-live="polite"`, `aria-atomic="true"`) fuera de la lista. No se anuncia cada cambio de fila. Se anuncia, con un mínimo de 3 s entre mensajes, (a) al empezar: «Leyendo 12 documentos»; (b) al terminar el lote: «Terminado: 9 para revisar, 1 no importado, 2 con problemas. [Empezar a revisar]». Los chips de las filas no son regiones vivas.
- Con `prefers-reduced-motion` el spinner de «Analizando» pasa a un icono fijo (ya lo hace `BaseBadge`).
- Al terminar un lote con documentos para revisar, el botón principal de la pantalla pasa a «Revisar el primero» (un solo primario por pantalla).

### 3.3 Estados de la pantalla

| Estado | Qué se ve | Texto |
|---|---|---|
| Vacío (la cuenta no tiene documentos) | Ilustración sobria, zona de subida como protagonista | «Sube tus facturas y presupuestos antiguos. Kapataz aprende de ellos quiénes son tus clientes y qué precios cobras.» Debajo: «Los PDF y las fotos no se envían a la IA. Solo le llega su texto, tras sustituir los datos personales que reconoce Kapataz.» |
| Vacío por filtro | Mensaje sin ilustración | «No tienes documentos para revisar. Todo al día.» / «Aquí no hay nada todavía.» |
| Cargando | 3 filas esqueleto, `aria-busy="true"` en la lista | Texto oculto «Cargando documentos» |
| Error de carga | `BaseAlert` danger con «Reintentar» | «No se han podido cargar tus documentos. No se ha perdido nada. Vuelve a intentarlo.» |
| Sin conexión | Banner de §Diseño | «Sin conexión. Puedes mirar lo que ya has abierto, pero no subir ni aprobar hasta que vuelva.» |
| IA no disponible | `BaseAlert` warning sobre la lista; filas `failed` con `ai_unavailable` | «La IA no está disponible ahora mismo. Los documentos que subas se guardan y se leerán cuando vuelva. [Reintentar los que han fallado]» (reintento uno a uno, ver P3) |
| Límite de IA alcanzado | `BaseAlert` warning; la subida sigue disponible | «Has usado todo el límite de IA de este mes. Los documentos nuevos se guardan, pero no se leerán hasta que se renueve. Lo que ya está leído lo puedes revisar y aprobar con normalidad. [Reintentar los pendientes]» Si la API llegara a dar la fecha, se añade «Se renueva el 1 de diciembre» (P4). |
| Solo lectura (RN-12) | La zona de subida y las acciones no se muestran | «Tu suscripción ha terminado. Puedes ver tus documentos, pero no subir ni cambiar nada.» |

Un fallo concreto de un documento con reintento se ve en su fila (chip «No se ha podido leer») y, abierto, con su motivo (ver 6).

## 4. Pantalla Revisión: estructura

**Cabecera**: botón «‹ Documentos» (44 px), nombre del archivo (`h1`, Poppins, truncado en 2 líneas), chip de estado, tipo, fecha de subida. Debajo, si hay motivos, el **resumen de avisos**.

**Escritorio (≥ 1024 px)**: dos paneles con la proporción 5/7. Izquierda: PDF (pegajoso, ocupa la altura de la ventana menos cabecera). Derecha: avisos y campos, con desplazamiento propio. Barra de acciones anclada abajo en el panel derecho. Cada panel lleva su encabezado («Documento original» y «Datos extraídos», `h2`), visible desde 640 px; por debajo, las pestañas «Datos» y «Documento» hacen ese papel. Entre 640 y 1023 px: una columna, PDF plegable arriba («Ver el documento», `aria-expanded`) y campos debajo.

**Móvil (< 640 px)**: pestañas `role="tablist"` «Datos» y «Documento», 44 px, flechas izquierda y derecha para cambiar. Barra de acciones anclada abajo con `padding-bottom` para el área segura. Pestaña por defecto: «Datos».

**Barra de acciones** (anclada, no tapa el foco: `scroll-padding-bottom`): `Excluir` (secundario, izquierda) y el principal (derecha): «Aprobar» o «Guardar cambios» (decisión 5). Encima, una línea: «Te quedan 2 avisos por resolver» / «Todo revisado. Puedes aprobarlo.»

### 4.1 Visor del PDF (pdf.js)

- Fichero de `GET /api/documents/{id}/file` (siempre `attachment`): se descarga con `fetch` y se pasa a pdf.js como datos; nunca se abre en un `<iframe>` ni en pestaña. Un PDF es dato no confiable: el visor no ejecuta JavaScript del documento ni enlaces (sin `eval` en el bundle de pdf.js, CSP sin `unsafe-eval` y sin capa de anotaciones ni de enlaces).
- Una página a la vez en móvil y escritorio, con «‹ ›», «Página 2 de 3», «Alejar», «Acercar» y «Ajustar al ancho» (por defecto), todo de 44 px y con `aria-label`. Contenedor con `tabindex="0"`, `role="region"`, `aria-label="Documento original"` y desplazamiento con flechas (WCAG 2.1.1). El zoom con pellizco del navegador sigue funcionando.
- Cada página es un `canvas` con `role="img"` y `aria-label="Página 2 de 3 del documento original"`. Los datos que importan están en los campos, que son texto.
- Las marcas (apartado 7) son `div` con `aria-hidden="true"` posicionados con `FieldLocation` (puntos PDF, origen arriba a la izquierda) por el factor de escala de la página renderizada; se recalculan al cambiar el zoom.
- Estados del visor: cargando («Cargando el documento…» con barra indeterminada), error («No se puede mostrar el PDF aquí. [Descargar el PDF]», con enlace de descarga; los campos siguen siendo utilizables), PDF cifrado o corrupto no llega aquí (queda `failed`).

## 5. Revisión: contenido del panel de datos

### 5.1 Avisos (motivos de RF-IN-05)

Un bloque «Para revisar» arriba con una tarjeta por motivo de `review_reasons` (`BaseAlert` con acción «Ir al dato»). Cada una dice qué pasa y qué hacer según su gravedad:

| `severity` | Qué exige | Control de la tarjeta |
|---|---|---|
| `blocking` | Corregirlo (falta el dato) | Solo «Ir al dato» |
| `needs_acknowledgment` | Corregirlo o aceptarlo tal cual | «Ir al dato» y casilla «Lo dejo así» (44 px, etiqueta visible). **Una casilla por código de aviso**, no por aviso: el servidor acepta por código al aprobar, así que marcarla vale para todos los avisos de ese código del documento. La lleva la primera tarjeta de cada código y, si hay más de uno, su etiqueta lo dice: «Lo dejo así (los 2 avisos de este tipo)». Marcada, el código entra en `acknowledged` al aprobar |
| `informative` | Mirarlo | «Ir al dato». Aprobar ya es la confirmación |

Si el usuario corrige el dato y guarda, el servidor recalcula y el aviso desaparece (o cambia). Una casilla marcada se pierde si ya no queda ningún aviso de ese código. El recuento «Te quedan N avisos» cuenta los bloqueantes y los avisos aceptables de códigos sin aceptar: lo que el servidor admitirá al aprobar. Las tarjetas se ordenan: bloqueantes, por aceptar, informativas. Su gravedad también se dice con texto («Hay que corregirlo», «Corrígelo o déjalo así», «Solo para que lo mires»), no solo con color ni icono. El anuncio de que hay avisos va en el encabezado de la sección, no en una región viva.

Texto por código (claves en 9.4). Importes y diferencia vienen del servidor; el front solo los formatea con `Intl` es-ES, que agrupa los millares a partir de cinco cifras (1300,00 €, 13.000,00 €), igual que el `detail` del servidor. En los motivos con cifras: «En el documento pone 1300,00 € y según la cuenta son 1210,00 € (diferencia 90,00 €).»

**`contenido_sospechoso`** va primero, con tono warning reforzado y un icono distinto: es una cuestión de seguridad, no un fallo de lectura. No se muestra nunca el texto sospechoso (la API tampoco lo da, y repetirlo sería darle altavoz): solo dónde estaba (`source`: texto, OCR o datos internos del PDF; `page` si la hay). Texto: «Este documento contiene frases que parecen dirigidas a un sistema automático, no a una persona. Kapataz las ha tratado como un texto más y no les ha hecho caso. Mira el documento antes de aprobar. Si no te cuadra, exclúyelo.» Es de tipo `needs_acknowledgment`: «Lo he mirado y lo dejo así». Si hay página, el botón «Ir al dato» pasa a «Ver la página 2».

### 5.2 Campos

Orden: tipo y número; fechas; **emisor**; **cliente** (con NIF y dirección); **líneas**; desglose de IVA; retención; garantía; totales. Campos de la API: `number`, `issue_date`, `valid_until` (solo presupuestos), `due_date` (solo facturas), `subject` (asunto: lo que el documento dice del trabajo u obra; texto libre, máx. 200; sin indicador de confianza si la IA no lo leyó), `issuer`, `customer`, `lines[]` (concepto, cantidad, unidad, precio unitario, descuento, importe, IVA), `vat_breakdown[]`, `reverse_charge`, `withholding_rate/amount`, `guarantee_rate/amount`, `total`, `amount_due`.

- Cada campo es un `BaseField` con su etiqueta visible. Importes: `inputmode="decimal"`, sufijo «€», acepta coma o punto y se envía como cadena con punto (`"1210.00"`, patrones del esquema). Porcentajes con sufijo «%». Fechas con `type="date"` (selector nativo del móvil).
- Un campo con confianza `low` o nombrado por un motivo lleva encima `BaseBadge tone="warning"` «Revisa este dato» y un borde izquierdo grueso `warning`; si además está pendiente su error de formato, manda el error (`danger`). Confianza `medium`: sin marca; el campo no se resalta para no habituar al usuario a ignorar las marcas. Confianza `high`: nada.
- «Verlo en el documento» (botón de 44 px, ghost) en cada campo dudoso con `location`; sin `location` (la API no siempre la da) no hay botón y se muestra, en la ayuda del campo, «No hemos podido señalar este dato en el PDF; búscalo en el documento».
- Al enfocar un campo con `location`, el visor salta a su página y lo marca como activo (apartado 7). Sin movimiento animado.
- Líneas: en escritorio, tabla editable (`<table>` con `<th scope="col">`); en móvil, tarjeta por línea con sus campos apilados y «Quitar línea» y, al final, «Añadir línea» (44 px). Se confirma «Quitar línea» con «Deshacer» en lugar de hoja.
- Lo que el documento no trae se deja vacío y editable; no se rellena nada por inferencia en el cliente.
- Pie: base, IVA por tipo, retención, total y líquido: valores de la extracción en un resumen de solo lectura con `tabular-nums` (`text-2xl` en el total), junto a lo que dicen las líneas cuando el servidor lo da en un motivo. Los campos editables de totales están en el formulario, el pie los refleja sin recalcular.
- «Guardar cambios» envía el objeto completo (`PUT .../extraction`). Éxito: «Cambios guardados» y los avisos se actualizan con lo que devuelve el servidor. Error 422: los mensajes por campo (`FieldError.loc`) se asocian al campo con `aria-describedby`, se anuncian con `role="alert"` y el foco va al primero. Cambios sin guardar: al salir, aviso de «Tienes cambios sin guardar» con «Guardar», «Salir sin guardar» y «Seguir editando».

### 5.3 Corregir, aprobar y las condiciones de RN-08

- «Aprobar»: `POST .../approve` con `acknowledged` (las casillas marcadas) y `customer_id` (5.5). Éxito: se anuncia «Aprobado. Ya cuenta para tus consultas.» y, si quedan documentos para revisar, el panel de resultado ofrece «Revisar el siguiente» (primario) y «Volver a la lista»; el foco va al mensaje.
- 409 `aprobacion-bloqueada`: se muestra `BaseAlert` danger «No se puede aprobar todavía. Te falta resolver: …» con la lista de `pending_reasons` traducida, cada una enlazada a su campo (`field`); el foco va a la alerta y «Ir al primero» lleva al campo. Los motivos que el servidor dice pendientes pero cuya casilla estaba sin marcar quedan resaltados.
- Otros 409 (estado cambiado desde otra pestaña): «Este documento ha cambiado mientras lo mirabas. Hemos cargado su estado actual.» y se recarga el detalle.
- Mientras `approve` va en curso, el botón en `loading`.

### 5.4 Excluir y volver a revisar

- **Excluir un documento en revisión**: sin hoja; se ejecuta y aparece «Excluido. No cuenta para nada. [Deshacer]» (Deshacer = `reopen`), fijo hasta que el usuario se va.
- **Excluir uno aprobado**: hoja de confirmación de §Diseño (foco inicial en «Cancelar»; no es botón fiscal ni lleva candado, porque no hay consecuencia fiscal). Título «Quitar del histórico». Cuerpo: «Dejará de contar para tus consultas y precios, y se recalculará lo que dependía de él. Podrás volver a revisarlo.» Botones: «Cancelar» / «Quitar del histórico» (danger).
- **Excluido**: vista de solo lectura, chip «Excluido», nota «Este documento no cuenta para nada.» y principal «Volver a revisar» (`reopen`).
- **Aprobado**: solo lectura. Los campos se muestran como texto, no como formularios, con «Aprobado el 14/03/2026» y el cliente enlazado.

### 5.5 Cliente (RF-IN-08)

Bloque «Cliente» sobre los campos del cliente, con los candidatos de `customer-candidates` (se piden al abrir un documento en revisión y tras guardar un cambio de NIF o nombre):

| Situación | Se ve | Al aprobar |
|---|---|---|
| `same_tax_id` existe | «Ya tienes a este cliente: Construcciones Ruiz (B12345678). Este documento se unirá a su ficha.» (success, sin controles) | `customer_id` = null (el servidor lo une por NIF) |
| No hay mismo NIF y hay `similar` | Grupo de radio «¿Es alguno de estos clientes?» con cada candidato (nombre, NIF, dirección) y «Es un cliente nuevo» (marcado por defecto). Las opciones son filas de 56 px | `customer_id` del elegido, o null si es nuevo |
| Ninguno | «Cliente nuevo: se creará al aprobar.» | `customer_id` = null |
| Aprobado | «Cliente: Construcciones Ruiz» (de `customer`) | — |

Nunca se fusiona sin que el usuario lo elija (parecidos por nombre). La elección se pierde si cambia el NIF o el nombre y vuelven candidatos distintos; en ese caso se avisa «Hemos vuelto a buscar clientes parecidos».

## 6. Fallos y descartes

**No importado (`discarded`)**: tarjeta con «No se importa: es un albarán de un proveedor», seguida de «Si no es así, dinos qué es:» y dos botones de 44 px, «Es una factura» / «Es un presupuesto» (`reclassify`, con `loading`). Sin hoja: no pierde nada y vuelve a la cola («Analizando»).

**Fallo (`failed`)**: tarjeta danger con el motivo y qué hacer; «Reintentar» (`retry`) solo si `failure_retriable`. Textos por `failure`:

| Código | Texto | Acción |
|---|---|---|
| `encrypted` | «El PDF está protegido con contraseña. Quítale la contraseña y vuelve a subirlo.» | — |
| `unreadable` | «No se ha podido leer este PDF: está dañado o es una imagen sin texto legible. Prueba con otra copia.» | — |
| `too_large` | «El documento es demasiado grande para leerlo. Prueba a dividirlo.» | — |
| `pseudonymization_failed` | «No hemos podido ocultar los datos personales del documento y, por eso, no se ha enviado a la IA. Inténtalo de nuevo; si sigue igual, escríbenos.» | Reintentar |
| `ai_unavailable` | «La IA no está disponible ahora mismo. Se reintentará sola; también puedes probar ahora.» | Reintentar |
| `ai_limit_reached` | «Has usado todo el límite de IA de este mes. Este documento está guardado y se leerá cuando se renueve.» | Reintentar (por si ya se renovó) |
| `invalid_extraction` | «La IA no ha dado un resultado que podamos usar. Puedes probar de nuevo.» | Reintentar |
| `internal` | «Algo ha ido mal por nuestra parte. Inténtalo de nuevo; si sigue igual, escríbenos.» | Reintentar |

`BaseAlert` danger con `role="alert"` solo cuando el fallo aparece mientras el usuario mira; al cargar la pantalla ya fallada, `role="status"` (`quiet`). Tras «Reintentar» el chip pasa a «Esperando» y el foco se queda en el botón con «Reintentando…».

## 7. Resaltado de campos dudosos sobre el PDF

Tokens nuevos (en los tres bloques de `tokens.css`, iguales en claro y oscuro porque la página del PDF es siempre blanca):

| Token | Valor | Uso |
|---|---|---|
| `--color-mark` | `#7A4A00` | Contorno de los campos dudosos |
| `--color-mark-bg` | `rgb(122 74 0 / 0.16)` | Relleno translúcido |
| `--color-mark-active` | `#B04E24` | Contorno del campo activo (enfocado o elegido) |

Contrastes medidos (WCAG 2.x): contorno `mark` contra la página blanca, **7,48:1**; `mark-active` contra blanca, **5,30:1** (mínimo 3:1 en componentes); el relleno sobre blanco da `#EAE2D6`, donde el texto del PDF (negro) mantiene **16,3:1** y `#3A2E28` **10,2:1** (mínimo 4,5:1), de modo que la marca no resta legibilidad al texto debajo. `mark` contra su relleno: 5,82:1.

- **Dudoso**: contorno discontinuo de 3 px (`border-dashed`), relleno `mark-bg`, radio 4 px y 4 px de margen alrededor de la caja.
- **Activo**: contorno sólido de 4 px en `mark-active` y relleno `mark-bg`. Dudoso y activo se distinguen por el trazo (discontinuo/sólido) y el grosor, no solo por el tono.
- Cada marca lleva un número en una pastilla pequeña en su esquina superior izquierda (12 px mínimo, texto `on-primary` sobre `mark-active` o `mark`), que se corresponde con el número de la tarjeta de aviso y con la insignia del campo en el formulario («Revisa este dato · 2»).
- En `forced-colors: active`, contorno `CanvasText` (el relleno se anula).
- Las marcas no son interactivas (`pointer-events: none`) para no bloquear la selección de texto ni el desplazamiento táctil.

## 8. Accesibilidad (WCAG 2.2 AA) específica de estas pantallas

- **Foco**: anillo de §Diseño. Al abrir la revisión, el foco va al `h1`. Tras guardar, aprobar o reintentar, el foco va al mensaje de resultado (que tiene `tabindex="-1"`), nunca se pierde por quitar un botón del DOM. Al volver de la lista a una fila, se recupera la fila.
- **Teclado**: todo con Tab y Intro/Espacio. Pestañas del móvil con flechas. Visor: flechas desplazan, los botones de página y zoom son botones normales. No hay atajos de una sola tecla. «Ir al dato» lleva el foco al campo (no solo desplaza).
- **Anuncios**: región `status` única en la lista (apartado 3.2); en la revisión, una región `status` para «Cambios guardados», «Aprobado» y «Excluido»; `role="alert"` solo para errores que interrumpen (422, 409 bloqueado, fallo de red al guardar). El cambio de página del visor se anuncia («Página 2 de 3») en la región educada.
- **Objetivos**: 44 px en todo; filas de lista de 56 px; botón de aprobar de 48 px; 8 px entre objetivos. Las marcas del PDF no son objetivos.
- **Color**: ningún estado ni marca depende del color. Insignias con icono y texto; dudosos con trazo y número; gravedad con texto.
- **Movimiento**: spinners y salto de página del visor sin animación con `prefers-reduced-motion`.
- **Reflujo**: a 320 px y zoom 200 % sin desplazamiento horizontal de la página; el contenedor del PDF es el único con desplazamiento propio, y los encabezados de la lista se transforman en tarjetas (< 640 px).
- **Entrada redundante (3.3.7)**: no se pide dos veces lo ya dado; lo que se corrige se conserva al pasar de pestaña.

## 9. Microcopias (claves i18n propuestas)

Convención: `documents.*`. Plurales con la sintaxis de `vue-i18n` (`|`). Parámetros entre llaves. Tuteo, sin exclamaciones.

### 9.1 Pantalla, subida y listado

| Clave | Texto |
|---|---|
| `documents.title` | Documentos |
| `documents.upload.title` | Importa tus documentos |
| `documents.upload.choose` | Elegir PDF |
| `documents.upload.dropHere` | Suelta aquí tus PDF o elige archivos |
| `documents.upload.hint` | Puedes elegir varios a la vez. Máximo 20 MB cada uno. |
| `documents.upload.busy.waiting` | Hay muchas subidas en curso. Seguimos en unos segundos… |
| `documents.upload.busy.giveUp` | Hay demasiadas subidas en curso y no se han podido subir estos documentos. Inténtalo de nuevo en un minuto. |
| `documents.upload.uploading` | Subiendo {count} documentos… \| Subiendo 1 documento… |
| `documents.upload.batch` | Subiendo tanda {current} de {total} |
| `documents.upload.imported` | {name}: subido. Ahora se lee. |
| `documents.upload.duplicate` | {name} ya lo tenías: lo subiste el {date}. No se ha duplicado. |
| `documents.upload.duplicateLink` | Ver el que ya está |
| `documents.upload.rejected.noPdf` | {name}: no es un PDF. Sube el archivo en formato PDF. |
| `documents.upload.rejected.tooBig` | {name}: pesa más de 20 MB. Reduce el PDF o súbelo por partes. |
| `documents.upload.rejected.other` | {name}: no se ha podido subir. Inténtalo de nuevo. |
| `documents.upload.tooMuch` | La subida es demasiado grande. Sube menos documentos a la vez. |
| `documents.upload.summary` | Subidos {imported}, repetidos {duplicates}, rechazados {rejected}. |
| `documents.upload.dismiss` | Cerrar el resultado de la subida |
| `documents.filter.review` | Para revisar |
| `documents.filter.processing` | En proceso |
| `documents.filter.approved` | Aprobados |
| `documents.filter.problems` | Con problemas |
| `documents.filter.excluded` | Excluidos |
| `documents.list.label` | Lista de documentos |
| `documents.list.more` | Ver más |
| `documents.list.refresh` | Actualizar |
| `documents.list.reviewFirst` | Revisar el primero |
| `documents.list.uploadedAt` | Subido el {date} |
| `documents.progress.running` | Leyendo {done} de {total} documentos |
| `documents.progress.started` | Leyendo {count} documentos |
| `documents.progress.done` | Terminado: {review} para revisar, {discarded} no importados, {failed} con problemas. |
| `documents.empty.none.title` | Sube tus facturas y presupuestos antiguos |
| `documents.empty.none.body` | Kapataz aprende de ellos quiénes son tus clientes y qué precios cobras. |
| `documents.empty.none.privacy` | Los PDF y las fotos no se envían a la IA. Solo le llega su texto, tras sustituir los datos personales que reconoce Kapataz. |
| `documents.empty.review` | No tienes documentos para revisar. Todo al día. |
| `documents.empty.filter` | Aquí no hay nada todavía. |
| `documents.loading` | Cargando documentos |
| `documents.error.list` | No se han podido cargar tus documentos. No se ha perdido nada. Vuelve a intentarlo. |
| `documents.error.retry` | Reintentar |
| `documents.offline` | Sin conexión. Puedes mirar lo que ya has abierto, pero no subir ni aprobar hasta que vuelva. |
| `documents.readOnly` | Tu suscripción ha terminado. Puedes ver tus documentos, pero no subir ni cambiar nada. |
| `documents.ai.unavailable.title` | La IA no está disponible ahora mismo |
| `documents.ai.unavailable.body` | Los documentos que subas se guardan y se leerán cuando vuelva. |
| `documents.ai.limit.title` | Has usado todo el límite de IA de este mes |
| `documents.ai.limit.body` | Los documentos nuevos se guardan, pero no se leerán hasta que se renueve. Lo que ya está leído lo puedes revisar y aprobar con normalidad. |
| `documents.ai.limit.renews` | Se renueva el {date}. |
| `documents.ai.retryAll` | Reintentar los pendientes |

### 9.2 Estados, tipos y descartes

| Clave | Texto |
|---|---|
| `documents.status.uploaded` | Esperando |
| `documents.status.read` | Analizando |
| `documents.status.needs_review` | Para revisar |
| `documents.status.ready` | Listo para aprobar |
| `documents.status.approved` | Aprobado |
| `documents.status.discarded` | No importado |
| `documents.status.excluded` | Excluido |
| `documents.status.failed` | No se ha podido leer |
| `documents.kind.factura` | Factura emitida |
| `documents.kind.presupuesto` | Presupuesto |
| `documents.kind.factura_proveedor` | Factura de un proveedor |
| `documents.kind.albaran_proveedor` | Albarán de un proveedor |
| `documents.kind.oferta_proveedor` | Oferta de un proveedor |
| `documents.kind.otro` | Otro documento |
| `documents.history.badge` | Del histórico |
| `documents.history.note` | Este documento no lo ha emitido Kapataz: es de tu histórico y no se puede editar una vez aprobado. |
| `documents.discard.carta_comunidad` | No se importa: es una carta de una comunidad de propietarios. |
| `documents.discard.hoja_de_pedido` | No se importa: es una hoja de pedido. |
| `documents.discard.parte_de_trabajo` | No se importa: es un parte de trabajo. |
| `documents.discard.desconocido` | No se importa: no es una factura, un presupuesto ni un albarán. |
| `documents.reclassify.ask` | Si no es así, dinos qué es: |
| `documents.reclassify.invoice` | Es una factura |
| `documents.reclassify.quote` | Es un presupuesto |

### 9.3 Revisión

| Clave | Texto |
|---|---|
| `documents.review.back` | Documentos |
| `documents.review.tabData` | Datos |
| `documents.review.tabDocument` | Documento |
| `documents.review.viewDocument` | Ver el documento |
| `documents.review.documentHeading` | Documento original |
| `documents.review.dataHeading` | Datos extraídos |
| `documents.review.backToData` | Volver a los datos |
| `documents.review.processing` | Estamos leyendo este documento. Los datos aparecerán aquí en unos instantes. |
| `documents.review.notFound` | Este documento no existe o ya no está disponible. |
| `documents.review.stale` | Este documento ha cambiado mientras lo mirabas. Hemos cargado su estado actual. |
| `documents.review.pending` | Te quedan {count} avisos por resolver \| Te queda 1 aviso por resolver |
| `documents.review.allClear` | Todo revisado. Puedes aprobarlo. |
| `documents.review.reasonsTitle` | Para revisar |
| `documents.review.goToField` | Ir al dato |
| `documents.review.seeOnPage` | Ver la página {page} |
| `documents.review.showInPdf` | Verlo en el documento |
| `documents.review.noLocation` | No hemos podido señalar este dato en el PDF; búscalo en el documento. |
| `documents.review.flag` | Revisa este dato |
| `documents.review.severity.blocking` | Hay que corregirlo |
| `documents.review.severity.needs_acknowledgment` | Corrígelo o déjalo así |
| `documents.review.severity.informative` | Solo para que lo mires |
| `documents.review.keep` | Lo dejo así |
| `documents.review.keepAll` | Lo dejo así (los {count} avisos de este tipo) |
| `documents.review.unsaved.title` | Tienes cambios sin guardar |
| `documents.review.unsaved.save` | Guardar |
| `documents.review.unsaved.leave` | Salir sin guardar |
| `documents.review.unsaved.stay` | Seguir editando |
| `documents.action.save` | Guardar cambios |
| `documents.action.saved` | Cambios guardados |
| `documents.action.approve` | Aprobar |
| `documents.action.approved` | Aprobado. Ya cuenta para tus consultas. |
| `documents.action.next` | Revisar el siguiente |
| `documents.action.backToList` | Volver a la lista |
| `documents.action.exclude` | Excluir |
| `documents.action.excluded` | Excluido. No cuenta para nada. |
| `documents.action.undo` | Deshacer |
| `documents.action.reopen` | Volver a revisar |
| `documents.action.retry` | Reintentar |
| `documents.action.retrying` | Reintentando… |
| `documents.exclude.title` | Quitar del histórico |
| `documents.exclude.body` | Dejará de contar para tus consultas y precios, y se recalculará lo que dependía de él. Podrás volver a revisarlo. |
| `documents.exclude.confirm` | Quitar del histórico |
| `documents.exclude.cancel` | Cancelar |
| `documents.excluded.note` | Este documento no cuenta para nada. |
| `documents.approved.on` | Aprobado el {date} |
| `documents.approve.blocked.title` | No se puede aprobar todavía |
| `documents.approve.blocked.body` | Te falta resolver: |
| `documents.approve.blocked.first` | Ir al primero |
| `documents.error.save` | No se han guardado los cambios. Revisa los datos marcados. |
| `documents.error.network` | No se ha podido completar la acción. No se ha guardado nada. Inténtalo de nuevo. |

### 9.4 Motivos de revisión (`review_reasons[].code`)

`{field}` es la etiqueta del campo que trae la API (`extraction.fields[].label`, buscada por `reason.field`; por ejemplo «el NIF del cliente» o «el importe de la línea 2») y `{Field}`, la misma con mayúscula inicial. Si el motivo no trae campo o la etiqueta no está, se usa la clave `…Generic` (R4-13, 30/11/2026).

| Clave | Texto |
|---|---|
| `documents.reason.linea_no_cuadra` | {Field} no coincide con cantidad por precio. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}). |
| `documents.reason.linea_no_cuadraGeneric` | El importe de una línea no coincide con cantidad por precio. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}). |
| `documents.reason.base_no_cuadra` | La base imponible no coincide con la suma de las líneas. En el documento pone {printed} y según las líneas son {expected} (diferencia {difference}). |
| `documents.reason.cuota_iva_no_cuadra` | La cuota de IVA no coincide con la base por el tipo. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}). |
| `documents.reason.retencion_no_cuadra` | La retención de IRPF no coincide con la base por el porcentaje. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}). |
| `documents.reason.total_no_cuadra` | El total no coincide con la base más el IVA, menos la retención de IRPF si la hay. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}). |
| `documents.reason.garantia_no_cuadra` | La garantía retenida no coincide con el porcentaje indicado. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}). |
| `documents.reason.liquido_no_cuadra` | El líquido a cobrar no coincide con el total menos la garantía. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}). |
| `documents.reason.falta_nif_cliente` | Falta el NIF del cliente. Escríbelo si aparece en el documento. Sin él, no podremos reconocer a este cliente en otros documentos. |
| `documents.reason.nif_no_valido` | {Field} no parece válido (el dígito de control no sale). Compáralo con el documento. |
| `documents.reason.nif_no_validoGeneric` | Uno de los NIF no parece válido (el dígito de control no sale). Compáralo con el documento. |
| `documents.reason.falta_dato` | Falta {field}. Complétalo para poder aprobar el documento. |
| `documents.reason.falta_datoGeneric` | Falta un dato imprescindible. Complétalo para poder aprobar el documento. |
| `documents.reason.confianza_baja` | No estamos seguros de haber leído bien {field}. Compáralo con el documento. |
| `documents.reason.confianza_bajaGeneric` | No estamos seguros de haber leído bien este dato. Compáralo con el documento. |
| `documents.reason.contenido_sospechoso` | Este documento contiene frases que parecen dirigidas a un sistema automático, no a una persona. Kapataz las ha tratado como un texto más y no les ha hecho caso. Mira el documento antes de aprobar. Si no te cuadra, exclúyelo. |
| `documents.reason.contenido_sospechoso.keep` | Lo he mirado y lo dejo así |
| `documents.reason.contenido_sospechosoKeepAll` | Lo he mirado y lo dejo así (los {count} avisos de este tipo) |
| `documents.suspicious.text` | Estaba en el texto del documento. |
| `documents.suspicious.ocr` | Estaba en una parte escaneada del documento. |
| `documents.suspicious.metadata` | Estaba en los datos internos del PDF. |

### 9.5 Cliente

| Clave | Texto |
|---|---|
| `documents.customer.title` | Cliente |
| `documents.customer.existing` | Ya tienes a este cliente: {name} ({taxId}). Este documento se unirá a su ficha. |
| `documents.customer.pick` | ¿Es alguno de estos clientes? |
| `documents.customer.new` | Es un cliente nuevo |
| `documents.customer.willCreate` | Cliente nuevo: se creará al aprobar. |
| `documents.customer.linked` | Cliente: {name} |
| `documents.customer.refreshed` | Hemos vuelto a buscar clientes parecidos. |
| `documents.customer.noTaxId` | sin NIF |

### 9.6 Campos y visor

| Clave | Texto |
|---|---|
| `documents.field.issuer` | Quién emite |
| `documents.field.customer` | Cliente |
| `documents.field.name` | Nombre |
| `documents.field.taxId` | NIF |
| `documents.field.address` | Dirección |
| `documents.field.number` | Número |
| `documents.field.issueDate` | Fecha |
| `documents.field.validUntil` | Válido hasta |
| `documents.field.dueDate` | Vencimiento |
| `documents.field.subject` | Asunto |
| `documents.field.subjectHelp` | Lo que el documento dice del trabajo u obra, si consta |
| `documents.field.lines` | Líneas |
| `documents.field.concept` | Concepto |
| `documents.field.quantity` | Cantidad |
| `documents.field.unit` | Unidad |
| `documents.field.unitPrice` | Precio unitario |
| `documents.field.discount` | Descuento |
| `documents.field.amount` | Importe |
| `documents.field.vatRate` | IVA |
| `documents.field.addLine` | Añadir línea |
| `documents.field.removeLine` | Quitar la línea {n} |
| `documents.field.lineRemoved` | Línea quitada |
| `documents.field.vat` | Desglose de IVA |
| `documents.field.base` | Base |
| `documents.field.reverseCharge` | Con inversión del sujeto pasivo |
| `documents.field.withholdingRate` | Retención de IRPF (%) |
| `documents.field.withholdingAmount` | Retención de IRPF |
| `documents.field.guaranteeRate` | Garantía (%) |
| `documents.field.guaranteeAmount` | Garantía |
| `documents.field.total` | Total |
| `documents.field.amountDue` | Líquido a cobrar |
| `documents.field.empty` | No consta |
| `documents.pdf.region` | Documento original |
| `documents.pdf.page` | Página {page} de {total} |
| `documents.pdf.pageImage` | Página {page} de {total} del documento original |
| `documents.pdf.prev` | Página anterior |
| `documents.pdf.next` | Página siguiente |
| `documents.pdf.zoomIn` | Acercar |
| `documents.pdf.zoomOut` | Alejar |
| `documents.pdf.fit` | Ajustar al ancho |
| `documents.pdf.loading` | Cargando el documento… |
| `documents.pdf.error` | No se puede mostrar el PDF aquí. |
| `documents.pdf.download` | Descargar el PDF |

### 9.7 Fallos (`failure`)

| Clave | Texto |
|---|---|
| `documents.failure.encrypted` | El PDF está protegido con contraseña. Quítale la contraseña y vuelve a subirlo. |
| `documents.failure.unreadable` | No se ha podido leer este PDF: está dañado o es una imagen sin texto legible. Prueba con otra copia. |
| `documents.failure.too_large` | El documento es demasiado grande para leerlo. Prueba a dividirlo. |
| `documents.failure.pseudonymization_failed` | No hemos podido ocultar los datos personales del documento y, por eso, no se ha enviado a la IA. Inténtalo de nuevo; si sigue igual, escríbenos. |
| `documents.failure.ai_unavailable` | La IA no está disponible ahora mismo. Se reintentará sola; también puedes probar ahora. |
| `documents.failure.ai_limit_reached` | Has usado todo el límite de IA de este mes. Este documento está guardado y se leerá cuando se renueve. |
| `documents.failure.invalid_extraction` | La IA no ha dado un resultado que podamos usar. Puedes probar de nuevo. |
| `documents.failure.internal` | Algo ha ido mal por nuestra parte. Inténtalo de nuevo; si sigue igual, escríbenos. |

## 10. Componentes base añadidos

| Componente | Props y estados | Uso en esta fase |
|---|---|---|
| `BaseBadge` | `tone`: `neutral`, `progress` (spinner), `success`, `warning`, `danger`, `draft` (borde discontinuo). Icono + texto siempre; 28 px de alto visual | Estado de documento, «Del histórico», «Revisa este dato». Sustituye al «chip de estado» de §Diseño cuando no es pulsable |
| `BaseAlert` | `tone`: `info`, `success`, `warning`, `danger`; `title`; `quiet` (fuerza `role="status"`); ranuras `default` y `actions`. `danger` usa `role="alert"`, el resto `role="status"` | Avisos de IA, motivos de revisión, fallos, resultados |

Los chips pulsables (fichas de filtro) no son `BaseBadge`: son botones de 44 px con `aria-pressed`, implementados en la vista con los mismos tokens (`bg-surface-alt`, `border-border-strong`, y `bg-primary text-on-primary` si están activos).

Pendientes de construir en `features/documents` (no son base): visor de PDF con marcas, fila de documento, tarjeta de motivo, campo con insignia de revisión, grupo de candidatos de cliente, hoja de confirmación (§Diseño, si no existe aún).

## 11. Propuestas para Borja (la API o el plan no lo cubren)

- **P1. Quitar un fallo definitivo.** Un PDF cifrado, ilegible o demasiado grande (`failure_retriable = false`) no se puede reintentar y, según el diseño de la API, tampoco hay forma de apartarlo (el estado `failed` no pasa por `exclude`; a confirmar con `backend-fastapi`), así que queda para siempre en «Con problemas». Propuesta: permitir `exclude` (o un borrado de la fila, sin tocar histórico) en `failed` y `discarded`.
- **P2. Contar avisos en el listado.** `DocumentSummaryOut` no trae el número de motivos de revisión. «3 avisos» en cada fila ahorra abrir documentos para saber cuáles son los complicados. Propuesta: `review_reason_count` en el resumen.
- **P3. Reintentar en lote.** No hay ruta de reintento múltiple; con el límite de IA agotado o una caída, el usuario tendría que pulsar documento por documento. De momento el cliente hace los reintentos en secuencia, de uno en uno. Propuesta: `POST /api/documents/retry` con una lista, o reintento automático al renovarse el límite.
- **P4. Estado y fecha del límite de IA.** La API solo avisa cuando ya ha fallado un documento. Para avisar antes de subir y decir «se renueva el 1 de diciembre» hace falta un dato de consumo de la cuenta (el de la barra de consumo de §Diseño, ADR-028). Sin él, el texto no lleva fecha y el aviso aparece solo tras el primer fallo.
- **P5. Aviso de IA antes de la primera importación.** RNF-01 dice que el usuario lo sabe antes de usar la IA, y §Microcopias lo describe para el asistente. Propongo reutilizar la misma hoja (aceptar una vez, con una línea sobre la importación) antes de la primera subida. Si Borja prefiere que la aceptación sea una sola, hace falta guardarla en la cuenta; hoy no consta en la API. **Resuelta** (Bloque 10, fase 2): una sola aceptación, guardada por usuario.
- **P6. Contador por estado.** Las fichas de filtro no pueden mostrar cuántos hay en cada una sin descargar todo el listado. Propuesta: `GET /api/documents/counts`.
- **P7. Ver la extracción original frente a la corregida.** La API conserva la extracción anterior pero solo devuelve la vigente. No hace falta para esta fase.
