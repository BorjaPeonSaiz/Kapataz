# Diseño de presupuestos (Bloque 7, fase 2.0)

> Responsable: `ui-ux`. Implementa `arquitecto-vue` (pantallas) y `backend-fastapi` (PDF); comprueba `qa-testing`. Amplía §Diseño de [`02-arquitectura.md`](./02-arquitectura.md), que sigue mandando en paleta, tipografía, componentes y accesibilidad general, y sigue la forma de [`06-diseno-chat.md`](./06-diseno-chat.md). Requisitos: RF-PR-01 a RF-PR-06 y RF-PR-08, RF-CF-02, RN-04, RN-06, RN-07, RN-F-13 (solo lo que toca al presupuesto), RNF-09, RNF-10, RNF-11. Fuera de alcance: convertir en factura y facturación por fases (Bloque 8), voz (Bloque 9), pantalla de consumo y menú completo (Bloque 10), alta del logotipo (RF-CF-01, primer arranque).

Dos cosas del boceto de `docs/02` §Diseño («Presupuesto en el editor») quedan sustituidas, por decisión del encargo: el borrador **ya tiene número** (no hay «sin número definitivo») y **no hay botón «Marcar enviado»**: un borrador pasa a «Enviado» al compartirlo o descargarlo, tras una hoja de confirmación (apartado 6). Ver también la decisión 6 (el tipo de IVA ya no es un selector).

## 1. Decisiones que conviene conocer

1. **El presupuesto no es un documento fiscal y no se dibuja como tal.** El candado, el fondo `issued-bg` y el botón `fiscal` son de la factura emitida (principio 3 y 4 de §Diseño). Un presupuesto «Enviado» se distingue del borrador por borde continuo, icono de envío y texto, pero sin candado. Ninguna acción de este bloque tiene consecuencias fiscales; las que bloquean (enviar, aceptar, rechazar) llevan hoja de confirmación sencilla, no el estilo fiscal. El botón `fiscal` no existe aún en `BaseButton` y no hace falta en el Bloque 7.
2. **El borrador se entiende sin leer.** Borde discontinuo (`draft`), fondo `surface`, chip «Borrador» con lápiz y, en la vista previa y en el PDF, la marca diagonal «BORRADOR». Enviado y posteriores: borde continuo, chip con su icono, sin marca. El número `P-2026-0014` se ve desde el alta.
3. **Se crea con cliente.** Pulsar «Nuevo presupuesto» abre un paso corto (cliente y asunto) y solo al pulsar «Crear borrador» se asigna el número y existe el borrador. Así no se acumulan borradores vacíos con número gastado. El agente, al confirmar la propuesta, crea el borrador con su número.
4. **Se guarda solo.** El editor guarda al salir de cada campo (y a los 800 ms de dejar de escribir en uno de texto), con un estado visible («Guardando…», «Guardado», «Sin guardar»). Quien trabaja desde el móvil y se queda sin cobertura no debe perder lo escrito ni tener que acordarse de pulsar nada. Hay además un botón «Guardar», siempre a la vista en la barra de abajo, para quien quiera asegurarse: guarda al momento y lo confirma (Borja, 30/12/2026).
5. **El front no calcula importes.** Cada cambio de cantidad, precio o descuento se envía y el servidor devuelve los importes de línea y los totales. Mientras llegan, los importes se atenúan y la región de estado dice «Calculando…». Nunca se pinta un importe que haya calculado la SPA.
6. **El tipo de IVA es un resultado, no un selector.** Lo decide la regla de RN-F-13 con el destinatario, la antigüedad de la vivienda y el material. El boceto de `docs/02` dibuja un selector 10 % / 21 %; aquí se muestra el tipo resultante con un «¿Por qué?» desplegable, porque dejar elegir un 10 % que la regla no admite es justo el error que la app debe evitar. Ver D3.
7. **El origen del precio no se esconde.** Cada línea con precio propuesto lleva debajo, siempre visible y sin pulsar, de dónde sale (RN-06). Si el usuario cambia el precio, se conserva el rastro: «Cambiado por ti. Antes: …». El PDF nunca imprime el origen ni la marca de material: son datos internos.
8. **Compartir no es enviar.** La app no manda nada al cliente (RF-PR-08). «Enviado» significa «has sacado el PDF para mandarlo». El cambio de estado ocurre al confirmar la hoja, antes de que se abra el menú de compartir; si el usuario cancela el menú, el presupuesto ya está en «Enviado» y se le dice (apartado 6.4).
9. **Los datos que faltan se piden, no se castigan.** Si falta algo para enviar, no se abre la hoja de confirmación: se muestra la lista de lo que falta, cada punto con «Completar» que lleva al campo. Nada se ha enviado ni cambiado.
10. **Un enviado no se edita; se crea una versión.** «Modificar» crea la versión siguiente en borrador, con el mismo número y otro número de versión. La versión enviada no cambia. Mientras exista una versión nueva sin enviar, la anterior no se puede aceptar ni rechazar (D4).
11. **La tarjeta del chat se pinta del servidor.** Todo lo que muestra (cliente, líneas, precios, origen, totales, caducidad) viene de la carga firmada, nunca del texto del modelo (S6-15). Al recargar la página se vuelve a pedir su estado al servidor; no se guarda en `sessionStorage` más que su identificador.
12. **«Confirmar» y «Descartar» en la tarjeta no llevan hoja.** Crear un borrador no tiene consecuencias fiscales ni se envía nada; el botón ya es la confirmación explícita de RN-04. Una hoja más frenaría al que tiene las manos ocupadas. Es distinto de enviar, que sí congela el documento.
13. **Textos por código, no por lo que escribe el servidor.** Como en 05 (decisión 7) y 06 (decisión 10), la SPA decide el texto por el código del error (`faltan-datos-para-enviar`, `presupuesto-no-editable`, …). El `detail` del servidor solo se usa con un código desconocido.
14. **El catálogo nunca cambia solo.** Las sugerencias del histórico se proponen y solo se añaden si el usuario pulsa «Añadir». Los precios del catálogo no se actualizan por sí mismos al llegar más facturas.
15. **Un PDF, un sistema.** El PDF del presupuesto es el mismo sistema visual de la app, sobre papel blanco, y es la base de la factura (apartado 10.7 dice qué cambia).

## 2. Qué necesita cada pieza del servidor

No se fija la forma del JSON; es la información que hace falta. `arquitecto-python` y `backend-fastapi` la definen y `arquitecto-vue` la adapta. Lo marcado con (S) es un supuesto que conviene confirmar.

| Pieza | Información necesaria |
|---|---|
| Listado | Por presupuesto: id, número, versión actual, estado, cliente (nombre), asunto, fecha, `valid_until`, base y total (o «IVA pendiente»), nº de líneas sin precio, y si hay una versión posterior en borrador. Filtro por estado, búsqueda `q` (número, cliente, asunto), paginación por cursor y recuento del filtro calculado por el servidor |
| Editor | Cabecera (`customer`, `subject`, `recipient_type`, `dwelling_over_two_years`, `valid_days`, `valid_until`, condiciones y notas), líneas (id, orden, concepto, cantidad, unidad, precio, descuento %, `is_material`, `outside_works`, importe de línea) y totales ya calculados. Un `revision` (o ETag) por presupuesto para el 409 |
| Origen del precio | Por línea, `price_source`: `kind` (`catalog`, `history_median`, `similar_quote`, `manual`, `none`), `sample_count`, `min`, `max`, `excluded_count` (atípicos descartados, RN-07), referencia al documento (`reference_id` y `reference_kind`: `catalog_item`, `quote` o `historical_quote`, con el número si existe vista). Cuando el usuario cambia a mano un precio propuesto, la línea conserva, en columnas tipadas (sin `jsonb`), el **precio propuesto** y **su origen** (tipo y, según el caso, muestras, rango, excluidas o referencia); con eso se pinta «Cambiado por ti. Antes: …» |
| Totales | Base, descuentos por línea ya aplicados, desglose por tipo de IVA (`rate`, `base`, `amount`), total, `vat_status` (`resolved` / `pending`), motivo (`recipient`, `dwelling`, `material_share`) y `material_share_pct` |
| Faltan datos para enviar | Error 422 `faltan-datos-para-enviar` con lista `missing` de `{ field, line_id? }`; `field` solo puede valer `lines`, `line_price` (con `line_id`), `recipient_type`, `dwelling_over_two_years` o `issuer` (no hay «Mis datos»: el PDF enviado se quedaría para siempre sin decir de quién es; Borja, 22/12/2026); el cliente no puede faltar nunca (se elige al crear y no cambia, ADR-034). Una línea sin precio impide enviar; un precio 0 puesto a propósito no |
| Enviar (compartir o descargar de un borrador) | Tres peticiones (fase 2.4): `GET /send-summary`, sin efecto, con lo que ve la hoja (cliente, total, `valid_until` si se envía hoy, marca de demostración, datos que faltan y `lock_version`); `POST /send`, que pasa a «Enviado»; y `GET /pdf`, que devuelve el PDF ya sin la marca y se puede repetir sin cambiar el estado (Safari/iOS) |
| Versiones | Lista por presupuesto: número de versión, estado, fecha, total; cuál es la vigente; versión que sustituye a cuál |
| Vista previa | `GET` del PDF con la sesión (sin URL pública). Borrador: con la marca «BORRADOR»; enviado y posteriores: sin ella. En la demo, con la marca de demostración siempre |
| Propuesta del agente | Carga firmada: `title` y `summary` en llano, cliente (existente, o nuevo con nombre ya restituido), líneas con su `price_source` y totales calculados por el dominio, `expires_at`, `status`, y tras confirmar, el resultado (id y número del presupuesto). Consultable por id (para la recarga) y con respuesta idempotente al confirmar dos veces |
| Catálogo | Concepto, unidad, precio de referencia, `is_material`, estado (`active`/`archived`), y por sugerencia: concepto, unidad, precio, `sample_count`, `min`, `max`, `excluded_count`. Solo sugerencias con 3 o más muestras (RN-07) |
| Número | (S) En la v1 no se borra ningún presupuesto (un borrador tampoco, Borja, fase 1, P3), así que los números `P-AAAA-NNNN` no se reutilizan ni quedan huecos por borrados. Lo único que se descarta es una versión nueva sin enviar, que no gasta número |

## 3. Pantallas y estados

### 3.1 Rutas

| Ruta | Pantalla | Quién la ve |
|---|---|---|
| `/presupuestos` | Listado | Toda sesión; cabecera con enlace «Presupuestos» |
| `/presupuestos/nuevo` | Paso de alta (cliente y asunto) | Cuenta con permiso de crear (no solo lectura) |
| `/presupuestos/:id` | Editor si es borrador; ficha de solo lectura en el resto de estados | Toda sesión |
| `/presupuestos/:id/pdf` | Vista previa del PDF y compartir | Toda sesión |
| `/presupuestos/:id/versiones/:n` | Una versión concreta, en solo lectura | Toda sesión |
| `/catalogo` | Catálogo de conceptos | Toda sesión; enlace «Catálogo de conceptos» en la cabecera del listado (la cabecera de la app solo gana «Presupuestos» hasta el menú completo del Bloque 10, para no desbordar a 360 px) |

### 3.2 Estados y chips

Siempre icono más texto (nunca solo color). `BaseBadge` gana una prop `icon` opcional (apartado 13).

| Estado (RF-PR-04) | Chip | Tono | Icono | Aspecto de la tarjeta o ficha |
|---|---|---|---|---|
| Borrador | Borrador | `draft` | lápiz | Borde discontinuo, chip discontinuo |
| Enviado | Enviado | `neutral` | avión de papel | Borde continuo |
| Aceptado | Aceptado | `success` | marca de verificación | Borde continuo |
| Rechazado | Rechazado | `neutral` | aspa | Borde continuo |
| Caducado | Caducado | `warning` | reloj | Borde continuo |
| Facturado en parte | Facturado en parte | `neutral` | círculo medio lleno | Borde continuo (Bloque 8) |
| Facturado | Facturado | `success` | doble marca | Borde continuo (Bloque 8) |
| Versión anterior | Sustituida | `neutral` | capas | Borde continuo, texto atenuado |

Las dos últimas filas de estados los pone el Bloque 8; el chip y su texto se definen ya para que el listado no cambie después.

## 4. Listado de presupuestos (RF-PR-01)

```
+--------------------------------------+   360 px
| Presupuestos        [Catálogo]       |   h1 + enlace ghost 44 px
+--------------------------------------+
| [Buscar por cliente, número o asunto]|
| (Todos) Borradores Enviados Aceptados|   chips en fila, con salto de línea
| Rechazados Caducados Facturados      |
|                                      |
| 12 presupuestos                      |
| += = = = = = = = = = = = = = = = = =+|
| | P-2026-0015      (Borrador)      ||   borde discontinuo
| | Ana Gil                          ||
| | Reforma de cocina                ||
| | 10/12/2026 · 1 línea sin precio  ||
| |                      135,00 € sin IVA|
| +- - - - - - - - - - - - - - - - - -+|
| +----------------------------------+ |
| | P-2026-0014      (Enviado)       | |   borde continuo
| | Marta López García               | |
| | Cuarto de baño · versión 2       | |
| | Válido hasta 09/01/2027          | |
| |                        4.235,00 € | |
| +----------------------------------+ |
|              [Ver más]               |
+--------------------------------------+
|        [*Nuevo presupuesto*]         |   anclado abajo, 48 px
+--------------------------------------+
```

- **Tarjeta de documento** (componente de §Diseño). Toda la tarjeta es un enlace de 56 px mínimo a `/presupuestos/:id`. Contenido: número (Inter 600) y chip; cliente en negrita; asunto (parte en dos líneas, sin puntos suspensivos); fecha; importe a la derecha (`tabular-nums`). Si el importe no incluye IVA por faltar el destinatario: «135,00 € sin IVA». Si hay líneas sin precio: «1 línea sin precio» con icono de aviso (`warning`). Si hay una versión posterior en borrador: «Hay una versión nueva sin enviar».
- **Borrador sobre `surface`, no sobre `draft-bg`.** El enlace de `primary` sobre `draft-bg` da 4,45:1 en claro y no llega a 4,5. Por eso el fondo de la tarjeta de borrador es `surface` y solo el chip lleva `draft-bg` (apartado 11.3).
- **Filtros por estado.** Grupo de botones con `role="group"` y `aria-pressed`, como en el listado de Documentos: Todos, Borradores, Enviados, Aceptados, Rechazados, Caducados, Facturados (reúne «Facturado en parte» y «Facturado»). Cada botón con su recuento si el servidor lo da. Uno activo a la vez; el filtro se recuerda en la URL (`?estado=`).
- **Búsqueda.** Campo con etiqueta visible («Buscar»), `type="search"`, busca por cliente, número y asunto en el servidor. Se lanza al dejar de escribir 400 ms y con Intro; no mueve el foco. Un botón «Borrar» de 44 px aparece con texto. El resultado se anuncia en la región `status`: «{n} presupuestos», «1 presupuesto» o «Ningún presupuesto». La búsqueda se recuerda en la URL (`?q=`).
- **Orden y paginación.** Más recientes primero, sin selector. Paginación por cursor con botón «Ver más» (no scroll infinito: quien navega con teclado o lector no se quedaría sin llegar al pie). Al cargar más, el foco se queda en el botón si aún existe; si desaparece, pasa al primer elemento nuevo.
- **Portátil (≥ 1024 px).** Misma lista; cada tarjeta se reparte en columnas: número y chip, cliente y asunto, fecha, importe. Columna central máxima de 1120 px. «Nuevo presupuesto» sube a la cabecera a la derecha (primario) y deja de estar anclado.
- **Estados de la pantalla.**

