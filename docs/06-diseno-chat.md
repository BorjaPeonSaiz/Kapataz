# Diseño del chat con el agente (Bloque 6, fase 2.2)

> Responsable: `ui-ux`. Implementa `arquitecto-vue`; comprueba `qa-testing`. Amplía §Diseño de [`02-arquitectura.md`](./02-arquitectura.md), que sigue mandando en paleta, tipografía, componentes y accesibilidad general, y sigue la forma de [`05-diseno-importacion.md`](./05-diseno-importacion.md). Requisitos: RF-CO-01 a RF-CO-07, RF-UC-01 y RF-UC-02, RNF-04, RNF-08, RNF-10. Fuera de alcance: tarjeta de confirmación de `PendingAction` (Bloque 7), voz, listado de conversaciones, pantalla de consumo (Bloque 10).

## 1. Decisiones que conviene conocer

1. **Una sola pantalla, la actual.** El chat sigue siendo `/` con la columna de `max-w-chat`. No hay panel lateral en el portátil: «Cómo lo he calculado» es un desplegable bajo cada respuesta, en móvil y en portátil. Es la única diferencia con el boceto de §Diseño (que lo ponía a la derecha): un panel lateral por respuesta obliga a decidir cuál mostrar, rompe el orden de lectura y no aporta nada con una columna de 720 px.
2. **Lo primero que se ve es lo que está haciendo.** En cuanto se envía, aparecen los tres puntos; con el primer evento `tool`, una frase («Consultando tus facturas…»). Esa frase es la primera respuesta visible de RNF-04. No se retrasa ni se agrupa: se pinta al llegar.
3. **El texto que se está escribiendo no se anuncia token a token.** Se mantiene el patrón actual: el texto en curso va con `aria-hidden` y el mensaje completo se añade al `role="log"` una sola vez.
4. **Las fuentes solo enlazan si hay a dónde ir.** Los documentos del histórico son enlaces; facturas emitidas, presupuestos y clientes son texto plano con su icono, sin subrayado, sin color de enlace, sin flecha y sin cursor de enlace (Borja, 08/12/2026). Así no parecen enlaces rotos.
5. **El panel «Cómo lo he calculado» solo existe en vivo.** Se construye con lo que llega durante el turno. Al recargar la pestaña no hay panel (Borja, 08/12/2026): las respuestas antiguas muestran en su lugar una nota breve, sin botón (apartado 8).
6. **Empezar de cero es un botón visible, sin hoja, con «Deshacer».** No tiene consecuencias fiscales ni borra nada del servidor (las conversaciones se guardan 90 días). Una hoja de confirmación frenaría a quien trabaja con las manos ocupadas; «Deshacer» recupera lo que había.
7. **El aviso al 80 % no tapa nada y se cierra.** Es una banda discreta sobre el campo de escribir, una vez por periodo, que se cierra. No hay barra de consumo en el chat (es del Bloque 10).
8. **Limite alcanzado no es un error.** Se dibuja como aviso (`warning`), no como fallo (`danger`), deshabilita el campo con su motivo y ofrece seguir con lo demás.
9. **Un fallo temporal no bloquea el campo para siempre.** Hoy `ChatView` deshabilita el campo cuando el asistente «no está disponible» y no hay forma de volver a enviar sin recargar. Aquí solo se deshabilita por límite alcanzado o suscripción terminada (RN-12); en un fallo temporal el campo sigue activo y el mensaje sin respuesta lleva «Volver a intentarlo». Es la otra diferencia con el boceto de §Diseño (que deshabilitaba el campo también si Claude no responde); ver duda D2.
10. **Textos por código, no por lo que escribe el servidor.** Como en la importación (05, decisión 7), la SPA decide el texto por el código del evento. El `detail` del servidor solo se usa si llega un código desconocido.

## 2. Qué necesita cada pieza del servidor

No se fija la forma del JSON; esto es la información que hace falta. `backend-fastapi` la define y `arquitecto-vue` la adapta en `sse.ts`.

| Pieza | Información necesaria | Cuándo |
|---|---|---|
| Identificar la conversación | `conversation_id` (ya existe) | Primer evento del turno |
| «Consultando…» | Nombre de la herramienta (ya existe en `tool`) | Al empezar a ejecutarla, sin esperar a su resultado |
| Panel «Cómo lo he calculado» | Por cada herramienta usada: nombre, parámetros ya resueltos para mostrar (fechas ISO, enumeraciones por código, cliente con su **nombre** ya restituido y su id, textos de búsqueda tal como los escribió el usuario), número de resultados (`row_count`) y si falló | Al terminar de ejecutar cada herramienta (puede ser un segundo evento por herramienta) |
| Fuentes | Lista ordenada y sin repetir de entidades citadas. Por cada una: clase (`documento del histórico`, `factura emitida`, `presupuesto`, `cliente`), id, tipo de documento (factura o presupuesto), número, fecha, nombre del cliente, estado del presupuesto (para marcar borradores) y, de los documentos, si es importado. Marca de «hay más de las que se envían» | Al final del turno, antes de `done` |
| Propuesta (Bloque 7) | Evento `proposal` con la carga firmada, la misma que devuelve `GET /api/pending-actions/{id}` (`docs/07`, apartado 8). Sustituye al segundo evento de la herramienta | Al crearse la propuesta |
| Aviso al 80 % | Porcentaje de uso del periodo (entero), fecha de renovación (`period_end`). La unidad es el uso ponderado (ADR-028): no se muestran consultas ni tokens | En cada turno, antes de `done` |
| Error | **Código** que distinga: límite alcanzado, asistente no disponible, otro. Con el límite, la fecha de renovación | Evento `error` |
| Fin | `done` (ya existe) | Final |

Los textos de búsqueda (nombre, concepto, descripción) solo llegan en vivo para el panel; no se guardan en la traza (`tools.py`) y la SPA tampoco los persiste (apartado 8).

## 3. Estados del turno

```
reposo --enviar--> enviando --conversation/tool--> consultando --token--> escribiendo --done--> terminado
                       |                              |                       |
                       +---token (sin herramientas)---+------------------>----+
                       +--error antes de nada--> sin respuesta (reintentar) | límite (campo en pausa)
                                              escribiendo/consultando --error o corte--> respuesta cortada
```