| Estado | Qué se ve |
|---|---|
| Carga | Cinco tarjetas esqueleto (`aria-busy` en la lista) y, oculta, la frase «Cargando presupuestos…» en la región `status`. Los filtros y la búsqueda ya son usables |
| Vacío total (sin ningún presupuesto) | Título «Todavía no tienes presupuestos», una línea de ayuda, «Crear presupuesto» (primario) y «Pídeselo al asistente» (secundario, enlace a `/`). Sin ilustración que no aporte |
| Vacío por filtro | «No tienes presupuestos {estado}.» y «Ver todos» |
| Vacío por búsqueda | «No hay resultados para «{q}».» y «Borrar la búsqueda» |
| Error | `BaseAlert` `danger` con `role="alert"`: «No se han podido cargar los presupuestos» + «No se ha perdido nada. Inténtalo de nuevo.» y «Volver a intentarlo». Los filtros siguen activos |
| Sin conexión | `BaseAlert` `warning` con `role="status"`: «No hay conexión»; la lista ya cargada se conserva y se puede abrir lo que está en memoria |
| Solo lectura (RN-12) | Aviso `info` «Tu suscripción ha terminado. Puedes ver y descargar tus presupuestos, pero no crear ni modificar.» No hay «Nuevo presupuesto» |
| IA agotada | No afecta: el listado y los formularios no dependen del asistente (RNF-08). El enlace «Pídeselo al asistente» sigue ahí; el chat explica el límite |

## 5. Crear y editar (RF-PR-01, RF-PR-02, RN-06, RN-07)

### 5.1 Paso de alta

Pantalla corta, `/presupuestos/nuevo`:

1. **Cliente** (obligatorio): campo de búsqueda con lista de clientes (combobox accesible). Si no existe, «Crear cliente nuevo con este nombre» al final de la lista: pide solo el nombre (el resto se completa después en la ficha del cliente). Una vez creado el borrador, el cliente ya no se cambia.
2. **Asunto** (opcional): «Reforma de cocina».
3. Botón primario «Crear borrador» (48 px). Al pulsarlo se asigna el número y se abre el editor. Texto de ayuda bajo el botón: «Al crearlo se le asigna un número. Podrás cambiarlo todo mientras sea un borrador.»

### 5.2 Estructura del editor

```
+--------------------------------------+
| < Presupuestos                [Más]  |   Más: Duplicar (y Descartar versión nueva)
| P-2026-0015            (Borrador)    |   h1 = número; chip con lápiz
| Guardado                             |   estado de guardado, región status
+= = = = = = = = = = = = = = = = = = =+
| v Datos                              |   abierto si falta algo
|   Cliente      Ana Gil (no cambia)   |
|   Asunto       [Reforma de cocina ]  |
|   Para quién es la obra              |
|   (*) Particular (vive en la vivienda)|
|   ( ) Comunidad de propietarios      |
|   ( ) Empresa o profesional          |
|   La vivienda se terminó hace más    |
|   de 2 años:   (*) Sí  ( ) No        |
|   Válido durante [ 30 ] días         |
|   hasta el 09/01/2027                |
|   > Condiciones y notas              |
|                                      |
| Líneas                               |
| +----------------------------------+ |
| | Punto de luz                     | |
| | 3 ud  x  45,00 €       135,00 €  | |
| | (i) Mediana de 12 facturas,      | |
| |     rango 38-52 €, 1 excluida    | |
| | [Editar]                         | |
| +----------------------------------+ |
| | Enchufe en cocina                | |
| | 1 ud  x  sin precio          --- | |
| | (!) Sin precio: 2 muestras,      | |
| |     faltan para proponerlo       | |
| | [Poner precio]                   | |
| +----------------------------------+ |
| | [+ Añadir línea]                 | |
|                                      |
| Base                         135,00 €|
| IVA pendiente                        |
| (!) Falta indicar para quién es...   |
| Total sin IVA                135,00 €|
+--------------------------------------+
| Total sin IVA 135,00 €     [Guardar] |  barra anclada
|                       [*Vista previa*]|
+--------------------------------------+
```

- **Cabecera.** Enlace «‹ Presupuestos» (44 px), `h1` con el número en Inter (los números de documento nunca van en Poppins), chip de estado, y la línea de estado de guardado. «Más» (44 px) abre un menú con «Duplicar» y, solo si el borrador es una versión nueva de un presupuesto enviado, «Descartar la versión nueva» (pide hoja, apartado 5.9). Un borrador de primera versión no se puede eliminar: no hay esa acción en la v1.
- **Barra inferior anclada.** «Guardar» y el botón primario «Vista previa», la única acción primaria de la pantalla; en el móvil, también el total. Ocupa su sitio al final de la página, así que no tapa nada, y deja `scroll-padding-bottom` para que el foco no quede oculto bajo ella (WCAG 2.4.11). Desde el 30/12/2026 está también en portátil, para tener «Guardar» siempre a la vista; los totales siguen allí en la columna lateral fija.
- **Portátil (≥ 1024 px).** Dos columnas: a la izquierda datos y líneas, a la derecha los totales, y abajo la barra anclada. Las líneas son las mismas tarjetas que en el móvil, también en la lista «Líneas»; la tabla real es solo de la ficha (Borja, 15/12/2026).

### 5.3 Datos del presupuesto

| Campo | Tipo | Notas |
|---|---|---|
| Cliente | Solo lectura (nombre, con enlace a la ficha del cliente si existe) | El cliente se elige al crear y **no se cambia después, ni en borrador** (ADR-034). Para otro cliente, «Duplicar» (apartado 5.9). Es texto, no un campo: lleva la etiqueta «Cliente» y la ayuda «Para otro cliente, duplica el presupuesto.» |
| Asunto | Texto de una línea, hasta 200 caracteres | Opcional. Sale en la cabecera del PDF |
| Para quién es la obra (destinatario) | Tres opciones con texto de ayuda: «Particular» (persona física; la vivienda es suya o de su familia), «Comunidad de propietarios», «Empresa o profesional» | Decide el tipo de IVA (RN-F-13). Obligatorio para enviar. Opciones con `<fieldset>` y `<legend>`; cada una de 44 px |
| La vivienda se terminó hace más de 2 años | Sí / No | Solo se pregunta con «Particular» o «Comunidad». Obligatorio para enviar en esos casos. Con «Empresa» se oculta (no es dato que haga falta) |
| Válido durante | Número de días, de 1 a 365 (por defecto el de los ajustes, 30) | Debajo, la fecha resultante calculada por el servidor: «hasta el 09/01/2027». Si la fecha de envío cambia la fecha, se actualiza (D1) |
| Condiciones y notas | Texto largo, hasta 2000 caracteres, plegado | Parte de las condiciones de pago del profesional (RF-CF-01), editable por presupuesto. Sale tal cual en el PDF |

Cada ayuda va con `aria-describedby`. El campo «Para quién es la obra» lleva el enlace «¿Por qué lo pregunto?» que abre el texto: «Con esto se decide si la obra lleva IVA del 10 % o del 21 %. Si no lo sabes aún, puedes dejarlo y completarlo antes de enviar.»

### 5.4 Líneas (RF-PR-01)

Cada línea tiene: **concepto**, **cantidad**, **unidad**, **precio** (sin IVA), **descuento** (%), y dos casillas: **«Es material»** (cuenta para el 40 % de RN-F-13) y, bajo «Más opciones», **«No se instala (se vende suelto)»** (va al 21 %, `outside_works`).

- **Móvil.** Cada línea es una tarjeta apilada con los datos de la tabla de importes (concepto, cantidad × precio, importe) y su origen. «Editar» (44 px) despliega los campos dentro de la misma tarjeta; solo una línea abierta a la vez. «Añadir línea» abre una tarjeta nueva ya desplegada y con el foco en «Concepto». Las líneas nuevas van al final.
- **Concepto con sugerencias.** Combobox sobre el catálogo (WAI-ARIA 1.2: `role="combobox"`, `aria-expanded`, `aria-controls`, `aria-activedescendant`, `aria-autocomplete="list"`). Cada opción: «Punto de luz · 45,00 € / ud». Elegir una opción rellena unidad, precio y material, y pone el origen «Del catálogo». Se puede escribir un concepto libre. Se anuncia «{n} sugerencias» en la región `status`.
- **Cantidad.** `inputmode="decimal"`, acepta coma o punto, mayor que 0. **Unidad:** `<select>` nativo (en móvil abre su selector del sistema): ud, m, m², m³, kg, l, h, día, partida. **Precio:** `inputmode="decimal"`, sufijo «€», etiqueta «Precio sin IVA». **Descuento:** 0 a 100, sufijo «%». Todos con etiqueta visible siempre (nunca solo marcador).
- **Importe de la línea.** Solo lectura, del servidor, en `tabular-nums`, alineado a la derecha.
- **Quitar línea.** Botón «Quitar» dentro de «Editar»; sin hoja. Tras quitarla aparece una banda `info` (`role="status"`, sin robar el foco): «Línea «{concepto}» quitada» con «Deshacer», visible hasta la siguiente edición. La línea tarda 5 s en borrarse del servidor: si se deshace antes, vuelve con su origen del precio; después, entra como una línea nueva con los mismos datos. El foco pasa a la línea siguiente o a «Añadir línea».
- **Ordenar.** «Subir» y «Bajar» (44 px, dentro de «Editar»), sin arrastrar (WCAG 2.5.7). El orden de lectura y el del PDF son el de la lista.
- **Guardar en el catálogo (RF-CF-02).** Dentro de «Editar», si la línea tiene concepto, unidad y precio y no viene del catálogo: botón «Guardar en el catálogo». Abre una hoja con concepto, unidad, precio de referencia (rellenos con los de la línea) y «Es material»; botones «Volver» y «Guardar». Si ya hay un concepto igual en el catálogo, la hoja dice: «Ya tienes «{concepto}» en el catálogo a {precio}. ¿Quieres actualizar su precio a {nuevo}?» con «Actualizar el precio», «Guardar como concepto aparte» y «Volver». Tras guardar, la línea pasa a «Del catálogo» y se anuncia «Guardado en el catálogo».
- **Validación.** Mensajes bajo el campo, con icono y `aria-describedby`, y `aria-invalid` en el primer campo erróneo al fallar un guardado. Mensajes en 12.3.

### 5.5 Origen del precio (RN-06, RN-07)

Una fila bajo cada línea, con icono `(i)` o `(!)` (`aria-hidden`) y el texto siempre visible. El texto es parte del nombre accesible de la línea.

| `kind` | Icono | Texto |
|---|---|---|
| `similar_quote` | `(i)` | «Del presupuesto P-2025-0031» (enlace si hay vista: presupuesto de la app o documento del histórico; si no, texto) |
| `catalog` | `(i)` | «Del catálogo» |
| `history_median` | `(i)` | «Mediana de {n} facturas, rango {min}–{max} €» y, si hay descartadas, «{k} excluidas por salirse de lo normal» en la misma fila |
| `manual` | — | «Precio puesto por ti» |
| manual tras propuesta | `(i)` | «Cambiado por ti. Antes: {origen anterior}, {precio anterior}» |
| `none` con 0 muestras | `(!)` | «Sin precio: no hay datos de este trabajo» |
| `none` con 1 o 2 muestras (RN-07) | `(!)` | «Sin precio: {n} muestras, faltan para proponerlo» |
| `none` sin saber las muestras, o con 3 o más (el usuario borró el precio) | `(!)` | «Sin precio» |

- «Mediana de {n} facturas» se pluraliza (`1 factura`). «excluidas» también (`1 excluida`).
- El precio propuesto se pide al salir de «Concepto» o al cambiar la unidad de una línea sin precio; nunca mientras se escribe. Un precio escrito no se sustituye, y uno borrado no vuelve solo con el mismo concepto y unidad.
- La línea no guarda cuántas muestras hay si no tiene precio: la pantalla lo pregunta (`GET /api/prices/proposal`).
- Una línea sin precio tiene `warning`, el importe como «—» y el botón «Poner precio», que lleva el foco al campo Precio de esa línea. Mientras esté sin precio no se puede enviar (apartado 6.3), y el listado lo cuenta.
- Las facturas emitidas con Kapataz que sirven de origen se citan sin enlace hasta que tengan vista (Bloque 8); no parecen enlaces (mismo criterio que 06, decisión 4).

### 5.6 Totales (RN-02, RN-03, RN-F-13)

- Filas: **Base**, **IVA {tipo} %** por cada tipo, **Total**. El total en `text-2xl`. Cifras del servidor. Con descuentos, la base ya los incluye y cada línea muestra el suyo; no hay descuento global.
- **Dos tipos de IVA.** Una fila por tipo, con su base: «IVA 10 % sobre 8.000,00 €» · 800,00 € y «IVA 21 % sobre 1.200,00 €» · 252,00 €. Debajo, aviso `info`: «Este presupuesto tiene líneas a dos tipos de IVA. Al facturarlo se generarán 2 facturas: una con la obra al 10 % y otra con lo que va al 21 %.»
- **IVA pendiente.** Si falta el destinatario (o la antigüedad de la vivienda): en lugar de las filas de IVA, «IVA pendiente» con aviso `warning` («Falta indicar para quién es la obra. Con eso se decide si va al 10 % o al 21 %.» y un enlace «Completar» al campo), y la última fila pasa a «Total sin IVA». Nunca se pinta como «Total» una cifra sin IVA.
- **Tipo de IVA resuelto.** Línea «IVA de la obra: 10 %» con el desplegable «¿Por qué?», que muestra la razón en llano (textos de 02, «Aviso de IVA 10 % / 21 %»).
- **Aviso del material.** Con material entre el 35 % y el 40 %: «El material es el {n} % de la base. Si pasa del 40 %, toda la obra irá al 21 %.» Por encima: «El material es el {n} % de la base: toda la obra va al 21 %.» (`warning`, con el porcentaje del servidor).
- **Anuncio.** Al terminar un guardado, la región `status` dice una vez «Total {importe}» (sin repetir en cada pulsación). Las filas de totales no son región viva.

### 5.7 Guardado y estados del editor

| Estado | Línea de estado | Anuncio | Qué más |
|---|---|---|---|
| Guardado | «Guardado» (con la hora si pasa de un minuto: «Guardado a las 18:42») | Nada | — |
| Guardando | «Guardando…» | Nada (para no interrumpir) | Importes atenuados, campos activos |
| Sin conexión | «Sin guardar: no hay conexión. Se guardará al volver.» (`warning`) | `status`, una vez | Lo escrito se conserva en pantalla; al volver la red se reintenta solo. Si el navegador cree tener red y lo que falla es la petición, «Guardar» lo reintenta al momento |
| Error | «No se ha podido guardar.» + «Volver a intentarlo» (`danger`) | `alert` | Lo escrito se conserva (3.3.7) |
| Cargando | Esqueleto de la cabecera y tres líneas; `aria-busy` | «Cargando el presupuesto» | — |
| No encontrado (404) | `BaseAlert` «Este presupuesto no existe o ya no está disponible.» y «Ir a Presupuestos» | `alert` | — |

**«Guardar»** (barra de abajo) está siempre, haya o no cambios. Guarda todo lo pendiente sin esperar y el propio botón dice «Guardado» durante 3 segundos o hasta que se escriba otra cosa; un lector de pantalla lo oye en una región `status`. Con datos erróneos, los enseña y lleva el foco al primero. Si no puede guardar, el motivo sale encima del botón, porque la línea de estado de la cabecera no se ve desde abajo. Con el navegador sin red se queda, apagado, y lo explica el aviso fijo de arriba; con un conflicto (5.8), también.

Al salir de la pantalla con algo sin guardar (sin conexión o error), se avisa con una hoja de salida: «Hay cambios sin guardar.» con «Seguir aquí», «Salir sin guardar». Con todo guardado, se sale sin hoja.

### 5.8 Conflicto de edición (409)

Pasa si el presupuesto se ha cambiado en otra pestaña o dispositivo desde que se abrió (`revision` distinto), o si ya se ha enviado en otro sitio.

- Banda `danger` con `role="alert"` fija sobre las líneas (no un diálogo): título «Este presupuesto ha cambiado en otro sitio», cuerpo «Lo tienes abierto en otra pestaña o dispositivo y allí se ha modificado. Tus últimos cambios no se han guardado.», y botón primario «Cargar lo último».
- Mientras no se resuelve, el editor pasa a solo lectura (campos `readonly`, no `disabled`, para que se puedan leer y copiar) y los guardados pendientes se detienen: así no se entra en un bucle de 409.
- Antes de recargar, la SPA conserva lo que el usuario había escrito y no se guardó, y lo muestra tras cargar en un desplegable «Lo que habías escrito» con una lista «Cantidad de «Punto de luz»: 4» (campo y valor). El usuario lo vuelve a aplicar a mano; no se mezcla solo. Se descarta al cerrar el desplegable con «Ya lo he revisado» (3.3.7: no se pierde lo escrito).
- Si el motivo es que ya está enviado (`presupuesto-no-editable`): «Este presupuesto ya está enviado, así que no se puede editar. Puedes crear una versión nueva.» con «Crear versión nueva» y «Ver el presupuesto».
- El foco no salta a la banda; la banda es `role="alert"` y se anuncia sola. «Cargar lo último» devuelve el foco al título del presupuesto.