| Estado | Qué se ve | Anuncio (región `status`, única) | Controles |
|---|---|---|---|
| **Reposo** | Conversación o estado vacío | — | Campo y «Enviar» activos |
| **Enviando** (desde el envío hasta el primer evento) | Mensaje del usuario ya en la lista. Burbuja del asistente con los tres puntos (`typing`) | «El asistente está respondiendo» (una vez) | «Parar» en el sitio de «Enviar» (`docs/11` §13.1); campo activo pero el envío está bloqueado; «Nueva conversación» desactivado |
| **Consultando** (uno o más `tool` y aún sin texto) | Misma burbuja, sin puntos: icono de actividad y la frase de la herramienta actual, p. ej. «Consultando tus facturas…». Si llega otra herramienta, la frase se sustituye (sin lista de pasos en vivo) | La frase de la **primera** herramienta del turno, una vez. Las siguientes no se anuncian | Igual |
| **Escribiendo** (tokens) | La frase desaparece y el texto va apareciendo en la burbuja (`aria-hidden`, patrón actual). Sin cursor parpadeante | Nada | Igual |
| **Terminado** (`done`) | El texto pasa al `role="log"` como mensaje completo, con sus fuentes y el botón «Cómo lo he calculado» si hubo herramientas. Foco en el campo | El log lee el mensaje una vez | Todo activo |
| **Lento** (10 s sin ningún evento nuevo) | Bajo la burbuja, en texto atenuado: «Está tardando más de lo normal. Sigue trabajando en ello.» Desaparece al llegar el siguiente evento | Esa frase, una vez | Igual |
| **Sin respuesta** (error o corte antes de cualquier texto) | El mensaje del usuario queda, con una línea bajo él: motivo y «Volver a intentarlo». Aviso encima del campo (apartado 5) | El aviso, por su `role` | Campo activo; «Volver a intentarlo» reenvía el mismo texto sin duplicar la burbuja |
| **Respuesta cortada** (error o corte con texto ya recibido) | Burbuja con borde `danger` (ya existe: `failed`) con el texto recibido y «No se ha podido terminar la respuesta. Puedes volver a enviar el mensaje.» más «Volver a intentarlo». Sin fuentes ni panel | Aviso | Igual |
| **Parada** (el usuario pulsa «Parar») | Burbuja con el texto recibido, si lo hay, y «Respuesta interrumpida». Sin fuentes ni panel | El mensaje entra en el log | Todo activo |
| **Límite alcanzado** | Aviso `warning` fijo sobre el campo; campo y «Enviar» deshabilitados, con el motivo asociado. El texto escrito se conserva en el campo | El aviso (`role="status"`) | «Ir a Documentos»; «Nueva conversación» sigue activo |

Reglas:

- Una **herramienta que falla** (p. ej. el cliente ya no existe) no es un error de pantalla: el asistente lo explica en su respuesta. En el panel, ese paso dice «No se ha podido consultar».
- **Dos envíos a la vez no existen**: mientras hay turno en curso, «Parar» ocupa el sitio de «Enviar» e Intro no envía. El texto que el usuario siga escribiendo se conserva.
- **Foco**: tras enviar, el foco se queda (o vuelve) al campo; el botón «Enviar» pasa a `loading` y no debe retener el foco. Al terminar el turno, el foco sigue en el campo. Los avisos y los botones nuevos no roban el foco; «Volver a intentarlo» lo devuelve al campo al pulsarse.
- **Desplazamiento** (apartado 9): se sigue el final solo si el usuario estaba abajo.
- **Cierre de sesión (401)** vacía la conversación guardada (apartado 8).

## 4. Textos de «Consultando…» y nombres llanos del catálogo

La SPA nunca muestra el nombre técnico de una herramienta. Si llega uno que no conoce, usa el texto de reserva.

| Herramienta (`ToolName`) | Texto en vivo | Nombre en el panel |
|---|---|---|
| `buscar_clientes` | Buscando en tus clientes… | Búsqueda de clientes |
| `total_facturado` | Consultando tus facturas… | Total facturado |
| `ranking_clientes` | Consultando tus clientes… | Clientes que más han facturado |
| `precio_habitual` | Consultando tus precios… | Precio habitual |
| `listar_facturas` | Consultando tus facturas… | Lista de facturas |
| `listar_presupuestos` | Consultando tus presupuestos… | Lista de presupuestos |
| `pendientes_de_cobro` | Consultando lo que te deben… | Pendiente de cobro |
| `buscar_trabajos_similares` | Buscando trabajos parecidos… | Trabajos parecidos |
| `proponer_*` (4, Bloque 7) | Preparando una propuesta… | (sin panel en este bloque) |
| Desconocida | Consultando tus datos… | Consulta |

Los dos «Consultando tus facturas…» son iguales a propósito: el usuario no distingue entre total y lista.

## 5. Avisos del chat: error, límite y uso

Un solo hueco sobre el campo («zona de avisos»), con un aviso a la vez. Prioridad si coinciden: suscripción terminada, límite alcanzado, fallo, uso al 80 %. Los avisos usan `BaseAlert` (sin icono propio nuevo).

| Aviso | Tono y `role` | Título | Cuerpo | Acciones | ¿Se cierra? |
|---|---|---|---|---|---|
| Asistente no disponible (`unavailable`, error del servidor) | `warning`, `status` | El asistente no está disponible ahora mismo | Todo lo demás funciona con normalidad. | «Volver a intentarlo» | Sí; al enviar de nuevo se retira |
| Sin conexión | `warning`, `status` | No hay conexión | No se ha enviado nada. Inténtalo cuando vuelva. | «Volver a intentarlo» | Se retira al enviar |
| Otro fallo (4xx inesperado) | `danger`, `alert` | Algo ha ido mal por nuestra parte | Inténtalo de nuevo; si sigue igual, escríbenos. | «Volver a intentarlo» | Se retira al enviar |
| Suscripción terminada (RN-12) | `warning`, `status` | Tu suscripción ha terminado | Puedes ver tus documentos, pero no usar el asistente. | — | No; campo deshabilitado |
| **Límite alcanzado** (RF-UC-02) | `warning`, `status` | Has llegado al límite de IA de este mes | El asistente está en pausa hasta el {fecha}. Tus facturas, presupuestos y documentos siguen funcionando. Si no hay fecha: «hasta que se renueve». | «Ir a Documentos» (secundario, enlace a `/documentos`) | No; campo deshabilitado |
| **Aviso de uso al 80 %** (RF-UC-01) | `info`, `status` | Has usado el {porcentaje} % de tu IA de este mes | Se renueva el {fecha}. Si se agota, el asistente se pausa; lo demás sigue funcionando. | Cerrar (icono «X» de 44 px, `aria-label` «Cerrar el aviso de uso») | Sí |

### 5.1 Aviso de uso al 80 %

- **Cuándo aparece.** Al terminar un turno (`done`) cuyo evento de uso trae un porcentaje ≥ 80 y < 100. No hay consulta de consumo al abrir la pantalla (esa llega con el Bloque 10): tras recargar, el aviso vuelve a aparecer después de la primera respuesta, salvo que ya se haya cerrado.
- **Dónde.** En la zona de avisos, justo sobre el campo, ocupando el ancho de la columna. No se pone en la cabecera ni dentro del log, para no moverse al hacer scroll ni anunciarse con cada mensaje.
- **Cierre.** Se puede cerrar. Lo cerrado se recuerda por periodo (`localStorage`, clave con el `period_end`; sin datos personales): no reaparece hasta el periodo siguiente. Al llegar al 100 % el aviso se sustituye por el de límite alcanzado.
- **Porcentaje.** Se redondea hacia abajo y se muestra tal cual lo da el servidor; la SPA no calcula nada.
- **Anuncio.** `role="status"` una vez. No interrumpe la lectura del mensaje recién llegado (es educado y se encola).
- Sin barra de progreso: eso es de la pantalla de consumo del Bloque 10 (el componente «Barra de consumo de IA» de §Diseño).

## 6. Conversación continua y «Nueva conversación»

- La conversación en curso se mantiene entre mensajes (se envía `conversation_id` con cada turno) y al recargar la pestaña. La lista de conversaciones es una pantalla aparte (`/conversaciones`, Bloque 10; `docs/11` §13.1).
- **Cabecera:** `h1` «Asistente» a la izquierda; a la derecha, «Conversaciones» y «Nueva conversación», `ghost` de 44 px («Cerrar sesión» pasó al menú en el Bloque 10, `docs/11` §3). Debajo de 640 px, «Nueva conversación» se acorta a icono + «Nueva» (el nombre accesible sigue siendo «Nueva conversación», que contiene el texto visible, WCAG 2.5.3). No se muestra si la conversación está vacía.
- **Qué hace al pulsarlo.** Guarda en memoria la conversación actual, la vacía de la pantalla y de `sessionStorage`, olvida el `conversation_id` y devuelve el foco al campo. Aparece una banda `info` (`role="status"`) arriba de la lista: «Conversación nueva. La anterior ya no se muestra.» con «Deshacer». «Deshacer» restaura mensajes e id y retira la banda. La banda se queda hasta que el usuario envía un mensaje o recarga; el foco no se mueve a ella.
- **Durante un turno** el botón está deshabilitado con motivo accesible («Espera a que el asistente termine»), como pide §Diseño para los deshabilitados (`aria-disabled` y texto asociado, no solo `disabled`).
- **Con el límite alcanzado o un fallo** sigue activo.
- **Estado vacío:** el texto actual («Escribe lo que necesitas. Por ejemplo: «¿Cuánto me debe Ana Gil?»»). Sin sugerencias nuevas.
- **Conversación que ya no existe** (404 `conversacion-no-encontrada`, p. ej. pasados los 90 días): se retira lo guardado, se muestra el aviso `info` «La conversación anterior ya no está disponible. Empezamos una nueva.» y el texto que el usuario acababa de enviar se devuelve al campo para que no lo pierda.

## 7. Fuentes de la respuesta (RF-CO-03)

Bajo el texto de cada respuesta que citó entidades; si no citó ninguna (una pregunta aclaratoria o una respuesta sin datos), no hay bloque ni encabezado.

```
+--------------------------------------------+
| Tienes 3 facturas sin cobrar: ...          |
|                                            |
| Fuentes                                    |
|  [candado] Factura F-2026-0011             |
|            Marta López · 04/03/2026      > |   <- enlace a /facturas/:id
|  [archivo] Factura 2025-014                |
|            Reformas López · 14/03/2025     |
|            (Del histórico)               > |   <- enlace a /documentos/:id
|  [persona] Cliente: Reformas López         |
|                                            |
| [Cómo lo he calculado  v]                  |
+--------------------------------------------+
```

- Contenedor: `<section aria-label>` con `h3` visual «Fuentes» (`text-sm`, `text-muted`) y `<ul>` sin viñetas.
- **Fila con enlace (documento del histórico, factura emitida y presupuesto).** `router-link` a `/documentos/:id`, `/facturas/:id` o `/presupuestos/:id`; toda la fila es el objetivo (≥ 44 px), texto `text-primary` con subrayado y chevron al final. El documento del histórico lleva además `BaseBadge tone="neutral"` «Del histórico» (decisión 3 de 05), y un presupuesto en borrador, `BaseBadge tone="draft"` «Borrador» (borde discontinuo, se entiende sin leer). Nombre accesible: «Factura 2025-014, Reformas López, 14/03/2025, Del histórico»; con la insignia «Borrador», también la dice. Enfocar y pasar el puntero cambia el subrayado y el color de fondo (`surface-alt`) y muestra el anillo de foco. La factura y el presupuesto enlazan desde la fase 2.8a del Bloque 8 (`docs/08` §12.2, CA-FA-54); hasta entonces no tenían pantalla y eran texto.
- **Compra** (Bloque 9b, RF-CM-03, RF-CM-04): enlaza a `/documentos/:id`, con «Factura», «Albarán» o «Presupuesto o tarifa» y su número, «{proveedor} · {fecha}» debajo y la insignia «Compra» de `docs/10` §4 (`tone="progress"`, carrito), nunca «Del histórico». Nombre accesible: «Albarán ALB-77, Suministros Pérez, 20/05/2026, Compra».
- **Fila sin enlace (cliente y proveedor).** `<li>` con texto en `text-text`, sin subrayado, sin chevron, sin cambio al pasar el puntero ni al tocar, sin `tabindex`. Icono pequeño (`text-muted`, `aria-hidden`), como en las filas con enlace: candado para factura emitida con Kapataz (coherente con 05: el candado es de la factura emitida), documento para presupuesto y documento del histórico, persona para cliente.
- **Etiquetas:** «Factura {número}», «Presupuesto {número}», «Cliente: {nombre}», «Proveedor: {nombre}»; segunda línea «{cliente} · {fecha}». Fecha `dd/mm/aaaa` con el módulo de formato (`lib/format`). Textos largos se parten en 2 líneas (`break-words`); nunca se recortan con puntos suspensivos.
- **Límite visual:** se muestran 5. Si hay más, botón secundario de 44 px «Ver las {n} fuentes» (`aria-expanded`) que muestra el resto sin mover el foco. Si el servidor dice que ni siquiera envió todas: línea `text-muted` «Hay más documentos de los que se muestran aquí.»
- **Orden:** el del servidor (aparición en el turno). Sin números `[1]` en el texto de la respuesta en este bloque: el modelo no escribe citas; el bloque «Fuentes» es la cita.
- **Nunca** se pinta una fuente en un mensaje cortado ni en uno anterior a la recarga de la pestaña que no las guardó (ver 8).