### 5.9 Descartar la versión nueva y duplicar

- **No se eliminan presupuestos en la v1** (Borja, fase 1, P3): un borrador de primera versión se queda en el listado hasta que se envía; no hay «Eliminar». Si sobra, se deja ahí: no estorba, y «Duplicar» permite reutilizar su contenido.
- **Descartar la versión nueva**, desde «Más», solo en un borrador que es la versión {n+1} de un presupuesto enviado (hace falta para D4: sin esto no se podría volver a aceptar o rechazar la versión enviada). Hoja con botón `danger`: título «¿Descartar la versión nueva?», «Se descarta la versión {n} y lo que has escrito en ella. Se vuelve a la versión {prev}, que sigue enviada. No se puede deshacer.» «Volver» (foco inicial) y «Descartar la versión nueva». Tras descartar, se abre la ficha de la versión enviada y se anuncia «Versión nueva descartada». El número del presupuesto no cambia.
- **Duplicar** (solo desde el formulario; el agente no duplica). Desde «Más» en el editor y desde la ficha de cualquier estado. Abre una hoja pequeña «Duplicar presupuesto» con el **cliente** (el mismo, preseleccionado, y se puede elegir otro: es el único camino para cambiar de cliente) y los botones «Volver» y «Crear copia». Crea un borrador nuevo con otro número. Copia asunto, condiciones, líneas (concepto, cantidad, unidad, precio, descuento, material) y días de validez. **El destinatario y la vivienda solo se copian si el cliente es el mismo**; con otro cliente quedan sin indicar y el IVA queda pendiente hasta completarlos. **No se copia el origen de cada precio:** cada línea con precio pasa a citar el presupuesto de origen («Del presupuesto {número}», como presupuesto parecido, RN-06); las líneas sin precio siguen sin él. Abre el editor con una banda `info`: «Copia del presupuesto {número}. Los precios salen de ese presupuesto: revísalos, y la validez, antes de enviarlo."

## 6. Vista previa del PDF y compartir (RF-PR-06, RF-PR-08)

### 6.1 Pantalla

`/presupuestos/:id/pdf`. Reutiliza `PdfViewer` (una página a la vez en canvas, sin capa de texto ni enlaces, ajustado al ancho, con zoom y página anterior y siguiente). El PDF se descarga con la sesión (sin URL pública) y se pasa como `Blob`.

```
+--------------------------------------+
| < Volver al presupuesto  P-2026-0015 |
| (Borrador) Así se verá el PDF.       |
+--------------------------------------+
|   +------------------------------+   |
|   |  (página A4 con la marca     |   |
|   |   BORRADOR en diagonal)      |   |
|   +------------------------------+   |
|   [‹]  Página 1 de 2  [›]   [+][-]   |
+--------------------------------------+
|   [*Compartir PDF*]   [Descargar]    |   anclados abajo
+--------------------------------------+
```

- **Botones.** «Descargar PDF» siempre. «Compartir PDF» solo si el navegador lo admite (`navigator.canShare({ files: [pdf] })`). Si se puede compartir, «Compartir» es el primario y «Descargar» el secundario; si no, «Descargar» es el primario. Siempre uno solo primario. En portátil, a la derecha del visor.
- **Borrador.** Banda superior: «Así se verá el PDF. La marca «Borrador» desaparece cuando lo envías.» La vista previa lleva la marca. Compartir y descargar siguen el flujo de 6.2.
- **Enviado o posterior.** Sin banda ni marca. Compartir y descargar no piden hoja ni cambian nada.
- **Demostración.** La página lleva siempre la marca «Documento de demostración» (también en los enviados), y la hoja del apartado 6.2 lo dice.
- **Contenido equivalente.** El visor es una imagen: no hay texto que un lector de pantalla recorra. La pantalla lo declara («Esta vista previa es una imagen del PDF. Lo mismo que ves aquí está escrito en el presupuesto.») y ofrece «Volver al presupuesto», donde todo es texto real. El PDF descargado sí lleva texto real (apartado 10.8).
- **Carga y error.** Esqueleto del tamaño de una página; si falla: `BaseAlert` `danger`, «No se ha podido preparar el PDF» + «Tus datos están a salvo. Inténtalo de nuevo.» y «Volver a intentarlo».

### 6.2 Hoja de confirmación (solo en borrador)

Se abre al pulsar «Compartir PDF» o «Descargar PDF» en un borrador **completo** (si falta algo, 6.3). Es `ConfirmSheet`: hoja inferior en móvil, diálogo en portátil, foco inicial en «Volver», Escape cancela, el foco se atrapa y vuelve al botón que la abrió.

```
+--------------------------------------+
| (pantalla atenuada)                  |
+======================================+
|  [avión] Pasar a «Enviado»           |
|                                      |
|  Al compartir este PDF, el           |
|  presupuesto P-2026-0015 pasa a      |
|  «Enviado».                          |
|   - Ya no se podrá editar. Si luego  |
|     quieres cambiar algo, se crea    |
|     una versión nueva.               |
|   - El PDF sale sin la marca         |
|     «Borrador».                      |
|   - Kapataz no se lo manda al        |
|     cliente: lo compartes tú.        |
|                                      |
|  Cliente             Ana Gil         |
|  Total               163,35 €        |
|  Válido hasta        09/01/2027      |
|                                      |
|  [Volver]                            |
|  [*Compartir PDF*]                   |
+--------------------------------------+
```

- No usa el estilo fiscal (decisión 1). El botón de confirmar repite la acción («Compartir PDF» o «Descargar PDF») para que no se pulse por inercia. No se confirma con Intro desde ningún campo.
- Resumen del servidor (cliente, total o «Total sin IVA» si el IVA no se pudo resolver, validez). En la demo, una cuarta línea: «El PDF llevará la marca «Documento de demostración».»
- `ConfirmSheet` hoy admite `title`, `body`, etiquetas y `danger`, pero no contenido propio ni atrapa el foco; se amplía (apartado 13).

### 6.3 Faltan datos para enviar (422 `faltan-datos-para-enviar`)

Si el presupuesto está incompleto, **no se abre la hoja**. La SPA comprueba lo que ya sabe y, si el servidor responde 422 con la lista, usa la de este. En la vista previa y en el editor se muestra un panel `warning` (`role="alert"` la primera vez) sobre los botones:

```
+--------------------------------------+
| (!) Falta esto para poder enviarlo   |
|  - Para quién es la obra  [Completar]|
|  - El precio de «Enchufe en cocina»  |
|                           [Completar]|
| No se ha enviado nada.               |
+--------------------------------------+
```

- Lista `<ul>`; cada punto, un botón o enlace «Completar» de 44 px que lleva al editor (si se está en la vista previa) y pone el foco en ese campo (`?campo=recipient_type` o `?linea={id}`), con el mensaje de error del campo.
- `issuer` («Tus datos, en «Mis datos»: sin ellos, el PDF no dice de quién es») no es del presupuesto: solo sale en la vista previa, y «Completar» lleva a «Mis datos» con el foco en el nombre (`?campo=name&volver=…`); al guardarlos se vuelve a la vista previa. Basta el nombre: el NIF y el domicilio se exigen al emitir la factura (RN-F-06).
- En el editor, además, los campos afectados quedan en error (`aria-invalid`, icono y texto), y el foco va al primero al pulsar compartir o descargar.
- Los textos de cada punto salen del código del campo (12.4); nunca del servidor. Si llega un código desconocido: «Falta un dato: revisa el presupuesto.»
- El panel se retira solo cuando se completan todos los datos (se vuelve a comprobar al guardar). No desaparece por tiempo.

### 6.4 Después de confirmar

1. La SPA pide el envío (pasa a «Enviado») y, después, el PDF final, ya sin la marca. Si lo enviado no es lo que se estaba viendo (otro `lock_version`), no se abre la hoja: sale el aviso del apartado 5.8.
2. Si es **compartir**: abre de inmediato el menú de compartir del sistema con el archivo `P-2026-0015.pdf` (nombre del archivo: número del presupuesto; sin datos del cliente). Si es **descargar**: inicia la descarga.
3. El chip pasa a «Enviado» y la marca de la vista previa desaparece. La región `status` anuncia «Presupuesto marcado como enviado.»
4. **Si el usuario cierra el menú de compartir sin elegir nada** (`AbortError`): aparece una banda `info` («El presupuesto ya está en «Enviado», pero no has compartido el PDF. Puedes hacerlo cuando quieras.») con el botón «Compartir PDF». No es un error.
5. **Si el navegador no deja abrir el menú** (`NotAllowedError`, el gesto del usuario caducó mientras se preparaba el archivo; pasa sobre todo en iOS): no se muestra error. Aparece la banda `success` «Listo: el presupuesto está en «Enviado». Toca para compartir el PDF.» con el botón «Compartir PDF» (un toque nuevo, que sí vale).
6. **Si falla el envío** (5xx, sin conexión): «No se ha podido marcar como enviado. No se ha cambiado nada. Inténtalo de nuevo.» El presupuesto sigue en borrador y la hoja se cierra con el foco en el botón que la abrió.
7. **Si otro dispositivo ya lo cambió** (409): el mismo aviso del apartado 5.8.

## 7. Estados, versiones, aceptar, rechazar y duplicar (RF-PR-04)

### 7.1 Ficha de un presupuesto no borrador

`/presupuestos/:id` para Enviado, Aceptado, Rechazado, Caducado (y los de factura del Bloque 8). Mismo orden que el editor, en solo lectura: cabecera (número, versión, chip, fecha de envío y validez), cliente y destinatario, líneas (cada una con su origen), totales, condiciones. Sin campos editables; el texto se puede seleccionar.

```
+--------------------------------------+
| < Presupuestos                [Más]  |   Más: Duplicar
| P-2026-0014 · versión 1  (Enviado)   |
| Enviado el 02/12/2026 · Válido hasta |
| 01/01/2027                           |
+--------------------------------------+
| Marta López García                   |
| Cuarto de baño                       |
| Particular · vivienda de más de 2 años|
| ...líneas...                         |
| Base · IVA 10 % · Total              |
|                                      |
| > Versiones (1)                      |
+--------------------------------------+
| [*Marcar aceptado*] [Marcar rechazado]|
| [Ver PDF] [Descargar] [Compartir]    |
| [Modificar]                          |
+--------------------------------------+
```

Acciones por estado (un solo primario):

| Estado | Primario | Secundarios | No hay |
|---|---|---|---|
| Borrador | «Vista previa» (en el editor) | Duplicar (en «Más»); en una versión nueva, también «Descartar la versión nueva» | Eliminar |
| Enviado | «Marcar aceptado» | «Marcar rechazado», «Modificar», «Ver PDF», «Descargar PDF», «Compartir PDF», «Duplicar» | Editar campos |
| Aceptado | «Ver PDF» | «Descargar PDF», «Compartir PDF», «Duplicar» | «Convertir en factura» se añade en el Bloque 8; hasta entonces no se muestra ningún botón que no lleve a ningún sitio |
| Rechazado | «Duplicar» | «Ver PDF», «Descargar PDF» | Modificar |
| Caducado | «Duplicar» | «Ver PDF», «Descargar PDF» | Aceptar, modificar |

- «Ver PDF» abre la vista previa del apartado 6. Descargar y compartir de un enviado o posterior no piden confirmación ni cambian el estado.
- En solo lectura (RN-12) no hay «Marcar aceptado», «Marcar rechazado», «Modificar» ni «Duplicar»; sí «Ver PDF» y «Descargar PDF» (derecho a exportar).

### 7.2 Aceptar y rechazar

Cada uno abre `ConfirmSheet` sencilla (sin estilo fiscal). No tienen vuelta atrás: de «Aceptado» o «Rechazado» no se regresa (si el cliente cambia de idea, se duplica o se modifica según el caso).

- **Marcar aceptado.** Título «Marcar como aceptado». Cuerpo: «Anota que {cliente} ha aceptado el presupuesto {número}. Después podrás facturarlo.» Botones «Volver» (foco inicial) y «Marcar aceptado».
- **Marcar rechazado.** Título «Marcar como rechazado». Cuerpo: «El presupuesto {número} queda cerrado y ya no se puede aceptar. Si el cliente cambia de idea, puedes duplicarlo.» Botones «Volver» y «Marcar rechazado».
- Tras confirmar, la ficha cambia de chip, la región `status` anuncia «Presupuesto {número} marcado como aceptado» (o «rechazado») y el foco va al título.
- Si hay una versión nueva en borrador (D4), «Marcar aceptado» y «Marcar rechazado» están `aria-disabled` con el motivo asociado: «Tienes una versión nueva sin enviar. Envíala o descártala primero.» con un enlace «Ir a la versión nueva».

### 7.3 Versiones (RF-PR-04)

- **Modificar** (solo en «Enviado»). Botón secundario con ayuda debajo: «Crea una versión nueva en borrador. La que ya enviaste no cambia.» Al pulsarlo se crea la versión {n+1} en borrador con las mismas líneas, y se abre el editor con la banda `info`: «Versión {n+1}, en borrador. La versión {n} sigue enviada y no cambia hasta que envíes esta.» Si ya existe esa versión nueva, el botón cambia a «Seguir con la versión {n+1}». No hay hoja (crea un borrador, no pierde nada).
- **Mismo número, versión distinta.** `P-2026-0014` no cambia. En el listado y la cabecera: «versión 2». En el PDF, a partir de la 2: «Versión 2» junto al número (apartado 10.4).
- **Al enviar la versión 2**, la 1 pasa a «Sustituida» (chip neutral con capas) y la 2 es la vigente (el chip de la ficha es el de la vigente).
- **Historial.** Sección «Versiones» (`BaseDisclosure`, plegada si solo hay una; si hay más de una, abierta). Lista `<ol>`, la más nueva primero. Cada fila (toda ella enlace de 56 px a `/presupuestos/:id/versiones/:n`): «Versión 2», chip, fecha (de creación en borrador, de envío en enviadas), total y la marca «Vigente» en la actual. Una línea de texto por fila, sin comparación de cambios en este bloque.
- **Ver una versión anterior.** Misma ficha en solo lectura con banda `info`: «Estás viendo la versión {n}, que ha sido sustituida por la versión {m}.» y enlace «Ir a la versión vigente». «Ver PDF» y «Descargar PDF» de esa versión funcionan igual, sin marca de borrador.

## 8. Tarjeta de propuesta del agente (RF-PR-03, RN-04, RN-06)

Aparece en el chat tras la respuesta del asistente cuando este ha llamado a `proponer_presupuesto`. Ancho de la columna del chat (no el 85 % de la burbuja), fuera de la burbuja y a continuación del mensaje.

```
+- - - - - - - - - - - - - - - - - - - +   borde discontinuo (aún no existe)
| Propuesta                            |
| Crear presupuesto para Ana Gil       |   h3, servidor
| Se guarda como borrador: no se envía |
| ni se emite nada.                    |
|                                      |
| (i) Cliente nuevo: «Ana Gil» no está |
|     en tus clientes. Se creará al    |
|     confirmar, solo con el nombre.   |
|                                      |
| 3 ud  Punto de luz   45,00 € 135,00 €|
|   (i) Mediana de 12 facturas, rango  |
|       38-52 €                       |
| 1 ud  Enchufe en cocina       ---    |
|   (!) Sin precio: 2 muestras, faltan |
|       para proponerlo                |
|                                      |
| Base                         135,00 €|
| IVA pendiente                        |
| Total sin IVA                135,00 €|
| (!) 1 línea sin precio: la rellenarás|
|     al abrir el presupuesto.         |
|                                      |
| Puedes confirmarla hasta las 18:42.  |
| [*Confirmar*]          [Descartar]   |
+- - - - - - - - - - - - - - - - - - - +
```

### 8.1 Contenido