## 8. Panel «Cómo lo he calculado» (RF-CO-07)

Solo bajo respuestas con al menos una herramienta de consulta usada en este turno y en esta carga de la página.

- **Botón** `ghost`/secundario de 44 px, texto «Cómo lo he calculado», chevron que gira 180° al abrir (sin transición con `prefers-reduced-motion`), `aria-expanded`, `aria-controls`. Plegado por defecto. El texto del botón no cambia al abrir.
- **Contenido plegado:** no se renderiza (el lector de pantalla no lo recorre).
- **Contenido abierto**, bajo el botón, en una caja `surface-alt` con borde `border`, radio `md`:
  1. Línea de contexto: «Esto es lo que ha consultado el asistente. Las cifras las calcula Kapataz con tus datos; la IA solo las explica.» (RF-CO-02).
  2. Lista ordenada `<ol>` de pasos, uno por herramienta, en el orden de uso. Cada paso: nombre llano en negrita y, debajo, una lista de definiciones (`<dl>`) con los parámetros, y al final el resultado: «3 resultados», «1 resultado» o «Sin resultados». Si la herramienta falló: «No se ha podido consultar.»
  3. Ejemplo: **Total facturado** · cliente: Reformas López · periodo: 1 ene – 31 mar 2026 · «12 resultados».
- Si el mismo paso se repite con los mismos parámetros, se muestra una vez.
- En móvil, el `<dl>` se apila (etiqueta encima, valor debajo); desde 640 px, etiqueta y valor en dos columnas.
- **Recarga:** el panel no se reconstruye (la tabla de equivalencias no se guarda, ADR-030). En las respuestas restauradas que tuvieron panel no hay botón; en su lugar, una nota `text-muted` de `text-sm`: «Cómo lo calculé solo se ve mientras no recargues la página.» (una vez por respuesta; no se pone en las que no usaron herramientas). Necesita un indicador `hadDetail` guardado con el mensaje. En una conversación reabierta desde «Conversaciones» tampoco están las fuentes, y la nota es otra (`chat.calc.reopened`).
- **Respuestas con importes:** las cifras del texto ya vienen del servidor (marcadores sustituidos). El panel no repite resultados, solo cómo se obtuvieron.

### 8.1 Cómo se muestra cada tipo de parámetro

| Parámetro (herramientas) | Etiqueta | Valor |
|---|---|---|
| `cliente_id` (total_facturado, listar_facturas, listar_presupuestos, pendientes_de_cobro) | cliente | El **nombre** del cliente. Nunca `c1` ni un id. Si no hay nombre disponible: «un cliente». Ausente: no se muestra la fila (en `total_facturado` y `pendientes_de_cobro`, «todos los clientes») |
| `proveedor_id` (total_comprado, precio_de_coste) | proveedor | Como el cliente: su **nombre**, nunca `v1`; sin nombre, «un proveedor». Ausente: «todos los proveedores» |
| `desde`, `hasta` | periodo | `1 ene – 31 mar 2026`. Mismo año: el año una sola vez, al final. Distinto año: `15 nov 2025 – 31 mar 2026`. Solo `desde`: «desde el 1 ene 2026». Solo `hasta`: «hasta el 31 mar 2026». Ninguno: «todo el histórico». Meses abreviados con `Intl` es-ES; sin reglas especiales para meses o trimestres enteros |
| `agrupar_por` | agrupado por | mes · trimestre · año · cliente · proveedor (`anio` se muestra «año») |
| `limite` | cuántos | Ranking: «los {n} primeros». Listados: «hasta {n}» |
| `origen` | de dónde | `emitidas` → «emitidas con Kapataz»; `historico` → «importadas de tu histórico». Ausente: «todas» |
| `estado` (presupuestos) | estado | `pendientes_de_respuesta` → «pendientes de respuesta»; `aceptados` → «aceptados»; `rechazados` → «rechazados»; `borradores` → «borradores» |
| `solo_vencidas` | solo | «las vencidas» si es verdadero; falso o ausente: no se muestra |
| `texto` (buscar_clientes, buscar_proveedores) | nombre buscado | Texto entre comillas angulares: «Reformas Lóp». Sin recortar; 2 líneas con `break-words` |
| `concepto` (precio_habitual, precio_de_coste) | trabajo o material | Texto entre comillas angulares |
| `descripcion` (trabajos parecidos) | trabajo buscado | Texto entre comillas angulares |
| Importes (herramientas de escritura, Bloque 7) | según la etiqueta del campo | Con el módulo de formato (`Intl` es-ES, `tabular-nums`, sufijo « €», millares a partir de cinco cifras como en 05); la SPA no calcula ni redondea |

Normas comunes: los valores de texto libre se pintan como texto (nunca HTML); si llega un parámetro que no está en esta tabla se omite (no se pinta su nombre técnico). Las fechas llegan ISO y se formatean con el módulo de formato.

## 9. Estructura visual, móvil y portátil

```
+--------------------------------------+   360 px
| Asistente        [+ Nueva] [Salir]   |   h1 + ghost 44 px
+--------------------------------------+
| (banda: Conversación nueva. [Deshacer])|  solo tras «Nueva conversación»
|                                      |
|            +----------------------+  |
|            | ¿Cuánto facturé a    |  |   usuario: surface-alt, derecha
|            | Reformas López?      |  |
|            +----------------------+  |
| +----------------------------------+ |
| | (rueda) Consultando tus facturas…| |   asistente en curso
| +----------------------------------+ |
|                              [v Ir al final] |  solo si no estás abajo
+--------------------------------------+
| (!) Has usado el 83 % de tu IA   [X] |   zona de avisos (uno a la vez)
|     Se renueva el 1 de enero. ...    |
+--------------------------------------+
| Tu mensaje                  [Enviar] |
+--------------------------------------+
```

- **Burbujas.** Se reutiliza `ChatBubble`. El asistente con actividad sustituye a los puntos: icono (rueda con `animate-spin`, que con `motion-reduce` pasa a un icono fijo de reloj de arena) y la frase en `text-muted`; el contenedor sigue siendo la burbuja del asistente (`surface`, borde `border`, `shadow-1`). Ancho máximo 85 %.
- **Bajo la respuesta:** texto → fuentes → botón del panel, separados por 12 px (`gap-3`), dentro de la misma burbuja (el panel abierto crece dentro de ella). Las fuentes y el panel no están en burbujas del usuario ni en las cortadas.
- **Móvil (< 640 px):** columna completa con 16 px de margen; fuentes y panel a ancho de burbuja; la zona de avisos ocupa el ancho; el campo respeta el área segura. A 320 px y zoom 200 % no hay desplazamiento horizontal: los textos largos se parten.
- **Portátil (≥ 1024 px):** columna `max-w-chat` centrada; el mismo diseño; los pasos del panel con etiqueta y valor en dos columnas. «Enviar» con Intro; salto de línea con Mayús+Intro (si el campo pasa a multilínea, decisión de `arquitecto-vue`).
- **Seguir el final.** Mientras llega la respuesta, la lista se desplaza al final solo si el usuario estaba a menos de 80 px del final. Si no, no se mueve y aparece un botón `secondary` flotante «Ir al final» (44 px), con una etiqueta accesible «Ir al final de la conversación». Al enviar un mensaje propio siempre se baja. Sin desplazamiento suave.
- **Zona de avisos:** altura máxima de dos líneas de cuerpo en móvil; si el teclado está abierto (altura útil < 420 px) el aviso de uso al 80 % se oculta temporalmente (no se pierde: se vuelve a mostrar al cerrar el teclado). Los avisos de límite y de suscripción nunca se ocultan.

## 10. Persistencia en `sessionStorage`

- Una sola clave, p. ej. `kapataz.chat`, con: versión del esquema, id de la cuenta, `conversation_id`, y los últimos 50 mensajes (rol, texto, `failed`, `hadDetail`, fuentes y, desde el Bloque 7, el identificador de la propuesta, nunca su contenido).
- Se guarda al enviar (el mensaje del usuario queda aunque se recargue a mitad de turno) y al terminar cada turno. El texto en curso **no** se guarda.
- Se restaura al montar la vista. Si la cuenta guardada no es la actual, o el esquema es de otra versión, se descarta sin avisar.
- Se borra al cerrar sesión, ante un 401 y con «Nueva conversación» (con copia en memoria para «Deshacer»).
- Si el último mensaje guardado es del usuario sin respuesta (recarga a medio turno), se muestra como «Sin respuesta» con «Volver a intentarlo».
- Los textos de búsqueda del panel y las referencias internas (`c1`, `d3`) no se guardan. Las fuentes sí (etiquetas ya restituidas, ids): mientras la pestaña viva, el texto y sus fuentes son coherentes. Si `sessionStorage` falla (cuota, modo privado), la conversación sigue en memoria sin avisar.

## 11. Accesibilidad (WCAG 2.2 AA) específica

- **Regiones vivas, solo dos.** El `role="log"` (`aria-live="polite"`, `aria-relevant="additions"`) con los mensajes completos, y una región `role="status"` visualmente oculta para el progreso (apartado 3) y la nueva conversación. Los avisos de la zona de avisos llevan su propio `role` (de `BaseAlert`). Los tokens que llegan nunca van a una región viva.
- **Orden de lectura y foco.** Cabecera, lista, zona de avisos, formulario. El foco no salta al aparecer avisos ni respuestas. Tras enviar y tras reintentar, el foco está en el campo. «Nueva conversación» devuelve el foco al campo. Cerrar el aviso de uso lleva el foco al campo.
- **Teclado.** Todo con Tab e Intro/Espacio. El desplegable del panel se maneja con Intro/Espacio. «Ir al final» es un botón normal. Sin atajos de una tecla.
- **Objetivos ≥ 44 px** en: «Nueva conversación», filas de fuentes con enlace, «Ver las n fuentes», «Cómo lo he calculado», «Volver a intentarlo», «Deshacer», cerrar aviso, «Ir al final»; «Enviar» de 48 px. Separación de 8 px entre objetivos.
- **Color.** Nada depende del color: los avisos llevan icono y título; los borradores, borde discontinuo y texto; el enlace, subrayado más chevron; el no-enlace, ausencia de ambos.
- **Contraste medido (WCAG 2.x, tokens actuales):**

| Par | Claro | Oscuro | Mínimo |
|---|---|---|---|
| `text-muted` sobre `surface` (frase «Consultando…», «Fuentes», notas) | 6,23:1 | 8,07:1 | 4,5:1 |
| `text-muted` sobre `surface-alt` (panel) | 5,55:1 | 7,29:1 | 4,5:1 |
| `primary` sobre `surface` (enlaces de fuentes) | 5,22:1 | 7,28:1 | 4,5:1 |
| `primary` sobre `surface-alt` (fila con fondo al pasar el puntero) | 4,65:1 | 6,57:1 | 4,5:1 |
| `text` sobre `info-bg` (aviso de uso) | 11,77:1 | 12,58:1 | 4,5:1 |
| `text` sobre `warning-bg` (límite, no disponible) | 11,13:1 | 11,77:1 | 4,5:1 |
| `border-strong` sobre `surface` (contorno de botones y filas) | 4,04:1 | 4,31:1 | 3:1 |
| `focus` (`#B04E24` / `#F0956A`) sobre `surface` | 5,22:1 | 7,28:1 | 3:1 |

  El borde `border` de las burbujas (1,3:1) es decorativo: la burbuja se identifica por su posición, su fondo y el nombre oculto «Asistente:» (ya existe). Ningún control depende de él.