- **Título y resumen** (`title`, `summary`): los genera el servidor en llano y vienen en la carga firmada. La SPA no compone frases con lo que escribió el modelo. Si faltan, la tarjeta no se pinta como confirmable.
- **Cliente.** Nombre ya restituido por el servidor. **Cliente nuevo:** aviso `info` con icono: «Cliente nuevo: «{nombre}» no está en tus clientes. Se creará al confirmar, solo con el nombre.» Es un aviso de la propia tarjeta, no del chat.
- **Asunto,** si lo hay: «Asunto: {asunto}». Lo escribe el modelo, se guarda en el borrador y sale en el PDF, así que se ve antes de confirmar (S7-02, 15/12/2026). Todo campo de la carga firmada que acabe en el borrador se enseña en la tarjeta.
- **Líneas** con concepto, cantidad y unidad, precio, importe de línea y su origen (mismos textos del apartado 5.5), y «Es material» en las que cuentan como material para el IVA. Hasta 5 líneas visibles; con más, «Ver las {n} líneas» (`BaseDisclosure`) que muestra el resto sin mover el foco.
- **Líneas sin precio (RN-06).** Fila con importe «—», origen `(!)` y, en el pie, «{n} línea sin precio: la rellenarás al abrir el presupuesto.» Se puede confirmar igualmente; el borrador queda con esas líneas marcadas.
- **Totales** del dominio: base y, mientras no hay destinatario (siempre en una propuesta), «IVA pendiente» y «Total sin IVA». Sin explicar la regla en la tarjeta.
- **Caducidad (30 min).** Texto estático «Puedes confirmarla hasta las {hora}.» No hay cuenta atrás viva (no parpadea ni se anuncia). Cuando llega la hora, la tarjeta pasa sola a «caducada».
- **Qué no tiene.** Ni botón para editar la propuesta (se edita al abrir el presupuesto), ni «Cómo lo he calculado» (06, apartado 4: sin panel en este bloque), ni citas numeradas.

### 8.2 Estados

| Estado | Qué se ve | Anuncio (región `status` del chat) | Controles |
|---|---|---|---|
| **Pendiente** | La tarjeta completa, borde discontinuo | «Hay una propuesta pendiente de confirmar.» Una vez, sin mover el foco | «Confirmar» (primario, 48 px) y «Descartar» (secundario, 44 px) |
| **Comprobando** (tras recargar) | Esqueleto del tamaño de la tarjeta y «Comprobando la propuesta…» | Nada | Sin botones |
| **Confirmando** | La tarjeta igual; «Confirmar» en `loading` («Creando…»), «Descartar» deshabilitado con motivo | «Creando el presupuesto» | Bloqueados (no se envía dos veces) |
| **Creado** | Borde continuo, icono de verificación, «Presupuesto {P-2026-0015} creado como borrador» y el botón «Abrir el presupuesto» (enlace al editor). Resumen de lo creado en una línea (cliente y total). Sin «Confirmar» | «Presupuesto {número} creado como borrador.» | El foco va a «Abrir el presupuesto» |
| **Descartado** | Texto atenuado: «Propuesta descartada. No se ha guardado nada.» Líneas plegadas | «Propuesta descartada.» | Ninguno. El foco va al título de la tarjeta (`tabindex="-1"`) |
| **Caducada** | `warning`: «Esta propuesta ha caducado. No se ha guardado nada. Pídeselo de nuevo al asistente.» | `status` una vez | Ninguno |
| **Desactualizada** (409) | `warning`: «Esta propuesta ya no está al día: algo ha cambiado desde que la preparé. No se ha guardado nada. Pídeselo de nuevo al asistente.» (el motivo concreto no se enseña) | `status` | Ninguno |
| **Demasiado seguido** (429) | La tarjeta sigue pendiente con una banda `warning`: «Has confirmado muchas propuestas seguidas. Espera {n} segundos y vuelve a intentarlo.» | `status` | «Confirmar» deshabilitado con motivo hasta que pasa `Retry-After`; después, activo |
| **Error al confirmar** (5xx, sin red) | La tarjeta sigue pendiente con banda: «No se ha podido crear el presupuesto. No se ha guardado nada. Inténtalo de nuevo.» (sin red: «No hay conexión. No se ha guardado nada.») | `alert` | «Volver a intentarlo» en lugar de «Confirmar» |
| **No se puede comprobar** (recarga sin red) | «No se puede comprobar esta propuesta ahora.» | `status` | «Volver a intentarlo» |

Reglas:

- **Una confirmación, un presupuesto.** Si el servidor ya creó el presupuesto y la respuesta se perdió, «Volver a intentarlo» devuelve el mismo resultado (confirmación idempotente) y la tarjeta pasa a «Creado» sin duplicar.
- **Se pinta del servidor.** Todo texto de la tarjeta sale de la carga firmada o de los textos de este documento por código de estado; el `summary` y los nombres se pintan como texto (nunca HTML). Si el texto del modelo y la carga firmada discrepan, vale la carga.
- **No hay hoja de confirmación** (decisión 12). «Confirmar» crea el borrador y nada más.
- **Descartar** no necesita «Deshacer»: el asistente puede volver a prepararla.
- Una propuesta sospechosa que el servidor rechazó (`WRITE_AFTER_SUSPICIOUS`) no genera tarjeta: el chat lo explica en su respuesta.
- Con la IA agotada, las tarjetas ya creadas se pueden confirmar o descartar (no dependen del modelo).

Precisiones de la fase 2.5 (15/12/2026):

- Con un 429 se deshabilitan los dos botones, porque confirmar y descartar comparten el límite.
- Con un 409 que no sea de caducidad ni de propuesta desactualizada se vuelve a leer el estado; si sigue pendiente, se muestra como desactualizada. Un 403 por la suscripción enseña su propio mensaje.
- Si la carga no trae un presupuesto que se pueda leer, la tarjeta dice «Esta propuesta ya no está disponible.» y no tiene botones.
- Si la respuesta del asistente se corta cuando ya había propuesta, la tarjeta se conserva, también al reintentar.
- Descartada, caducada y desactualizada llevan las líneas plegadas.
- La tarjeta va con `aria-live="off"` dentro del registro del chat: los anuncios salen solo por la región `status`, una vez.

### 8.3 Recargar la página

- El mensaje guarda en `sessionStorage` (06, apartado 10) solo el **identificador** de la propuesta, no su contenido ni su estado.
- Al restaurar, cada tarjeta pasa a «Comprobando» y se pide su estado y su carga al servidor. Pendiente: vuelve a mostrarse completa con la caducidad real. Creada: «Creado» con enlace. Descartada o caducada: su estado. No existe: «Esta propuesta ya no está disponible.» sin botones.
- El estado «Confirmando» no sobrevive a la recarga; si se confirmó justo antes, el servidor ya dirá «Creado».
- Fuera de la conversación guardada (nueva conversación, 401) no se conserva nada.

### 8.4 Foco, teclado y lector de pantalla

- La tarjeta es un `<section role="group">` con nombre «Propuesta: {título}». Al aparecer no roba el foco; «Confirmar» es alcanzable con Tab y el aviso dice «Hay una propuesta pendiente de confirmar.» (02, Accesibilidad).
- Orden de Tab: líneas (si hay «Ver las n líneas»), «Confirmar», «Descartar».
- Tras «Confirmar» el foco no se pierde: va a «Abrir el presupuesto» (creado), o se queda en el botón con el aviso (error). Tras «Descartar», al título.
- Objetivos de 44 px; 8 px de separación; en móvil los dos botones apilados a ancho completo, «Confirmar» arriba.

## 9. Catálogo de conceptos (RF-CF-02)

### 9.1 Listado

`/catalogo`. Cabecera «Catálogo de conceptos» con «Añadir concepto» (primario). Dos grupos con `aria-pressed`: «Activos» (por defecto) y «Archivados». Búsqueda por concepto.

```
+--------------------------------------+
| < Presupuestos   Catálogo [*Añadir*] |
| [Buscar un concepto]                 |
| (Activos)  Archivados                |
|                                      |
| > Sugerencias de tu histórico (4)    |   plegado; abierto si no hay catálogo
|                                      |
| +----------------------------------+ |
| | Punto de luz                     | |
| | 45,00 € por ud · Material        | |
| |                [Editar] [Archivar]| |
| +----------------------------------+ |
+--------------------------------------+
```

- Fila: concepto, «{precio} por {unidad}», etiqueta «Material» (con texto e icono) si procede. Acciones «Editar» y «Archivar» (44 px), siempre visibles, sin menú oculto.
- **Estados.** Carga (esqueleto); vacío «Tu catálogo está vacío» con explicación («Guarda aquí lo que cobras por cada trabajo y se rellenará solo al hacer un presupuesto.»), «Añadir concepto» y, si hay sugerencias, «Ver sugerencias»; sin resultados de búsqueda; error con «Volver a intentarlo»; sin conexión; solo lectura sin «Añadir», «Editar» ni «Archivar».
- Orden alfabético por concepto.

### 9.2 Alta y edición

Hoja en móvil (pantalla completa) y diálogo en portátil: **Concepto** (obligatorio, hasta 200 caracteres), **Unidad** (selector, misma lista que las líneas), **Precio de referencia sin IVA** (obligatorio, `inputmode="decimal"`, sufijo «€»), **Es material** (casilla con ayuda: «Cuenta para el límite del 40 % del IVA reducido.»). Botones «Cancelar» y «Guardar». Un concepto con el mismo nombre que otro activo avisa: «Ya tienes un concepto con este nombre. Elige otro o edita el que hay.» No se bloquea el cierre de la hoja con datos escritos sin avisar: «Hay cambios sin guardar.» con «Seguir aquí» y «Descartar cambios».

### 9.3 Archivar

«Archivar» no borra: el concepto deja de salir en sugerencias del editor y en las propuestas del agente, y sigue en los presupuestos que ya lo usan. Sin hoja; aparece la banda `info` «Concepto «{nombre}» archivado.» con «Deshacer» (hasta la siguiente acción). En «Archivados», «Restaurar» lo devuelve. No hay «Eliminar» en este bloque.

### 9.4 Sugerencias desde el histórico

- Desplegable «Sugerencias de tu histórico» con el recuento. Cada sugerencia: concepto, «{precio} por {unidad}», y el respaldo: «Mediana de {n} facturas, rango {min}–{max} €» y, si hay descartadas, «{k} excluidas por salirse de lo normal». Solo aparecen conceptos con 3 o más muestras (RN-07) y que no estén ya en el catálogo.
- Dos botones por sugerencia: «Añadir» (la añade con esos valores y anuncia ««{concepto}» añadido al catálogo») y «Descartar» (la oculta; se recuerda en la cuenta y no vuelve a salir; sin hoja). No hay «Añadir todas»: nada entra sin que el usuario lo vea.
- Tras «Añadir», la sugerencia pasa a la lista del catálogo; el foco va a «Editar» de ese concepto. Si era la última, el desplegable desaparece y el foco va al título del catálogo.
- Cargando: «Buscando conceptos en tu histórico…» (`status`); error: «No se han podido preparar las sugerencias.» con «Volver a intentarlo»; sin sugerencias: la sección no existe (no hay mensaje de «nada»).
- Las sugerencias usan solo documentos revisados y aprobados (RN-08); si el usuario excluye uno, la sugerencia se recalcula.

## 10. Especificación visual del PDF del presupuesto (RF-PR-06)

### 10.1 Principios

Papel A4 vertical (210 × 297 mm), siempre blanco aunque la app esté en oscuro. Mismo sistema que la app: tinta marrón `#3A2E28`, terracota `#B04E24` solo como filete y rótulo, crema `#FBEEE0` en cabeceras de tabla. Nada depende del color: impreso en blanco y negro se lee igual. ReportLab incrusta **Poppins 600/700** (rótulos) e **Inter** (400, 500, 600, 700; texto y todas las cifras, también dentro de títulos). Subconjunto latino con acentos y `€`. Sin imágenes salvo el logotipo.

### 10.2 Maquetación

Márgenes: 20 mm laterales, 18 mm superior, 20 mm inferior. Anchura útil 170 mm.

```
+--------------------------------------------------+  210 mm
|  [ logotipo máx 45x18 mm ]        PRESUPUESTO    |  Poppins 700 20 pt
|  (o nombre en Poppins 700 16 pt)  P-2026-0014    |  Inter 600 12 pt
|                                   Versión 2      |  solo desde la 2
|                                   Fecha: 02/12/2026
|                                   Válido hasta: 01/01/2027
|  ------------------------------------ filete terracota 1,5 pt
|  DE                               PARA           |  Inter 600 8 pt, mayúsculas
|  Reformas Peón S.L.               Marta López García
|  NIF B12345678                    NIF 12345678Z (si lo hay)
|  Calle Mayor 4, 28001 Madrid      Calle Sol 2, 28002 Madrid
|  600 000 000 · correo@...                        |
|                                                  |
|  Asunto                                          |  Inter 600 8 pt
|  Reforma de cuarto de baño                       |  Poppins 600 12 pt
|                                                  |
|  Concepto            Cant. Ud.   Precio  Dto.  Importe
|  ------------------------------------------------|  cabecera #FBEEE0
|  Alicatado de paredes  24  m²   32,00 € 10 % 691,20 €
|  Plato de ducha         1  ud  410,00 €       410,00 €
|  ...                                             |
|                                                  |
|                         Base imponible  8.000,00 €|
|                         IVA 10 % (s/ 8.000,00) 800,00 €
|                         ================= ------ |
|                         TOTAL           8.800,00 €|  Inter 700 14 pt
|                                                  |
|  Condiciones                                     |
|  Forma de pago: 30 % al empezar y el resto...    |
|  Este presupuesto es válido hasta el 01/01/2027. |
|                                                  |
|  ------------------------------------------------|
|  Reformas Peón S.L. · NIF B12345678 · P-2026-0014 · Página 1 de 2
+--------------------------------------------------+
```

### 10.3 Bloques

| Bloque | Contenido y reglas |
|---|---|
| Logotipo | Hueco opcional de hasta 45 × 18 mm, alineado a la izquierda, sin deformarlo (se ajusta conservando proporción). Sin logotipo, ese hueco lo ocupa el nombre del profesional en Poppins 700 16 pt (no queda un hueco en blanco) |
| Rótulo | «PRESUPUESTO» en Poppins 700 20 pt, alineado a la derecha, debajo el número en Inter 600 12 pt. Filete de 1,5 pt en terracota bajo la cabecera |
| Fechas | «Fecha» y «Válido hasta» en Inter 400 9,5 pt, formato `dd/mm/aaaa`. La fecha es la del envío (D1); en la vista previa del borrador es la de hoy |
| De / Para | Dos columnas de 80 mm con etiqueta en Inter 600 8 pt en mayúsculas y datos en 9,5 pt. «De»: nombre o razón social, NIF, domicilio, teléfono y correo del profesional. «Para»: nombre del cliente, NIF y domicilio si los hay. Los de un presupuesto enviado son los de cuando se envió (D11 del Bloque 8, ADR-010), aunque después cambien; los de uno enviado antes de la migración 0021, los de hoy. Sin datos de cliente que no existan: no se pintan «—» |
| Asunto | Solo si existe; Poppins 600 12 pt debajo de las partes |
| Tabla de líneas | Columnas (170 mm): Concepto 66, Cant. 16, Ud. 14, Precio 26, Dto. 16, Importe 32. La columna Dto. solo aparece si alguna línea tiene descuento (el concepto gana el espacio). Cabecera `#FBEEE0` con texto Inter 600 9 pt. Filas en Inter 400 9,5 pt, separadas por un filete de 0,5 pt `#EADDCF` (decorativo) y por 3 mm de aire. Cantidad, precio e importe alineados a la derecha. Texto largo del concepto se parte en varias líneas dentro de su celda; nunca se recorta |
| Salto de página | La cabecera de la tabla se repite en cada página. Una línea no se parte entre dos páginas. El bloque de totales no se queda solo en una página: va siempre con, al menos, las dos últimas líneas |
| Totales | Bloque de 75 mm alineado a la derecha: «Base imponible», una fila por tipo de IVA con su base («IVA 10 % sobre 8.000,00 €»), y «Total» con Inter 700 14 pt sobre un filete superior de 1 pt. **Dos tipos de IVA:** dos filas de IVA (10 % y 21 %) cada una con su base, y debajo, en 8,5 pt: «Las líneas al 21 % no forman parte de la obra y se facturarán por separado.» **Cliente empresa:** debajo, en 8,5 pt: «El IVA es el que se repercutiría. Si corresponde aplicar la inversión del sujeto pasivo, la factura irá sin IVA.» (ADR-034). **IVA pendiente** (solo en un borrador sin destinatario): «IVA: por determinar» y «Total sin IVA» |
| Condiciones | Rótulo en Inter 600 9 pt; texto en Inter 400 8,5 pt: condiciones de pago del profesional y notas del presupuesto, y la frase «Este presupuesto es válido hasta el {fecha}.» Se parte entre páginas si es largo, sin dejar el rótulo solo al final |
| Pie | En todas las páginas, Inter 400 8 pt `#6B5D54`: «{Profesional} · NIF {NIF} · {número}{ · versión n} · Página {i} de {n}» y un filete superior de 0,5 pt. En la demo, además, la banda de 10.5 |