- **Movimiento.** Con `prefers-reduced-motion`: puntos fijos (ya), rueda de actividad fija, chevron sin giro animado, sin desplazamiento suave, sin transiciones de aparición. Ninguna información depende de la animación.
- **Reflujo.** 320 px y zoom 200 % sin desplazamiento horizontal.
- **Entrada redundante (3.3.7).** El texto escrito no se pierde en ningún error ni en el límite alcanzado.
- **Nombre accesible del chat.** El `role="log"` conserva «Conversación con el asistente».

## 12. Microcopias (claves i18n propuestas)

Convención: `chat.*`, que amplía el bloque actual. Tuteo, frases cortas, sin exclamaciones y sin «herramienta», «token» ni «IA generativa». **Se conservan** las existentes: `title`, `logout`, `logoutWorking`, `log`, `empty`, `input`, `placeholder`, `send`, `sending`, `you`, `assistant`, `typing`, `responding`, `errorBubble`, `unavailable`, `offline` y `retry`. `unavailableHint` («Asistente en pausa») pasa a usarse solo con el límite y la suscripción.

### 12.1 Turno

| Clave | Texto |
|---|---|
| `chat.progress.slow` | Está tardando más de lo normal. Sigue trabajando en ello. |
| `chat.tool.searchCustomers` | Buscando en tus clientes… |
| `chat.tool.totalInvoiced` | Consultando tus facturas… |
| `chat.tool.customerRanking` | Consultando tus clientes… |
| `chat.tool.usualPrice` | Consultando tus precios… |
| `chat.tool.listInvoices` | Consultando tus facturas… |
| `chat.tool.listQuotes` | Consultando tus presupuestos… |
| `chat.tool.outstandingPayments` | Consultando lo que te deben… |
| `chat.tool.searchSimilarWork` | Buscando trabajos parecidos… |
| `chat.tool.searchSuppliers` | Buscando en tus proveedores… |
| `chat.tool.totalPurchased` | Consultando tus compras… |
| `chat.tool.costPrice` | Consultando lo que pagas… |
| `chat.tool.propose` | Preparando una propuesta… |
| `chat.tool.unknown` | Consultando tus datos… |
| `chat.unanswered` | No se ha podido responder a este mensaje. |
| `chat.retry` | Volver a intentarlo (existente) |

### 12.2 Avisos

| Clave | Texto |
|---|---|
| `chat.unavailable.title` | El asistente no está disponible ahora mismo |
| `chat.unavailable.body` | Todo lo demás funciona con normalidad. |
| `chat.offline.title` | No hay conexión |
| `chat.offline.body` | No se ha enviado nada. Inténtalo cuando vuelva. |
| `chat.failure.title` | Algo ha ido mal por nuestra parte |
| `chat.failure.body` | Inténtalo de nuevo; si sigue igual, escríbenos. |
| `chat.subscription.title` | Tu suscripción ha terminado |
| `chat.subscription.body` | Puedes ver tus documentos, pero no usar el asistente. |
| `chat.limit.title` | Has llegado al límite de IA de este mes |
| `chat.limit.body` | El asistente está en pausa hasta el {date}. Tus facturas, presupuestos y documentos siguen funcionando. |
| `chat.limit.bodyNoDate` | El asistente está en pausa hasta que se renueve. Tus facturas, presupuestos y documentos siguen funcionando. |
| `chat.limit.documents` | Ir a Documentos |
| `chat.limit.hint` | Asistente en pausa hasta el {date} |
| `chat.usage.title` | Has usado el {percent} % de tu IA de este mes |
| `chat.usage.body` | Se renueva el {date}. Si se agota, el asistente se pausa; lo demás sigue funcionando. |
| `chat.usage.bodyNoDate` | Si se agota, el asistente se pausa; lo demás sigue funcionando. |
| `chat.usage.dismiss` | Cerrar el aviso de uso |

### 12.3 Conversación

| Clave | Texto |
|---|---|
| `chat.new.label` | Nueva conversación |
| `chat.new.short` | Nueva |
| `chat.new.busy` | Espera a que el asistente termine. |
| `chat.new.done` | Conversación nueva. La anterior ya no se muestra. |
| `chat.new.undo` | Deshacer |
| `chat.new.restored` | Conversación recuperada. |
| `chat.gone` | La conversación anterior ya no está disponible. Empezamos una nueva. |
| `chat.scrollEnd` | Ir al final |
| `chat.scrollEndLabel` | Ir al final de la conversación |

### 12.4 Fuentes y panel

| Clave | Texto |
|---|---|
| `chat.sources.title` | Fuentes |
| `chat.sources.invoice` | Factura {number} |
| `chat.sources.quote` | Presupuesto {number} |
| `chat.sources.customer` | Cliente: {name} |
| `chat.sources.supplier` | Proveedor: {name} |
| `chat.sources.deliveryNote` | Albarán {number} |
| `chat.sources.offer` | Presupuesto o tarifa {number} |
| `chat.sources.history` | Del histórico |
| `chat.sources.draft` | Borrador |
| `chat.sources.more` | Ver las {count} fuentes |
| `chat.sources.truncated` | Hay más documentos de los que se muestran aquí. |
| `chat.calc.button` | Cómo lo he calculado |
| `chat.calc.intro` | Esto es lo que ha consultado el asistente. Las cifras las calcula Kapataz con tus datos; la IA solo las explica. |
| `chat.calc.results` | Sin resultados \| 1 resultado \| {count} resultados |
| `chat.calc.failed` | No se ha podido consultar. |
| `chat.calc.gone` | Cómo lo calculé solo se ve mientras no recargues la página. |
| `chat.calc.reopened` | Los enlaces a los documentos y cómo lo calculé no se guardan. Vuelve a preguntarlo para verlos. |
| `chat.calc.step.searchCustomers` | Búsqueda de clientes |
| `chat.calc.step.totalInvoiced` | Total facturado |
| `chat.calc.step.customerRanking` | Clientes que más han facturado |
| `chat.calc.step.usualPrice` | Precio habitual |
| `chat.calc.step.listInvoices` | Lista de facturas |
| `chat.calc.step.listQuotes` | Lista de presupuestos |
| `chat.calc.step.outstandingPayments` | Pendiente de cobro |
| `chat.calc.step.searchSimilarWork` | Trabajos parecidos |
| `chat.calc.step.searchSuppliers` | Búsqueda de proveedores |
| `chat.calc.step.totalPurchased` | Total comprado |
| `chat.calc.step.costPrice` | Precio de coste |
| `chat.calc.step.unknown` | Consulta |
| `chat.calc.param.customer` | cliente |
| `chat.calc.param.customerAll` | todos los clientes |
| `chat.calc.param.customerUnknown` | un cliente |
| `chat.calc.param.supplier` | proveedor |
| `chat.calc.param.supplierAll` | todos los proveedores |
| `chat.calc.param.supplierUnknown` | un proveedor |
| `chat.calc.param.period` | periodo |
| `chat.calc.param.periodFrom` | desde el {date} |
| `chat.calc.param.periodTo` | hasta el {date} |
| `chat.calc.param.periodAll` | todo el histórico |
| `chat.calc.param.groupBy` | agrupado por |
| `chat.calc.param.groupBy.month` | mes |
| `chat.calc.param.groupBy.quarter` | trimestre |
| `chat.calc.param.groupBy.year` | año |
| `chat.calc.param.groupBy.customer` | cliente |
| `chat.calc.param.groupBy.supplier` | proveedor |
| `chat.calc.param.limit` | cuántos |
| `chat.calc.param.limitTop` | los {n} primeros |
| `chat.calc.param.limitUpTo` | hasta {n} |
| `chat.calc.param.origin` | de dónde |
| `chat.calc.param.origin.issued` | emitidas con Kapataz |
| `chat.calc.param.origin.historical` | importadas de tu histórico |
| `chat.calc.param.origin.all` | todas |
| `chat.calc.param.status` | estado |
| `chat.calc.param.status.pending` | pendientes de respuesta |
| `chat.calc.param.status.accepted` | aceptados |
| `chat.calc.param.status.rejected` | rechazados |
| `chat.calc.param.status.drafts` | borradores |
| `chat.calc.param.only` | solo |
| `chat.calc.param.onlyOverdue` | las vencidas |
| `chat.calc.param.searchedName` | nombre buscado |
| `chat.calc.param.searchedConcept` | trabajo o material |
| `chat.calc.param.searchedWork` | trabajo buscado |

## 13. Componentes base

Ninguno obligatorio nuevo; dos ampliaciones de los existentes y una pieza opcional.

| Componente | Cambio | Uso |
|---|---|---|
| `ChatBubble` (ampliar) | Nueva prop `activity?: string`. Con ella, en lugar de los tres puntos, muestra icono de actividad (`aria-hidden`; rueda con `motion-reduce` a icono fijo) y el texto. `typing` y `activity` se excluyen: `activity` manda. Nuevas ranuras opcionales `footer` (fuentes y panel) para no mezclarlos con el texto | Consultando; bajo la respuesta |
| `BaseAlert` (ampliar) | Prop `dismissible` con evento `close` y botón «X» de 44 px con `aria-label` por prop (`dismissLabel`) | Aviso de uso al 80 % |
| `BaseDisclosure` (opcional) | Botón de 44 px con chevron + región; `aria-expanded`/`aria-controls`; sin contenido en el DOM si está plegado; chevron sin transición con `prefers-reduced-motion`. Props: `label`, `modelValue` | «Cómo lo he calculado» y «Ver las n fuentes». Si `arquitecto-vue` prefiere no crearlo, que lo implemente en `features/chat` |

En `features/chat` (no son base): lista de fuentes, panel de cálculo, zona de avisos, botón «Ir al final», persistencia de la conversación. Tokens nuevos: ninguno.

## 14. Criterios de aceptación

Comprobables con pruebas de componente y de la vista (`qa-testing`). Se citan con el prefijo CA-CH.

**Turno y primera respuesta**
- CA-CH-01. Al enviar, el mensaje del usuario aparece en la lista antes de la respuesta del servidor y la burbuja del asistente muestra los tres puntos con el texto oculto «El asistente está escribiendo».
- CA-CH-02. Un evento `tool` pinta en la burbuja la frase del apartado 4 de su herramienta, sin esperar a otro evento; con una herramienta desconocida, «Consultando tus datos…». Nunca aparece un nombre técnico (`total_facturado`) en el DOM, ni visible ni oculto.
- CA-CH-03. Un segundo evento `tool` sustituye la frase; el primer `token` la retira. La región `status` recibe como mucho una frase de herramienta por turno.
- CA-CH-04. Los `token` se acumulan en un nodo `aria-hidden`; ningún `token` modifica una región viva. Al `done`, el mensaje completo se añade al `role="log"` una sola vez.
- CA-CH-05. Con 10 s sin eventos (reloj simulado) aparece «Está tardando más de lo normal…»; desaparece con el siguiente evento.
- CA-CH-06. Mientras hay un turno en curso, Intro no envía, «Parar» sustituye a «Enviar» y «Nueva conversación» está `aria-disabled` con su motivo asociado.
- CA-CH-07. Tras enviar y tras terminar, el foco está en el campo (`document.activeElement`).

**Errores y límite**
- CA-CH-08. Un `error` con código de límite muestra el aviso «Has llegado al límite de IA de este mes» con `role="status"`, deshabilita campo y «Enviar», asocia el motivo (`aria-describedby`), conserva el texto del campo y ofrece un enlace «Ir a Documentos» a `/documentos`. «Nueva conversación» sigue activo.
- CA-CH-09. Un `error` de no disponible, o un 5xx, no deshabilita el campo; muestra el aviso `warning` y «Volver a intentarlo», que reenvía el mismo texto sin crear otra burbuja de usuario.
- CA-CH-10. Un corte con texto parcial deja la burbuja con borde `danger` (`failed`), su texto y «Volver a intentarlo»; sin fuentes ni panel.
- CA-CH-11. Offline: «No hay conexión» y «No se ha enviado nada»; el campo conserva el texto.
- CA-CH-12. 404 `conversacion-no-encontrada`: se vacía lo guardado, se muestra «La conversación anterior ya no está disponible. Empezamos una nueva.» y el texto enviado vuelve al campo.
- CA-CH-13. Con suscripción terminada (409/403 de RN-12) campo deshabilitado con «Tu suscripción ha terminado».
- CA-CH-14. Ningún mensaje de error muestra el `detail` del servidor cuando el código es conocido.