### 10.4 Versión

En la versión 2 en adelante el rótulo lleva «Versión {n}» bajo el número. No se dibuja ninguna marca de «sustituida»: un PDF de una versión antigua es lo que se envió en su día. El nombre del archivo es `{número}.pdf` y, desde la versión 2, `{número}-v{n}.pdf`.

### 10.5 Marcas

| Marca | Cuándo | Aspecto |
|---|---|---|
| **BORRADOR** | Presupuesto en estado borrador (vista previa y PDF de un borrador). Nunca en un enviado o posterior | Texto «BORRADOR» en Poppins 700, 96 pt, mayúsculas, inclinado 45° y centrado en la página, relleno `#7A4A00` al 16 % (token `--color-mark-bg`), sin contorno. Se dibuja **sobre** el contenido de cada página: no la tapan las cabeceras de tabla. El texto de debajo sigue teniendo 10,21:1 (probado con la mezcla, apartado 11.3) |
| **Documento de demostración** | Siempre que el espacio sea de demostración (RN-13), en borrador o enviado, en todas las páginas | Texto «Documento de demostración» en Poppins 600, 40 pt, inclinado 45°, mismo relleno que BORRADOR, en una diagonal paralela desplazada hacia abajo y a la derecha del centro, para no cruzarse con «BORRADOR». El desplazamiento es de 70 mm o, si el texto se sale, el mayor que deja 8 mm de margen hasta el borde del papel (con este cuerpo, unos 60 mm). Además, una banda de 8 mm al pie de cada página (`#FBEEE0`, texto Inter 600 9 pt «Documento de demostración») que no se puede recortar sin perder el pie. No se puede quitar (RN-F-09) |

La marca la dibuja el servidor en el propio PDF, no la SPA.

### 10.6 Cifras y formato

- Importes con el mismo formato que la app (`1.234,50 €` se escribe `1234,50 €` hasta cuatro cifras enteras y con separador de miles desde cinco, como `lib/format`): una sola función en el servidor, con pruebas que comparan el PDF con la salida de la app. Fechas `dd/mm/aaaa`. Porcentajes «10 %» con espacio fino.
- Cifras tabulares. ReportLab no aplica las cifras tabulares de Inter por sí solo: el subconjunto incrustado debe construirse con la variante tabular como predeterminada, o los importes no alinearán dígito a dígito. Con alineación a la derecha y dos decimales, las comas sí alinean aunque las cifras no sean tabulares: es un riesgo estético, no de legibilidad.
- Nada de lo interno sale en el PDF: ni el origen del precio, ni «Es material», ni «No se instala», ni notas de revisión.

### 10.7 Base de la factura (Bloque 8): qué cambia

Mismo bastidor (márgenes, fuentes, tabla, totales, pie, marcas de demostración). Cambia:

| Aspecto | Presupuesto | Factura |
|---|---|---|
| Rótulo | «PRESUPUESTO», filete terracota | «FACTURA» (o «FACTURA RECTIFICATIVA»), filete en la tinta `#3A2E28`: ante dos documentos sobre una mesa, el de filete oscuro es el fiscal |
| Número | `P-2026-0014` y versión | `F-2026-0013`; sin versión. La rectificativa cita las facturas que rectifica y el motivo |
| Marca BORRADOR | En el borrador | Un borrador de factura sí la lleva y no tiene número; una emitida no lleva ninguna (la marca solo existe en la demo, RN-F-09) |
| Fechas | Fecha y «Válido hasta» | «Fecha de expedición», fecha de operación si difiere, «Vencimiento» |
| De / Para | NIF y domicilio del cliente si existen | Obligatorios los dos (RN-F-06): NIF y domicilio del emisor y del destinatario. Sin ellos no se emite, así que el PDF nunca los muestra vacíos |
| Asunto | «Asunto» | «Descripción de la operación» |
| Tabla | Igual | Igual; en fases: líneas «Ya facturado (F-…)» restando |
| Totales | Base, IVA por tipo, total | Base, tipo, cuota, total, retención y garantía si las hay; si hay inversión del sujeto pasivo, cuota 0 y la mención legal |
| Condiciones | Condiciones y validez | Forma de pago, cuenta de ingreso y vencimiento; sin validez |
| Verifactu | — | Código QR y la frase de verificabilidad (RF-VF-04), en el pie de la primera página |
| Pie | Profesional, número, página | Igual más la identificación del sistema informático que exija el registro |

### 10.8 Accesibilidad del PDF

Texto real seleccionable (nunca imagen), orden de lectura el visual, título del documento («Presupuesto P-2026-0014») y idioma `es-ES` en los metadatos. El etiquetado de accesibilidad de PDF (etiquetas de tabla y de lectura) no lo genera ReportLab: es una limitación conocida (ADR-010) y la alternativa accesible es la ficha del presupuesto, que es texto de la propia app.

## 11. Accesibilidad (WCAG 2.2 AA) y uso en móvil con una mano

### 11.1 Móvil con una mano

- **Primario al alcance del pulgar.** El botón primario de cada pantalla va anclado abajo (listado: «Nuevo presupuesto»; editor: «Vista previa»; vista previa: «Compartir PDF»; ficha: la acción principal del estado). Lo que se lee va arriba.
- **Una pieza abierta a la vez.** En el editor, una línea desplegada a la vez; los campos de «Datos» se pliegan cuando están completos.
- **Teclados a medida.** `inputmode="decimal"` para cantidad, precio, descuento; `type="search"` en búsquedas; `autocomplete="off"` donde el navegador sugeriría datos que no son (concepto, cantidad). Unidades con `<select>` nativo.
- **Objetivos.** Todo ≥ 44 px (los primarios 48), 8 px entre contiguos. «Más», «Editar», «Quitar», «Subir», «Bajar», chips de filtro, filas de versión y de catálogo, todos con 44 px de alto como mínimo. Las casillas «Es material» y «No se instala» llevan la etiqueta como área tocable.
- **Sin gestos exclusivos.** Nada se hace solo arrastrando, deslizando o con pulsación larga.
- **Con teclado abierto** (altura útil < 420 px) la barra inferior anclada deja de estar fija y pasa al final del contenido, para no tapar el campo.
- **Sin pérdida al interrumpir.** El guardado automático y la conservación de lo escrito tras un error cubren el caso del trabajador que recibe una llamada a mitad de una línea.

### 11.2 Reglas de WCAG 2.2 AA que tocan a este bloque

- **Foco visible** de §Diseño en todo control nuevo; el foco no queda oculto bajo la barra anclada (2.4.11): `scroll-padding-bottom` ≥ 96 px.
- **Orden y nombre.** Cada pantalla tiene un `h1` (listado: «Presupuestos»; editor y ficha: el número; catálogo: «Catálogo de conceptos»). Las líneas del editor son `<li>` de una lista con nombre «Líneas». En la ficha, en portátil, las líneas son una `<table>` con `<caption>` visualmente oculto «Líneas del presupuesto» y `<th scope="col">`; en móvil, la tarjeta apilada mantiene las etiquetas visibles.
- **Estados sin color.** Chip con icono y texto; borrador con borde discontinuo y lápiz; sin precio con `(!)` y texto; error con icono y texto; marca «BORRADOR» en el PDF por forma y texto.
- **Regiones vivas, pocas.** En el editor, una `status` oculta para guardado, totales y resultados de búsqueda de sugerencias; los avisos con su `role`. Nada se anuncia carácter a carácter ni a cada pulsación; los importes recalculados se anuncian una vez al terminar el guardado.
- **Combobox** (cliente y concepto) con el patrón ARIA 1.2 y operables con flechas, Intro y Escape; sin atajos de una tecla.
- **Hojas.** `ConfirmSheet` y las hojas del catálogo atrapan el foco, se cierran con Escape y devuelven el foco al elemento que las abrió. Foco inicial en la acción segura.
- **Entrada redundante (3.3.7).** Los datos escritos no se piden otra vez, no se pierden en un error ni en un 409 (se conservan en «Lo que habías escrito»).
- **Ayuda coherente (3.2.6).** «¿Por qué?» y «¿Por qué lo pregunto?» están siempre en el mismo sitio relativo.
- **Autenticación y tiempo.** Ningún aviso importante desaparece solo; los `success` en `status` pueden retirarse a los 6 s.
- **Movimiento.** Con `prefers-reduced-motion: reduce`: sin giro del chevron, sin deslizamiento de hojas (aparición instantánea), sin animación de esqueletos (fijos), spinner de «Creando…» sustituido por un icono fijo, y sin transiciones de aparición de avisos.
- **Reflujo.** 320 px y zoom 200 % sin desplazamiento horizontal; textos largos (concepto, asunto, nombre) se parten.
- **Idioma.** `lang="es"`. Conceptos escritos por el usuario no se marcan.

### 11.3 Contraste medido (WCAG 2.x, tokens actuales)

Los pares ya medidos en `docs/02` y en 06 se reutilizan. Pares nuevos de este bloque, calculados con la fórmula de luminancia relativa:

| Par | Claro | Oscuro | Mínimo |
|---|---|---|---|
| `text` sobre `draft-bg` (texto del chip de borrador) | 11,00:1 | 12,72:1 | 4,5:1 |
| `text-muted` sobre `draft-bg` | 5,31:1 | 7,14:1 | 4,5:1 |
| `draft` sobre `bg` (borde discontinuo de la tarjeta de borrador) | 7,02:1 | 10,48:1 | 3:1 |
| `draft` sobre `surface` (ídem, sobre la tarjeta) | 7,34:1 | 9,61:1 | 3:1 |
| `text-muted` sobre `info-bg` (texto de ayuda en avisos) | 5,68:1 | 7,07:1 | 4,5:1 |
| `text` sobre `success-bg` (tarjeta «Creado») | 11,39:1 | 12,52:1 | 4,5:1 |
| `warning` sobre `surface` (filas «Sin precio», «IVA pendiente») | 7,37:1 | 10,59:1 | 4,5:1 |
| **`primary` sobre `draft-bg`** | **4,45:1** | 6,44:1 | 4,5:1 **no cumple en claro** |

El último par es el motivo de la regla del apartado 4: **no se pone texto `primary` ni enlaces sobre `draft-bg`**; el fondo de la tarjeta de borrador es `surface` y solo el chip usa `draft-bg` (con texto `draft`, 6,25:1 y 8,51:1, ya medido).

PDF sobre papel blanco: `text` 13,11:1, `text-muted` 6,33:1 (pie y datos secundarios), `primary` 5,30:1 (rótulos), `text` sobre `#FBEEE0` 11,50:1 (cabecera de tabla), `text-muted` sobre `#FBEEE0` 5,55:1. Marca `#7A4A00` al 16 % sobre blanco: queda como `#EAE2D6`, y el texto `text` encima da 10,21:1 y `text-muted` 4,93:1. El filete `#EADDCF` (1,33:1) y la base de las filas son decorativos; no llevan información.

## 12. Microcopias (claves i18n propuestas)

Convención: `quotes.*` para presupuestos, `catalog.*` para el catálogo y `chat.proposal.*` para la tarjeta del chat (amplía el bloque `chat.*`). Tuteo, frases cortas, sin exclamaciones y sin «token», «payload», «entidad» ni «idempotente». Importes con `lib/format`. Pluralización con `vue-i18n` (`a | b | c`: cero, uno, varios).

### 12.1 Comunes y estados

| Clave | Texto |
|---|---|
| `nav.quotes` | Presupuestos |
| `quotes.status.draft` | Borrador |
| `quotes.status.sent` | Enviado |
| `quotes.status.accepted` | Aceptado |
| `quotes.status.rejected` | Rechazado |
| `quotes.status.expired` | Caducado |
| `quotes.status.partlyInvoiced` | Facturado en parte |
| `quotes.status.invoiced` | Facturado |
| `quotes.status.superseded` | Sustituida |
| `quotes.version` | versión {n} |
| `quotes.versionCurrent` | Vigente |
| `quotes.number` | Presupuesto {number} |
| `quotes.back` | Presupuestos |
| `quotes.more` | Más |
| `quotes.readOnly` | Tu suscripción ha terminado. Puedes ver y descargar tus presupuestos, pero no crear ni modificar. |
| `quotes.offline.title` | No hay conexión |
| `quotes.offline.body` | No se ha guardado nada. Inténtalo cuando vuelva. |

### 12.2 Listado

| Clave | Texto |
|---|---|
| `quotes.list.title` | Presupuestos |
| `quotes.list.new` | Nuevo presupuesto |
| `quotes.list.catalog` | Catálogo |
| `quotes.list.catalogLabel` | Catálogo de conceptos |
| `quotes.list.search` | Buscar |
| `quotes.list.searchPlaceholder` | Cliente, número o asunto |
| `quotes.list.searchClear` | Borrar |
| `quotes.list.count` | Ningún presupuesto \| 1 presupuesto \| {count} presupuestos |
| `quotes.list.filter.label` | Filtrar por estado |
| `quotes.list.filter.all` | Todos |
| `quotes.list.filter.draft` | Borradores |
| `quotes.list.filter.sent` | Enviados |
| `quotes.list.filter.accepted` | Aceptados |
| `quotes.list.filter.rejected` | Rechazados |
| `quotes.list.filter.expired` | Caducados |
| `quotes.list.filter.invoiced` | Facturados |
| `quotes.list.more` | Ver más |
| `quotes.list.loading` | Cargando presupuestos… |
| `quotes.list.validUntil` | Válido hasta {date} |
| `quotes.list.withoutVat` | {amount} sin IVA |
| `quotes.list.unpriced` | {count} línea sin precio \| {count} líneas sin precio |
| `quotes.list.newVersionPending` | Hay una versión nueva sin enviar |
| `quotes.list.empty.title` | Todavía no tienes presupuestos |
| `quotes.list.empty.body` | Crea el primero con el formulario o pídeselo al asistente. |
| `quotes.list.empty.create` | Crear presupuesto |
| `quotes.list.empty.assistant` | Pídeselo al asistente |
| `quotes.list.empty.filter` | No tienes presupuestos {status}. |
| `quotes.list.empty.showAll` | Ver todos |
| `quotes.list.empty.search` | No hay resultados para «{query}». |
| `quotes.list.empty.searchClear` | Borrar la búsqueda |
| `quotes.list.error.title` | No se han podido cargar los presupuestos |
| `quotes.list.error.body` | No se ha perdido nada. Inténtalo de nuevo. |
| `quotes.list.retry` | Volver a intentarlo |

`{status}` en `quotes.list.empty.filter` toma la forma plural del filtro («borradores», «enviados», «aceptados», «rechazados», «caducados», «facturados»).

### 12.3 Alta y editor

| Clave | Texto |
|---|---|
| `quotes.create.title` | Nuevo presupuesto |
| `quotes.create.customer` | Cliente |
| `quotes.create.customerNew` | Crear cliente nuevo con este nombre |
| `quotes.create.subject` | Asunto (opcional) |
| `quotes.create.submit` | Crear borrador |
| `quotes.create.hint` | Al crearlo se le asigna un número. Podrás cambiarlo todo mientras sea un borrador. |
| `quotes.editor.save.saved` | Guardado |
| `quotes.editor.save.savedAt` | Guardado a las {time} |
| `quotes.editor.save.saving` | Guardando… |
| `quotes.editor.save.offline` | Sin guardar: no hay conexión. Se guardará al volver. |
| `quotes.editor.save.saveNow` | Guardar |
| `quotes.editor.save.error` | No se ha podido guardar. |
| `quotes.editor.save.retry` | Volver a intentarlo |
| `quotes.editor.loading` | Cargando el presupuesto |
| `quotes.editor.notFound` | Este presupuesto no existe o ya no está disponible. |
| `quotes.editor.goList` | Ir a Presupuestos |
| `quotes.editor.leave.title` | Hay cambios sin guardar |
| `quotes.editor.leave.stay` | Seguir aquí |
| `quotes.editor.leave.leave` | Salir sin guardar |
| `quotes.editor.preview` | Vista previa |
| `quotes.editor.data` | Datos |
| `quotes.editor.customer` | Cliente |
| `quotes.editor.subject` | Asunto |
| `quotes.editor.recipient.legend` | Para quién es la obra |
| `quotes.editor.recipient.private` | Particular |
| `quotes.editor.recipient.privateHelp` | Persona que usa la vivienda para vivir, no para un negocio. |
| `quotes.editor.recipient.community` | Comunidad de propietarios |
| `quotes.editor.recipient.business` | Empresa o profesional |
| `quotes.editor.recipient.why` | ¿Por qué lo pregunto? |
| `quotes.editor.recipient.whyBody` | Con esto se decide si la obra lleva IVA del 10 % o del 21 %. Si no lo sabes aún, puedes dejarlo y completarlo antes de enviar. |
| `quotes.editor.dwelling.legend` | La vivienda se terminó hace más de 2 años |
| `quotes.editor.dwelling.yes` | Sí |
| `quotes.editor.dwelling.no` | No |
| `quotes.editor.valid.label` | Válido durante (días) |
| `quotes.editor.valid.until` | hasta el {date} |
| `quotes.editor.notes` | Condiciones y notas |
| `quotes.editor.notesHelp` | Salen tal cual en el PDF. |
| `quotes.editor.discardVersion.menu` | Descartar la versión nueva |
| `quotes.editor.duplicate.menu` | Duplicar |
| `quotes.editor.duplicate.banner` | Copia del presupuesto {number}. Los precios salen de ese presupuesto: revísalos, y la validez, antes de enviarlo. |
| `quotes.editor.customerHelp` | Para otro cliente, duplica el presupuesto. |
| `quotes.duplicate.title` | Duplicar presupuesto |
| `quotes.duplicate.body` | Se crea un borrador nuevo con otro número. Puedes elegir otro cliente. |
| `quotes.duplicate.customer` | Cliente |
| `quotes.duplicate.otherCustomer` | Con otro cliente, tendrás que indicar de nuevo para quién es la obra. |
| `quotes.duplicate.cancel` | Volver |
| `quotes.duplicate.confirm` | Crear copia |
| `quotes.editor.newVersion.banner` | Versión {n}, en borrador. La versión {prev} sigue enviada y no cambia hasta que envíes esta. |

Líneas:

| Clave | Texto |
|---|---|
| `quotes.lines.title` | Líneas |
| `quotes.lines.caption` | Líneas del presupuesto |
| `quotes.lines.add` | Añadir línea |
| `quotes.lines.edit` | Editar |
| `quotes.lines.done` | Hecho |
| `quotes.lines.remove` | Quitar |
| `quotes.lines.removed` | Línea «{concept}» quitada. |
| `quotes.lines.undo` | Deshacer |
| `quotes.lines.up` | Subir |
| `quotes.lines.down` | Bajar |
| `quotes.lines.concept` | Concepto |
| `quotes.lines.suggestions` | Ninguna sugerencia \| 1 sugerencia \| {count} sugerencias |
| `quotes.lines.quantity` | Cantidad |
| `quotes.lines.unit` | Unidad |
| `quotes.lines.price` | Precio sin IVA |
| `quotes.lines.discount` | Descuento |
| `quotes.lines.amount` | Importe |
| `quotes.lines.noAmount` | Sin importe |
| `quotes.lines.setPrice` | Poner precio |
| `quotes.lines.material` | Es material |
| `quotes.lines.moreOptions` | Más opciones |
| `quotes.lines.outside` | No se instala (se vende suelto) |
| `quotes.lines.outsideHelp` | Va al 21 % aunque la obra vaya al 10 %. |
| `quotes.lines.calculating` | Calculando… |
| `quotes.lines.unit.ud` | ud |
| `quotes.lines.unit.m` | m |
| `quotes.lines.unit.m2` | m² |
| `quotes.lines.unit.m3` | m³ |
| `quotes.lines.unit.kg` | kg |
| `quotes.lines.unit.l` | l |
| `quotes.lines.unit.h` | h |
| `quotes.lines.unit.day` | día |
| `quotes.lines.unit.lot` | partida |
| `quotes.lines.error.concept` | Escribe qué trabajo o material es. |
| `quotes.lines.error.quantity` | Pon una cantidad mayor que 0. |
| `quotes.lines.error.price` | El precio no puede ser negativo. |
| `quotes.lines.error.discount` | El descuento va de 0 a 100 %. |
| `quotes.lines.error.number` | Escribe solo números. Por ejemplo: 12,50. |
| `quotes.lines.saveCatalog` | Guardar en el catálogo |
| `quotes.lines.inCatalog` | En el catálogo |

Origen del precio:

| Clave | Texto |
|---|---|
| `quotes.origin.similar` | Del presupuesto {number} |
| `quotes.origin.catalog` | Del catálogo |
| `quotes.origin.median` | Mediana de {count} factura, rango {min}–{max} € \| Mediana de {count} facturas, rango {min}–{max} € |
| `quotes.origin.excluded` | {count} excluida por salirse de lo normal \| {count} excluidas por salirse de lo normal |
| `quotes.origin.manual` | Precio puesto por ti |
| `quotes.origin.changed` | Cambiado por ti. Antes: {previous} |
| `quotes.origin.noneZero` | Sin precio: no hay datos de este trabajo |
| `quotes.origin.noneFew` | Sin precio: {count} muestra, faltan para proponerlo \| Sin precio: {count} muestras, faltan para proponerlo |

Totales:

| Clave | Texto |
|---|---|
| `quotes.totals.base` | Base |
| `quotes.totals.vat` | IVA {rate} % |
| `quotes.totals.vatOn` | IVA {rate} % sobre {base} |
| `quotes.totals.total` | Total |
| `quotes.totals.totalNoVat` | Total sin IVA |
| `quotes.totals.vatPending` | IVA pendiente |
| `quotes.totals.vatPendingRecipient` | Falta indicar para quién es la obra. Con eso se decide si va al 10 % o al 21 %. |
| `quotes.totals.complete` | Completar |
| `quotes.totals.vatOfWork` | IVA de la obra: {rate} % |
| `quotes.totals.why` | ¿Por qué? |
| `quotes.totals.twoRates` | Este presupuesto tiene líneas a dos tipos de IVA. Al facturarlo se generarán 2 facturas: una con la obra al 10 % y otra con lo que va al 21 %. |
| `quotes.totals.materialNear` | El material es el {pct} % de la base. Si pasa del 40 %, toda la obra irá al 21 %. |
| `quotes.totals.materialOver` | El material es el {pct} % de la base: toda la obra va al 21 %. |
| `quotes.totals.announce` | Total {amount} |

Conflicto de edición:

| Clave | Texto |
|---|---|
| `quotes.conflict.title` | Este presupuesto ha cambiado en otro sitio |
| `quotes.conflict.body` | Lo tienes abierto en otra pestaña o dispositivo y allí se ha modificado. Tus últimos cambios no se han guardado. |
| `quotes.conflict.reload` | Cargar lo último |
| `quotes.conflict.mine` | Lo que habías escrito |
| `quotes.conflict.mineItem` | {field}: {value} |
| `quotes.conflict.mineDone` | Ya lo he revisado |
| `quotes.conflict.locked.title` | Este presupuesto ya está enviado |
| `quotes.conflict.locked.body` | Ya está enviado, así que no se puede editar. Puedes crear una versión nueva. |
| `quotes.conflict.locked.newVersion` | Crear versión nueva |
| `quotes.conflict.locked.view` | Ver el presupuesto |

Descartar la versión nueva y guardar en el catálogo:

| Clave | Texto |
|---|---|
| `quotes.discardVersion.title` | ¿Descartar la versión nueva? |
| `quotes.discardVersion.body` | Se descarta la versión {n} y lo que has escrito en ella. Se vuelve a la versión {prev}, que sigue enviada. No se puede deshacer. |
| `quotes.discardVersion.cancel` | Volver |
| `quotes.discardVersion.confirm` | Descartar la versión nueva |
| `quotes.discardVersion.done` | Versión nueva descartada. |
| `quotes.saveCatalog.title` | Guardar en el catálogo |
| `quotes.saveCatalog.save` | Guardar |
| `quotes.saveCatalog.exists` | Ya tienes «{concept}» en el catálogo a {price}. ¿Quieres actualizar su precio a {newPrice}? |
| `quotes.saveCatalog.update` | Actualizar el precio |
| `quotes.saveCatalog.separate` | Guardar como concepto aparte |
| `quotes.saveCatalog.done` | Guardado en el catálogo. |

### 12.4 Vista previa y compartir

| Clave | Texto |
|---|---|
| `quotes.pdf.title` | Vista previa |
| `quotes.pdf.back` | Volver al presupuesto |
| `quotes.pdf.draftNote` | Así se verá el PDF. La marca «Borrador» desaparece cuando lo envías. |
| `quotes.pdf.imageNote` | Esta vista previa es una imagen del PDF. Lo mismo que ves aquí está escrito en el presupuesto. |
| `quotes.pdf.share` | Compartir PDF |
| `quotes.pdf.download` | Descargar PDF |
| `quotes.pdf.view` | Ver PDF |
| `quotes.pdf.loading` | Preparando el PDF… |
| `quotes.pdf.error.title` | No se ha podido preparar el PDF |
| `quotes.pdf.error.body` | Tus datos están a salvo. Inténtalo de nuevo. |
| `quotes.pdf.error.retry` | Volver a intentarlo |
| `quotes.pdf.region` | Vista previa del PDF |
| `quotes.pdf.actions` | Compartir o descargar el PDF |
| `quotes.pdf.tapToShare` | El PDF está listo. Toca para compartirlo. |
| `quotes.pdf.shareFailed` | No se ha podido abrir el menú de compartir. Puedes descargar el PDF. |
| `quotes.send.title` | Pasar a «Enviado» |
| `quotes.send.intro` | Al compartir este PDF, el presupuesto {number} pasa a «Enviado». |
| `quotes.send.introDownload` | Al descargar este PDF, el presupuesto {number} pasa a «Enviado». |
| `quotes.send.noEdit` | Ya no se podrá editar. Si luego quieres cambiar algo, se crea una versión nueva. |
| `quotes.send.noMark` | El PDF sale sin la marca «Borrador». |
| `quotes.send.byYou` | Kapataz no se lo manda al cliente: lo compartes tú. |
| `quotes.send.demo` | El PDF llevará la marca «Documento de demostración». |
| `quotes.send.customer` | Cliente |
| `quotes.send.total` | Total |
| `quotes.send.totalNoVat` | Total sin IVA |
| `quotes.send.validUntil` | Válido hasta |
| `quotes.send.cancel` | Volver |
| `quotes.send.done` | Presupuesto marcado como enviado. |
| `quotes.send.aborted` | El presupuesto ya está en «Enviado», pero no has compartido el PDF. Puedes hacerlo cuando quieras. |
| `quotes.send.tapToShare` | Listo: el presupuesto está en «Enviado». Toca para compartir el PDF. |
| `quotes.send.failed` | No se ha podido marcar como enviado. No se ha cambiado nada. Inténtalo de nuevo. |
| `quotes.missing.title` | Falta esto para poder enviarlo |
| `quotes.missing.none` | No se ha enviado nada. |
| `quotes.missing.complete` | Completar |
| `quotes.missing.recipient` | Para quién es la obra |
| `quotes.missing.dwelling` | Si la vivienda se terminó hace más de 2 años |
| `quotes.missing.lines` | Al menos una línea |
| `quotes.missing.linePrice` | El precio de «{concept}» |
| `quotes.missing.unknown` | Falta un dato: revisa el presupuesto. |

### 12.5 Ficha, versiones y estados

| Clave | Texto |
|---|---|
| `quotes.detail.sentOn` | Enviado el {date} |
| `quotes.detail.acceptedOn` | Aceptado el {date} |
| `quotes.detail.rejectedOn` | Rechazado el {date} |
| `quotes.detail.expiredOn` | Caducó el {date} |
| `quotes.detail.accept` | Marcar aceptado |
| `quotes.detail.reject` | Marcar rechazado |
| `quotes.detail.modify` | Modificar |
| `quotes.detail.modifyHelp` | Crea una versión nueva en borrador. La que ya enviaste no cambia. |
| `quotes.detail.continueVersion` | Seguir con la versión {n} |
| `quotes.detail.duplicate` | Duplicar |
| `quotes.detail.blockedByDraft` | Tienes una versión nueva sin enviar. Envíala o descártala primero. |
| `quotes.detail.goDraft` | Ir a la versión nueva |
| `quotes.accept.title` | Marcar como aceptado |
| `quotes.accept.body` | Anota que {customer} ha aceptado el presupuesto {number}. Después podrás facturarlo. |
| `quotes.accept.confirm` | Marcar aceptado |
| `quotes.accept.done` | Presupuesto {number} marcado como aceptado. |
| `quotes.reject.title` | Marcar como rechazado |
| `quotes.reject.body` | El presupuesto {number} queda cerrado y ya no se puede aceptar. Si el cliente cambia de idea, puedes duplicarlo. |
| `quotes.reject.confirm` | Marcar rechazado |
| `quotes.reject.done` | Presupuesto {number} marcado como rechazado. |
| `quotes.reject.cancel` | Volver |
| `quotes.versions.title` | Versiones |
| `quotes.versions.item` | Versión {n} |
| `quotes.versions.viewing` | Estás viendo la versión {n}, que ha sido sustituida por la versión {m}. |
| `quotes.versions.goCurrent` | Ir a la versión vigente |

### 12.6 Propuesta del agente (`chat.proposal.*`)

| Clave | Texto |
|---|---|
| `chat.proposal.label` | Propuesta |
| `chat.proposal.group` | Propuesta: {title} |
| `chat.proposal.draftNote` | Se guarda como borrador: no se envía ni se emite nada. |
| `chat.proposal.pending` | Hay una propuesta pendiente de confirmar. |
| `chat.proposal.expires` | Puedes confirmarla hasta las {time}. |
| `chat.proposal.newCustomer` | Cliente nuevo: «{name}» no está en tus clientes. Se creará al confirmar, solo con el nombre. |
| `chat.proposal.unpriced` | {count} línea sin precio: la rellenarás al abrir el presupuesto. \| {count} líneas sin precio: las rellenarás al abrir el presupuesto. |
| `chat.proposal.lines` | Líneas de la propuesta |
| `chat.proposal.restLines` | Resto de líneas de la propuesta |
| `chat.proposal.moreLines` | Ver la línea \| Ver las {count} líneas |
| `chat.proposal.confirm` | Confirmar |
| `chat.proposal.discard` | Descartar |
| `chat.proposal.confirming` | Creando… |
| `chat.proposal.confirmingStatus` | Creando el presupuesto |
| `chat.proposal.busy` | Espera a que termine. |
| `chat.proposal.checking` | Comprobando la propuesta… |
| `chat.proposal.created` | Presupuesto {number} creado como borrador |
| `chat.proposal.createdStatus` | Presupuesto {number} creado como borrador. |
| `chat.proposal.createdSummary` | {customer} · Total sin IVA: {total} |
| `chat.proposal.open` | Abrir el presupuesto |
| `chat.proposal.discarded` | Propuesta descartada. No se ha guardado nada. |
| `chat.proposal.discardedStatus` | Propuesta descartada. |
| `chat.proposal.expired` | Esta propuesta ha caducado. No se ha guardado nada. Pídeselo de nuevo al asistente. |
| `chat.proposal.stale` | Esta propuesta ya no está al día: algo ha cambiado desde que la preparé. No se ha guardado nada. Pídeselo de nuevo al asistente. |
| `chat.proposal.rate` | Has confirmado muchas propuestas seguidas. Espera {seconds} segundos y vuelve a intentarlo. |
| `chat.proposal.error` | No se ha podido crear el presupuesto. No se ha guardado nada. Inténtalo de nuevo. |
| `chat.proposal.discardError` | No se ha podido descartar la propuesta. Inténtalo de nuevo. |
| `chat.proposal.offline` | No hay conexión. No se ha guardado nada. |
| `chat.proposal.unreachable` | No se puede comprobar esta propuesta ahora. |
| `chat.proposal.gone` | Esta propuesta ya no está disponible. |
| `chat.proposal.retry` | Volver a intentarlo |