**Aviso de uso**
- CA-CH-15. Con porcentaje 79 no hay aviso; con 80 y con 99 aparece tras el `done`, con «Has usado el {n} % de tu IA de este mes» y la fecha; con 100 se muestra el de límite y no el de uso.
- CA-CH-16. «Cerrar el aviso de uso» lo retira, devuelve el foco al campo y no reaparece en turnos posteriores del mismo periodo ni tras recargar; con otro `period_end`, vuelve a poder aparecer.
- CA-CH-17. No hay barra de progreso ni cifras de consultas o tokens.

**Conversación continua**
- CA-CH-18. El segundo mensaje envía el `conversation_id` recibido en el primer turno; el primero no envía ninguno.
- CA-CH-19. Al recargar la vista, se restauran los mensajes (hasta 50) y el `conversation_id`; un mensaje de usuario sin respuesta aparece con «Volver a intentarlo».
- CA-CH-20. Con la cuenta distinta o tras cerrar sesión o un 401, `sessionStorage` queda sin datos del chat.
- CA-CH-21. «Nueva conversación» no existe con el chat vacío; al pulsarlo vacía la lista y el almacenamiento, el siguiente envío no manda `conversation_id`, el foco va al campo y aparece «Conversación nueva. La anterior ya no se muestra.» con «Deshacer». «Deshacer» recupera mensajes e id. Enviar un mensaje retira la banda.
- CA-CH-22. Con `sessionStorage` lleno o bloqueado la vista funciona igual en memoria.

**Fuentes**
- CA-CH-23. Cada respuesta con fuentes muestra «Fuentes» y una lista; sin fuentes, no hay encabezado ni lista.
- CA-CH-24. Una fuente de documento del histórico es un `<a href="/documentos/{id}">` con su insignia «Del histórico»; su nombre accesible incluye número, cliente y fecha.
- CA-CH-24b. Una fuente de compra es un enlace a `/documentos/{id}` con su clase, su proveedor y la insignia «Compra», y nunca lleva «Del histórico» (Bloque 9b).
- CA-CH-25. Una fuente de cliente o de proveedor no contiene `<a>`, no es enfocable, no tiene `role="link"` ni `cursor-pointer`, y no tiene chevron ni subrayado. Un presupuesto en borrador lleva la insignia «Borrador». Desde la fase 2.8a del Bloque 8, la factura emitida y el presupuesto enlazan a su pantalla (CA-FA-54 de `docs/08`).
- CA-CH-26. Con más de 5 fuentes se ven 5 y «Ver las {n} fuentes» (`aria-expanded`) muestra el resto sin perder el foco; con `sources_truncated` aparece la línea de «Hay más documentos…».
- CA-CH-27. Ni el texto de la respuesta ni las fuentes muestran referencias internas (`c1`, `d3`, `f2`, `p1`, `v1`, `m2`) ni UUID.

**Panel**
- CA-CH-28. Una respuesta con una o más herramientas usadas en esta carga muestra «Cómo lo he calculado», plegado (`aria-expanded="false"`) y sin contenido en el DOM. Una respuesta sin herramientas no lo muestra.
- CA-CH-29. Al abrirlo, hay una lista ordenada con el nombre llano de cada herramienta, sus parámetros con las etiquetas del apartado 8.1 y el número de resultados. Ejemplo: «Total facturado», «cliente: Reformas López», «periodo: 1 ene – 31 mar 2026».
- CA-CH-30. Periodos: mismo año, distinto año, solo `desde`, solo `hasta` y ninguno dan los formatos del apartado 8.1.
- CA-CH-31. El cliente se muestra por su nombre; sin nombre, «un cliente»; nunca la referencia.
- CA-CH-32. Los textos de búsqueda salen entre comillas angulares, como texto (un `<b>` en el texto no se interpreta) y no se guardan en `sessionStorage`.
- CA-CH-33. Tras recargar, las respuestas que tuvieron panel no tienen botón y muestran «Cómo lo calculé solo se ve mientras no recargues la página.»; las que no usaron herramientas, nada.
- CA-CH-34. El texto del botón no cambia con el estado; el chevron no tiene transición con `prefers-reduced-motion`.

**Accesibilidad y diseño**
- CA-CH-35. Sin elementos interactivos de menos de 44 × 44 px en el chat (prueba de estilos o de Playwright a 360 px), salvo el texto en línea.
- CA-CH-36. Todos los controles nuevos muestran el anillo de foco de §Diseño; el foco nunca queda en un elemento que desaparece.
- CA-CH-37. Con `prefers-reduced-motion: reduce` no hay `animate-*` ni transiciones activas en el chat.
- CA-CH-38. A 320 px de ancho y zoom 200 % no hay desplazamiento horizontal con un texto largo sin espacios en un mensaje, una fuente y un parámetro del panel.
- CA-CH-39. Los pares de color usados son los del apartado 11, en claro y oscuro (la prueba de tokens existente los cubre; no se introducen colores nuevos).
- CA-CH-40. Con el usuario leyendo arriba, una respuesta que llega no mueve el scroll y aparece «Ir al final»; con el usuario abajo, sigue el final.
- CA-CH-41. Todo lo anterior sigue funcionando con la API de Claude caída: Documentos y el resto de la app no dependen del chat (RNF-08).

## 15. Decisiones de Borja (08/12/2026)

Las cinco dudas del diseño se resolvieron con la propuesta de este documento. D1, D2 y D5 sustituyen a lo que dibuja el boceto de `docs/02` §Diseño.

- **D1. Unidad del uso (RF-UC-01).** El aviso da un porcentaje («el 83 % de tu IA»), sin «412 de 500 consultas», porque el límite es por coste ponderado (ADR-028). La cifra detallada llega con la pantalla de consumo del Bloque 10.
- **D2. Campo activo ante un fallo temporal.** No se deshabilita: el mensaje sin respuesta lleva «Volver a intentarlo». Solo se deshabilita por límite alcanzado o suscripción terminada.
- **D3. Fuentes tras recargar.** Se guardan con el mensaje en `sessionStorage`; solo se pierde el panel.
- **D4. Detener una respuesta.** Sin botón «Parar» en este bloque. Hecho en la fase 15 del Bloque 10 (`docs/11` §13.1).
- **D5. Panel inline.** Desplegable bajo cada respuesta en lugar del panel lateral del boceto (decisión 1).