### 12.7 Catálogo

| Clave | Texto |
|---|---|
| `catalog.title` | Catálogo de conceptos |
| `catalog.add` | Añadir concepto |
| `catalog.search` | Buscar un concepto |
| `catalog.filter.label` | Ver conceptos |
| `catalog.filter.active` | Activos |
| `catalog.filter.archived` | Archivados |
| `catalog.item.price` | {price} por {unit} |
| `catalog.item.material` | Material |
| `catalog.item.edit` | Editar |
| `catalog.item.archive` | Archivar |
| `catalog.item.restore` | Restaurar |
| `catalog.archived` | Concepto «{name}» archivado. |
| `catalog.restored` | Concepto «{name}» restaurado. |
| `catalog.undo` | Deshacer |
| `catalog.empty.title` | Tu catálogo está vacío |
| `catalog.empty.body` | Guarda aquí lo que cobras por cada trabajo y se rellenará solo al hacer un presupuesto. |
| `catalog.empty.archived` | No tienes conceptos archivados. |
| `catalog.empty.search` | No hay resultados para «{query}». |
| `catalog.error` | No se ha podido cargar el catálogo. No se ha perdido nada. |
| `catalog.form.add` | Añadir concepto |
| `catalog.form.edit` | Editar concepto |
| `catalog.form.name` | Concepto |
| `catalog.form.unit` | Unidad |
| `catalog.form.price` | Precio de referencia sin IVA |
| `catalog.form.material` | Es material |
| `catalog.form.materialHelp` | Cuenta para el límite del 40 % del IVA reducido. |
| `catalog.form.duplicate` | Ya tienes un concepto con este nombre. Elige otro o edita el que hay. |
| `catalog.form.save` | Guardar |
| `catalog.form.cancel` | Cancelar |
| `catalog.form.unsaved` | Hay cambios sin guardar. |
| `catalog.form.stay` | Seguir aquí |
| `catalog.form.discard` | Descartar cambios |
| `catalog.suggest.title` | Sugerencias de tu histórico |
| `catalog.suggest.count` | Ninguna sugerencia \| 1 sugerencia \| {count} sugerencias |
| `catalog.suggest.loading` | Buscando conceptos en tu histórico… |
| (respaldo) | `quotes.origin.median` y, si las hay, `quotes.origin.excluded`: los mismos textos que en la línea |
| `catalog.suggest.add` | Añadir |
| `catalog.suggest.added` | «{name}» añadido al catálogo. |
| `catalog.suggest.dismiss` | Descartar |
| `catalog.suggest.dismissed` | Sugerencia «{name}» descartada. |
| `catalog.suggest.see` | Ver sugerencias |
| `catalog.suggest.error` | No se han podido preparar las sugerencias. |
| `catalog.suggest.retry` | Volver a intentarlo |

## 13. Componentes

Nuevos y ampliaciones. Todos con tokens existentes; **no hay colores ni tokens nuevos**.

| Componente | Cambio | Uso |
|---|---|---|
| `BaseBadge` (ampliar) | Prop `icon` opcional que sustituye al icono del tono: `send`, `check`, `x`, `clock`, `half`, `double-check`, `layers`. Siempre icono más texto | Chips de estado del presupuesto |
| `ConfirmSheet` (ampliar) | Ranura por defecto para contenido propio (lista y resumen); el foco queda atrapado dentro y vuelve al elemento que la abrió al cerrarse; la confirmación no se activa con Intro desde fuera. Hoy solo admite `title`, `body`, etiquetas y `danger` y no atrapa el foco | Enviar, aceptar, rechazar, descartar versión nueva, guardar en el catálogo, salir con cambios |
| Tabla de importes (nueva, `components/base`) | La de §Diseño: tabla real en ≥ 640 px y tarjetas apiladas por debajo; solo lectura. Filas normales, sin precio, editable. El editor reutiliza su aspecto, no su código | Ficha, vista previa del PDF (lista equivalente) y tarjeta del agente |
| `PriceOrigin` (feature) | Fila con icono y texto según `kind`, con plurales y el rastro «Cambiado por ti» | Editor, ficha, tarjeta del agente |
| `QuoteTotals` (feature) | Base, IVA por tipo, «IVA pendiente», aviso de material, aviso de dos tipos. Lo común con las facturas (totales, tarjeta de línea, guardado automático y listado) está en `components/editor` y `components/list` (`docs/08` §15) | Editor, ficha, tarjeta del agente, hoja de enviar |
| `MissingDataPanel` (feature) | Lista de campos que faltan por código, con «Completar» | Vista previa, editor |
| `ProposalCard` (feature, en `features/chat` o `features/quotes`) | Todos los estados del apartado 8.2; recibe la carga firmada y nada más | Chat |
| `ComboBox` (base) | Patrón ARIA 1.2 con lista, `aria-activedescendant` y anuncio de resultados | Cliente, concepto |
| Composable `useShare` | Detecta `navigator.canShare({ files })`, comparte o descarga el `Blob`, y distingue `AbortError` y `NotAllowedError` | Vista previa y ficha |
| `PdfViewer` (reutilizar) | Sin marcas de campos; con el `Blob` del presupuesto | Vista previa |

## 14. Criterios de aceptación

Comprobables con pruebas de componente y de la vista (`qa-testing`) y, los de PDF, con pruebas del renderizador. Se citan con el prefijo CA-PR.

**Listado**
- CA-PR-01. `/presupuestos` muestra un `h1` «Presupuestos», el campo de búsqueda con etiqueta visible, los siete filtros y «Nuevo presupuesto». Con 360 px de ancho, el botón primario queda anclado abajo; desde 1024 px está en la cabecera.
- CA-PR-02. Cada tarjeta es un único enlace (≥ 56 px de alto) a `/presupuestos/:id` con número, chip, cliente, asunto, fecha e importe. Los textos largos se parten sin puntos suspensivos.
- CA-PR-03. Un borrador se dibuja con borde discontinuo, chip «Borrador» con lápiz y fondo `surface`; ningún enlace ni texto `primary` queda sobre `draft-bg`. Enviado y posteriores tienen borde continuo.
- CA-PR-04. Los filtros son un grupo con `aria-pressed`; elegir uno recarga la lista, anuncia el recuento en la región `status` y deja el estado en la URL (`?estado=`). «Facturados» incluye «Facturado en parte» y «Facturado».
- CA-PR-05. La búsqueda se lanza a los 400 ms de dejar de escribir y con Intro, no mueve el foco, anuncia «{n} presupuestos» y queda en la URL (`?q=`). «Borrar» la vacía.
- CA-PR-06. Con importe sin IVA por falta de destinatario, la tarjeta dice «{importe} sin IVA»; con líneas sin precio, «{n} línea(s) sin precio».
- CA-PR-07. «Ver más» carga la página siguiente sin perder la lista ni el foco; no hay scroll infinito.
- CA-PR-08. Sin presupuestos se ve «Todavía no tienes presupuestos» con «Crear presupuesto» y «Pídeselo al asistente»; sin resultados de filtro y de búsqueda se ven sus mensajes con su acción de salida.
- CA-PR-09. En carga hay cinco esqueletos y la lista lleva `aria-busy`; en error, un aviso `role="alert"` con «Volver a intentarlo» y los filtros siguen activos.
- CA-PR-10. Sin conexión se ve «No hay conexión» y la lista ya cargada se conserva.
- CA-PR-11. En solo lectura (RN-12) no hay «Nuevo presupuesto» y aparece el aviso de suscripción terminada.

**Alta y editor**
- CA-PR-12. «Nuevo presupuesto» abre un paso con Cliente (obligatorio) y Asunto (opcional); no se crea nada ni se gasta número hasta pulsar «Crear borrador».
- CA-PR-13. Al crearlo, el editor muestra el número `P-AAAA-NNNN` en el `h1` y el chip «Borrador»; en ningún sitio aparece «sin número definitivo».
- CA-PR-14. El editor guarda al salir de cada campo (y a los 800 ms en campos de texto) y muestra «Guardando…», «Guardado» o «Sin guardar» en la región `status`. «Guardar», siempre a la vista en la barra de abajo, guarda al momento, también lo escrito durante un guardado automático, y lo confirma con «Guardado»; con errores lleva el foco al primero, y si no puede dice por qué junto al botón.
- CA-PR-15. Sin conexión, lo escrito se conserva, aparece «Sin guardar: no hay conexión» y, al volver la red, se guarda solo. Con un error de guardado se ve «No se ha podido guardar» con «Volver a intentarlo» y no se pierde nada.
- CA-PR-16. Al salir con algo sin guardar aparece la hoja «Hay cambios sin guardar» con «Seguir aquí» (foco inicial) y «Salir sin guardar»; con todo guardado no hay hoja.
- CA-PR-17. Los datos son: cliente (solo lectura: no hay forma de cambiarlo en el editor, ni en borrador), asunto (hasta 200 caracteres), destinatario (tres opciones en `fieldset`), vivienda de más de 2 años (solo con Particular o Comunidad), validez en días (1 a 365) con la fecha resultante, y condiciones y notas (hasta 2000 caracteres) plegadas.
- CA-PR-18. «Particular» y «Comunidad» muestran la pregunta de la vivienda; «Empresa o profesional» la oculta.
- CA-PR-19. Cada línea tiene concepto, cantidad, unidad, precio, descuento y la casilla «Es material»; «No se instala» está bajo «Más opciones». Todos los campos tienen etiqueta visible.
- CA-PR-20. La cantidad, el precio y el descuento aceptan coma y punto, abren el teclado numérico en móvil, y rechazan con su mensaje: cantidad ≤ 0, precio negativo, descuento fuera de 0 a 100 y texto no numérico. El primer campo erróneo recibe `aria-invalid` y el foco.
- CA-PR-21. La SPA no calcula importes: los de línea y los totales son los que devuelve el servidor, atenuados con «Calculando…» mientras llega la respuesta (probado con un servidor que devuelve importes distintos de cantidad × precio).
- CA-PR-22. El concepto es un combobox con ARIA 1.2 que sugiere del catálogo («Punto de luz · 45,00 € / ud»); elegir una opción rellena unidad, precio y material y muestra «Del catálogo»; se anuncia el número de sugerencias; funciona con flechas, Intro y Escape.
- CA-PR-23. En móvil solo hay una línea desplegada a la vez; «Añadir línea» crea una desplegada con el foco en «Concepto».
- CA-PR-24. «Quitar» elimina la línea sin hoja, muestra «Línea «{concepto}» quitada» con «Deshacer» y lleva el foco a la línea siguiente o a «Añadir línea»; «Deshacer» la restaura en su sitio.
- CA-PR-25. «Subir» y «Bajar» reordenan las líneas sin arrastrar; el orden del editor es el del PDF.
- CA-PR-26. Cada línea con precio propuesto muestra su origen siempre visible, sin pulsar: «Del presupuesto P-…», «Del catálogo», «Mediana de {n} facturas, rango {min}–{max} €» (con «{k} excluidas…» si las hay), o «Precio puesto por ti».
- CA-PR-27. Una línea sin origen muestra `(!)` y «Sin precio: {n} muestras, faltan para proponerlo» (con 1 o 2) o «Sin precio: no hay datos de este trabajo» (con 0), importe «—» y «Poner precio», que lleva el foco al campo Precio.
- CA-PR-28. Si el usuario cambia un precio propuesto, el origen pasa a «Cambiado por ti. Antes: {origen anterior}».
- CA-PR-29. El origen del precio es parte del nombre accesible de la línea y solo es enlace cuando hay vista a la que ir; las facturas emitidas con Kapataz no lo son.
- CA-PR-30. Los totales muestran Base, una fila de IVA por tipo y Total (en `text-2xl`). Con dos tipos, dos filas con su base y el aviso «…se generarán 2 facturas…».
- CA-PR-31. Sin destinatario, los totales muestran «IVA pendiente», el aviso con «Completar» y «Total sin IVA»; no hay ninguna fila llamada «Total» con una cifra sin IVA.
- CA-PR-32. El tipo de IVA resultante se muestra como texto con «¿Por qué?»; no hay selector de tipo.
- CA-PR-33. Con material entre el 35 % y el 40 % aparece «El material es el {n} % de la base. Si pasa del 40 %, toda la obra irá al 21 %.»; por encima del 40 %, «…toda la obra va al 21 %.». El porcentaje es el del servidor.
- CA-PR-34. Tras cada guardado, la región `status` anuncia «Total {importe}» una sola vez; las filas de totales no son una región viva.
- CA-PR-35. «Guardar en el catálogo» aparece en una línea con concepto, unidad y precio que no es del catálogo, abre una hoja con los datos rellenos y, al guardar, la línea pasa a «En el catálogo». Si ya existe ese concepto, la hoja ofrece actualizar el precio, guardar aparte o volver.
- CA-PR-36. Con un 409 de edición aparece una banda `role="alert"` «Este presupuesto ha cambiado en otro sitio» con «Cargar lo último»; mientras tanto el editor es de solo lectura y no reintenta guardar.
- CA-PR-37. Tras «Cargar lo último», lo que el usuario había escrito sin guardar queda visible en «Lo que habías escrito» (campo y valor) hasta que pulsa «Ya lo he revisado»; el foco vuelve al título.
- CA-PR-38. Con un 409 `presupuesto-no-editable` se ve «Este presupuesto ya está enviado, así que no se puede editar» con «Crear versión nueva» y «Ver el presupuesto».
- CA-PR-39. No existe ninguna acción para eliminar un presupuesto ni un borrador de primera versión (el menú «Más» de un borrador solo ofrece «Duplicar»). En un borrador que es versión nueva de uno enviado, «Más» ofrece además «Descartar la versión nueva», que abre una hoja `danger` con el foco en «Volver»; confirmar la descarta, abre la ficha de la versión enviada, anuncia «Versión nueva descartada» y deja otra vez disponibles «Marcar aceptado» y «Marcar rechazado».
- CA-PR-40. «Duplicar» abre una hoja con el cliente preseleccionado (se puede cambiar) y «Crear copia»; crea un borrador con otro número que copia asunto, condiciones, líneas y días de validez, y copia destinatario y vivienda solo con el mismo cliente. Cada línea con precio cita el presupuesto de origen («Del presupuesto {número}») en lugar de copiar su origen anterior. Abre el editor con «Copia del presupuesto {número}…». El agente no tiene herramienta de duplicar.
- CA-PR-41. Con el 404 se ve «Este presupuesto no existe o ya no está disponible» con «Ir a Presupuestos».
- CA-PR-42. En solo lectura (RN-12) el editor no se abre: la ficha es de solo lectura y no hay «Duplicar» ni «Modificar».

**Vista previa y compartir**
- CA-PR-43. La vista previa de un borrador usa `PdfViewer` con el PDF del servidor y la marca «BORRADOR»; el de un enviado o posterior no la lleva. Se muestra la nota «Esta vista previa es una imagen del PDF…» y «Volver al presupuesto».
- CA-PR-44. «Descargar PDF» está siempre; «Compartir PDF» solo si `navigator.canShare({ files })` es verdadero. Hay un único botón primario: «Compartir» si existe, si no «Descargar».
- CA-PR-45. En un borrador completo, pulsar «Compartir PDF» o «Descargar PDF» abre la hoja «Pasar a «Enviado»» con las tres consecuencias, el resumen (cliente, total, validez), foco inicial en «Volver», Escape que cancela y foco devuelto al botón que la abrió. No se activa con Intro desde un campo.
- CA-PR-46. La hoja usa el estilo normal de hoja (sin candado ni botón fiscal) y su botón repite la acción: «Compartir PDF» o «Descargar PDF».
- CA-PR-47. Si el total no puede incluir IVA, la hoja dice «Total sin IVA»; en la demo añade «El PDF llevará la marca «Documento de demostración».»
- CA-PR-48. «Volver» o Escape no cambian nada: el presupuesto sigue en borrador.
- CA-PR-49. Al confirmar, el estado pasa a «Enviado» antes de abrir el menú de compartir (o de iniciar la descarga), el chip y la marca de la vista previa cambian, y se anuncia «Presupuesto marcado como enviado.»
- CA-PR-50. Si el usuario cierra el menú de compartir sin elegir (`AbortError`), el presupuesto sigue en «Enviado» y aparece la banda «El presupuesto ya está en «Enviado», pero no has compartido el PDF…» con «Compartir PDF»; no se muestra error.
- CA-PR-51. Si el navegador rechaza abrir el menú (`NotAllowedError`), aparece «Listo: el presupuesto está en «Enviado». Toca para compartir el PDF.» con «Compartir PDF»; no se muestra error.
- CA-PR-52. Si el envío falla (5xx o sin red), el presupuesto sigue en borrador, se ve «No se ha podido marcar como enviado. No se ha cambiado nada.» y el foco vuelve al botón que abrió la hoja.
- CA-PR-53. En un presupuesto enviado o posterior, compartir y descargar no abren hoja ni cambian el estado.
- CA-PR-54. Con un 422 `faltan-datos-para-enviar` (o la comprobación local) no se abre la hoja: se muestra «Falta esto para poder enviarlo» con una lista (un punto por dato) y «No se ha enviado nada.»
- CA-PR-55. Cada punto de la lista tiene «Completar» (≥ 44 px) que lleva al campo en el editor y le pone el foco; los campos afectados quedan con `aria-invalid`, icono y mensaje.
- CA-PR-56. Los puntos de la lista salen del código del campo (`lines`, `line_price`, `recipient_type`, `dwelling_over_two_years`, `issuer`; `customer` nunca falta); un código desconocido da «Falta un dato: revisa el presupuesto.» y nunca se pinta el `detail` del servidor.
- CA-PR-57. El panel se retira cuando se completa todo y no desaparece por tiempo.
- CA-PR-58. El archivo compartido o descargado se llama `{número}.pdf` (y `{número}-v{n}.pdf` desde la versión 2) y no incluye datos del cliente.
- CA-PR-59. En la demo, el PDF lleva siempre la marca «Documento de demostración», también el enviado.

**Estados, versiones, aceptar, rechazar**
- CA-PR-60. Los chips de estado del apartado 3.2 llevan icono y texto; Borrador tiene borde discontinuo; ninguno lleva candado.
- CA-PR-61. La ficha de un enviado o posterior es de solo lectura (sin campos editables) y muestra las acciones de su estado con un único botón primario.
- CA-PR-62. «Marcar aceptado» y «Marcar rechazado» abren hoja con el foco en «Volver»; al confirmar cambian el chip, anuncian el resultado y llevan el foco al título. No hay camino de vuelta desde esos estados.
- CA-PR-63. «Modificar» solo existe en «Enviado»; crea la versión siguiente en borrador con las mismas líneas, mantiene el número, abre el editor con «Versión {n}, en borrador…» y no cambia la versión enviada.
- CA-PR-64. Si ya existe una versión nueva en borrador, «Modificar» pasa a «Seguir con la versión {n}» y «Marcar aceptado» y «Marcar rechazado» están `aria-disabled` con el motivo asociado y un enlace «Ir a la versión nueva».
- CA-PR-65. Al enviar la versión 2, la 1 pasa a «Sustituida»; la 2 es la vigente.
- CA-PR-66. La sección «Versiones» lista las versiones de la más nueva a la más antigua con número, chip, fecha, total y «Vigente»; cada fila es un enlace de ≥ 56 px a esa versión. Con una sola versión está plegada.
- CA-PR-67. Una versión anterior se abre en solo lectura con «Estás viendo la versión {n}, que ha sido sustituida por la versión {m}» y enlace a la vigente; su PDF no lleva la marca BORRADOR.
- CA-PR-68. Rechazado y Caducado ofrecen «Duplicar» como acción primaria y no ofrecen «Modificar» ni «Marcar aceptado». Aceptado no muestra ningún botón de facturar hasta el Bloque 8.
- CA-PR-69. En solo lectura no hay «Marcar aceptado», «Marcar rechazado», «Modificar» ni «Duplicar», y sí «Ver PDF» y «Descargar PDF».

**Tarjeta de propuesta del agente**
- CA-PR-70. La tarjeta se pinta solo con la carga firmada del servidor (título, resumen, cliente, líneas, origen, totales, caducidad). Una prueba con un texto del modelo que contradiga la carga muestra la carga.
- CA-PR-71. La tarjeta pendiente tiene borde discontinuo, el texto «Se guarda como borrador: no se envía ni se emite nada.», las líneas con su origen, los totales y «Puedes confirmarla hasta las {hora}.», con «Confirmar» (48 px) y «Descartar» (44 px).
- CA-PR-72. Con cliente nuevo aparece el aviso «Cliente nuevo: «{nombre}» no está en tus clientes. Se creará al confirmar, solo con el nombre.»
- CA-PR-73. Una línea sin precio se muestra con importe «—», origen `(!)` y el pie «{n} línea(s) sin precio: la rellenarás al abrir el presupuesto.»; la propuesta se puede confirmar igualmente.
- CA-PR-74. Con más de 5 líneas se ven 5 y «Ver las {n} líneas» muestra el resto sin mover el foco.
- CA-PR-75. Al aparecer, la tarjeta no roba el foco y la región `status` dice «Hay una propuesta pendiente de confirmar.» una vez; es un `role="group"` con nombre «Propuesta: {título}».
- CA-PR-76. «Confirmar» crea el borrador sin hoja intermedia; mientras tanto está en `loading` («Creando…»), «Descartar» está deshabilitado con su motivo y no se puede enviar dos veces.
- CA-PR-77. Tras confirmar, la tarjeta pasa a «Presupuesto {número} creado como borrador» con borde continuo y el enlace «Abrir el presupuesto» a `/presupuestos/:id`; el foco va a ese enlace y se anuncia el resultado.
- CA-PR-78. «Descartar» no abre hoja; la tarjeta pasa a «Propuesta descartada. No se ha guardado nada.», sin botones, y el foco va a su título.
- CA-PR-79. Con la propuesta caducada (por la hora, o por una respuesta del servidor) la tarjeta pasa sola a «Esta propuesta ha caducado…» sin botones; no hay cuenta atrás visible ni anunciada.
- CA-PR-80. Un 409 deja la tarjeta en «Esta propuesta ya no está al día…» sin botones y sin enseñar el motivo concreto.
- CA-PR-81. Un 429 deja la tarjeta pendiente con «Espera {n} segundos…» y «Confirmar» deshabilitado con motivo hasta que pase `Retry-After`.
- CA-PR-82. Un error de red o 5xx deja la tarjeta pendiente con «No se ha podido crear el presupuesto. No se ha guardado nada.» y «Volver a intentarlo»; repetirlo tras una respuesta perdida no crea un segundo presupuesto y deja la tarjeta en «Creado».
- CA-PR-83. Al recargar, cada tarjeta se restaura desde el servidor por su identificador: «Comprobando la propuesta…» y luego su estado real (pendiente, creada, descartada, caducada). `sessionStorage` guarda solo el identificador, nunca la carga ni el estado.
- CA-PR-84. Si la comprobación tras recargar falla, se ve «No se puede comprobar esta propuesta ahora.» con «Volver a intentarlo»; si la propuesta ya no existe, «Esta propuesta ya no está disponible.» sin botones.
- CA-PR-85. Con la IA agotada, una tarjeta pendiente se puede confirmar o descartar.
- CA-PR-86. Ni el título, ni las líneas ni los avisos de la tarjeta interpretan HTML (un `<b>` en el nombre del cliente se muestra como texto).

**Catálogo**
- CA-PR-87. `/catalogo` muestra «Activos» y «Archivados» (grupo con `aria-pressed`), búsqueda y la lista ordenada alfabéticamente con concepto, «{precio} por {unidad}», la etiqueta «Material» con icono, y «Editar» y «Archivar» (44 px) siempre visibles.
- CA-PR-88. El alta y la edición piden concepto, unidad y precio de referencia sin IVA (obligatorios) y «Es material»; un nombre repetido de un concepto activo da «Ya tienes un concepto con este nombre…».
- CA-PR-89. Cerrar la hoja con datos escritos pide «Hay cambios sin guardar» con «Seguir aquí» y «Descartar cambios».
- CA-PR-90. «Archivar» no borra: muestra «Concepto «{nombre}» archivado.» con «Deshacer»; el concepto deja de salir en las sugerencias del editor y no aparece en «Activos»; «Restaurar» lo devuelve. No existe «Eliminar».
- CA-PR-91. Con el catálogo vacío se ve «Tu catálogo está vacío», su explicación y «Añadir concepto».
- CA-PR-92. «Sugerencias de tu histórico» es un desplegable que solo existe si hay sugerencias; cada una muestra concepto, precio, unidad, «Mediana de {n} facturas, rango… , {k} excluidas» y los botones «Añadir» y «Descartar».
- CA-PR-93. Una sugerencia solo entra en el catálogo con «Añadir»; ninguna acción añade conceptos sin pulsarla, y no hay «Añadir todas». Un precio del catálogo no cambia por sí solo al llegar más facturas.
- CA-PR-94. Solo se sugieren conceptos con 3 o más muestras y que no estén ya en el catálogo; «Descartar» la oculta de forma permanente en la cuenta, sin hoja.
- CA-PR-95. Tras «Añadir», se anuncia ««{nombre}» añadido al catálogo.» y el foco va a «Editar» de ese concepto; si era la última sugerencia, al título del catálogo.
- CA-PR-96. En solo lectura no hay «Añadir concepto», «Editar», «Archivar» ni «Añadir» de las sugerencias.

**PDF**
- CA-PR-97. El PDF es A4 vertical con texto real seleccionable, fuentes Inter y Poppins incrustadas, y título («Presupuesto {número}») e idioma `es-ES` en los metadatos.
- CA-PR-98. La cabecera lleva el logotipo (hasta 45 × 18 mm, sin deformarlo) o, sin él, el nombre del profesional en Poppins; a la derecha, «PRESUPUESTO», el número en Inter, la fecha y «Válido hasta»; desde la versión 2, «Versión {n}».
- CA-PR-99. Los bloques «De» y «Para» muestran los datos del profesional y del cliente, y no pintan marcadores vacíos («—») para datos que no existen. El asunto aparece solo si existe.
- CA-PR-100. La tabla repite su cabecera en cada página, no parte una línea entre páginas, alinea cantidad, precio e importe a la derecha, y la columna «Dto.» solo existe si alguna línea tiene descuento. Ningún texto se recorta.
- CA-PR-101. Los totales muestran Base imponible, una fila de IVA por tipo con su base y Total en Inter 700 14 pt; con dos tipos, dos filas de IVA y la nota de las líneas al 21 %. El bloque de totales nunca queda solo en una página.
- CA-PR-102. Los importes del PDF son idénticos a los de la ficha y a los de la vista previa, con el mismo formato (`1234,50 €` y `12.345,50 €`); el PDF no calcula nada propio.
- CA-PR-103. El PDF nunca contiene el origen del precio, la marca de material ni «No se instala».
- CA-PR-104. Un borrador lleva «BORRADOR» en diagonal a 45° sobre cada página, sin tapar el texto (el texto se lee con ≥ 4,5:1 sobre la marca); un enviado o posterior no la lleva.
- CA-PR-105. En la demo, cada página lleva la marca «Documento de demostración» en diagonal y la banda del pie, en borrador y en enviado, sin cruzarse con «BORRADOR». Fuera de la demo no existe.
- CA-PR-106. El pie de cada página lleva profesional, NIF, número (y versión) y «Página {i} de {n}».
- CA-PR-107. Con muchas líneas el documento se reparte en páginas sin perder cabecera ni pie; con un concepto muy largo la celda se parte en varias líneas.
- CA-PR-108. El dibujo del PDF reutiliza el mismo bastidor para la factura: la prueba del renderizador cubre el rótulo, la tinta del filete y los bloques variables sin duplicar código (sin pruebas de factura hasta el Bloque 8).

**Accesibilidad y móvil**
- CA-PR-109. Ningún elemento interactivo de las pantallas de este bloque mide menos de 44 × 44 px a 360 px de ancho (prueba de estilos o de Playwright), salvo texto en línea; los primarios miden 48 px.
- CA-PR-110. Todos los controles nuevos muestran el anillo de foco de §Diseño y el foco no queda bajo la barra anclada (2.4.11); tras quitar una línea, descartar una versión o cerrar una hoja, el foco pasa a un elemento visible.
- CA-PR-111. Las hojas (`ConfirmSheet` y las del catálogo) atrapan el foco, se cierran con Escape y devuelven el foco al elemento que las abrió.
- CA-PR-112. Ninguna acción exige arrastrar, deslizar ni pulsar sin soltar; reordenar líneas tiene «Subir» y «Bajar».
- CA-PR-113. Cada pantalla tiene un único `h1`; en la ficha, en portátil, las líneas son una `<table>` con `<caption>` oculto y `<th scope="col">`; en móvil, y en el editor a cualquier ancho, son tarjetas con las etiquetas visibles.
- CA-PR-114. Ningún estado depende solo del color: chip con icono y texto; borrador con borde discontinuo; «sin precio» con `(!)` y texto; error con icono y mensaje enlazado por `aria-describedby`.
- CA-PR-115. Con `prefers-reduced-motion: reduce` no hay `animate-*` ni transiciones activas en estas pantallas (esqueletos y spinners fijos, hojas sin deslizamiento, chevron sin giro).
- CA-PR-116. A 320 px de ancho y zoom 200 % no hay desplazamiento horizontal con un concepto, un asunto y un nombre de cliente largos sin espacios.
- CA-PR-117. Con el teclado en pantalla abierto (altura útil < 420 px) la barra inferior deja de estar fija y no tapa el campo enfocado.
- CA-PR-118. Los pares de color usados son los de los apartados 11.3 y los de `docs/02`; la prueba de tokens los cubre en claro y oscuro y no se introducen colores nuevos.
- CA-PR-119. axe-core no da infracciones en listado, editor (con un presupuesto completo y con otro con avisos), vista previa, hoja de envío, tarjeta del chat y catálogo.
- CA-PR-120. Todo el bloque, salvo la tarjeta del chat y la propuesta, funciona con la API de Claude caída (RNF-08).
- CA-PR-121. La tarjeta pendiente enseña el asunto, si lo hay, y «Es material» en las líneas de material, también en las plegadas.
- CA-PR-122. Sin «Mis datos» no se envía (422 con `issuer`, §6.3) y el panel lleva a rellenarlos y a volver a la vista previa.

## 15. Decisiones de Borja (10/12/2026)

Las cinco decisiones abiertas se resolvieron con la recomendación de este documento. No queda ninguna abierta. D3 sustituye a lo que dibuja el boceto de `docs/02` §Diseño (selector 10 % / 21 %).

- **D1. Fecha del presupuesto.** Lleva la fecha del día en que pasa a «Enviado», y la validez cuenta desde ahí. En la vista previa del borrador se muestra la fecha de hoy como provisional. Afecta al dominio (`arquitecto-python`) y al texto de la hoja de enviar.
- **D2. Menú de compartir cancelado.** El presupuesto se queda en «Enviado» y se avisa (apartado 6.4); no se revierte a borrador, porque la app no puede saber si el cliente lo recibió y revertir contradiría RF-PR-04. Quien quiera retocarlo crea una versión nueva.
- **D3. Tipo de IVA.** Es el resultado de la regla (RN-F-13), con «¿Por qué?», y no un selector. Si hiciera falta, se podría añadir solo la opción de forzar el 21 %, nunca la contraria.
- **D4. Versión nueva sin enviar.** Mientras exista, la versión enviada no se puede aceptar ni rechazar: hay que enviar o descartar la nueva (apartado 5.9). Afecta a la máquina de estados (`arquitecto-python`).
- **D5. Línea sin precio.** Impide enviar (`line_price` en el 422 `faltan-datos-para-enviar`). Un precio 0 puesto a propósito sí se admite. Es una regla nueva de producto.
- **Borrado (fase 1, P3).** En la v1 no se elimina ningún presupuesto, tampoco un borrador: el número se asigna al crearlo y no se reutiliza. Solo se puede descartar una versión nueva sin enviar.
