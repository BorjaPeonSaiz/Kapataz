# Diseño de facturas (Bloque 8, fase 2.0)

> Amplía §Diseño de [`02-arquitectura.md`](./02-arquitectura.md), que sigue mandando en paleta, tipografía, componentes y accesibilidad general, y reutiliza lo construido con [`07-diseno-presupuestos.md`](./07-diseno-presupuestos.md): aquí solo se escribe lo que cambia. Alcance y decisiones D1 a D12, en la [propuesta 02](./propuestas/02-bloque-8-facturas.md). Requisitos: RF-FA-01 a RF-FA-15, RF-CF-01 (en parte), RF-CO-03, RN-04, RN-13, RN-F-01 a RN-F-13, RNF-09 a RNF-11. Fuera de alcance: código QR y VERI\*FACTU (Bloque 12), logotipo y asistente de primer arranque (Bloque 10).

Sustituye a los bocetos de facturas de `docs/02` §Diseño donde difieran: el tipo de IVA es un resultado y no un selector, el cobro en efectivo avisa también por Bizum, y el botón «Vaciar datos de ejemplo» no está en este bloque.

## 1. Decisiones que conviene conocer

1. **Emitir es lo único que no tiene vuelta atrás, y es lo único que se dibuja así.** El botón `fiscal` (tinta, candado, borde doble) sale en dos sitios: «Emitir factura» y «Emitir rectificativa». Cobrar, anular un cobro, borrar un borrador o preparar una rectificativa usan los botones normales.
2. **Borrador y emitida se distinguen sin leer.** Borrador: borde discontinuo, fondo `surface`, chip con lápiz, sin número. Emitida: borde continuo, candado, número y fondo `issued-bg`.
3. **El borrador no promete un número.** Su título es «Borrador de factura». El número solo aparece en la hoja de emisión, y si cambia mientras está abierta, la app no emite: enseña el nuevo y vuelve a preguntar.
4. **La SPA no calcula ni decide.** Totales, tipo de IVA, lo pendiente, lo vencido, lo que hay que devolver y los avisos llegan del servidor, con códigos. La SPA pone el texto.
5. **El tipo de IVA es un resultado, con «¿Por qué?»**, como en los presupuestos. Lo único que elige el usuario es si hay inversión del sujeto pasivo, y solo con una empresa.
6. **Un saldo por trabajo.** La factura y sus rectificativas enseñan la misma cifra: «Quedan 120,00 €», «Hay que devolver 121,00 €» o «Cobrada» ([ADR-037](./adr/ADR-037-saldo-cobros-y-devoluciones.md)).
7. **Corregir no es escribir negativos.** El usuario dice cómo tenía que ser la factura y el servidor calcula la diferencia.
8. **Avisar, no bloquear**, salvo que la ley no deje emitir. Superar lo presupuestado se confirma; cobrar en efectivo una obra al 10 % se avisa; emitir sin NIF no se puede.
9. **La demostración se nota siempre.** Banda fija arriba en todas las pantallas, marca en el PDF y en el nombre del fichero exportado.
10. **En la cuenta normal se puede preparar, pero no emitir** (RN-13). El botón está, deshabilitado, con el motivo y el camino a la demostración. No se esconde.
11. **Textos por código.** Como en 05, 06 y 07, la SPA decide el texto por el código del error; el `detail` del servidor solo se usa con un código desconocido.

## 2. Qué necesita cada pieza del servidor

No fija la forma del JSON; es la información que hace falta. Los nombres de los errores sí se fijan aquí.

| Pieza | Información |
|---|---|
| Mis datos | `name`, `trade_name`, `tax_id`, `address`, `phone`, `email`, `iban`, `payment_days`, `invoice_series`, `lock_version`; `tax_id_locked` y `series_locked` con su motivo; si la serie choca con el histórico, la que se propone |
| Cliente | Nombre, NIF, domicilio y `lock_version` |
| Espacio | En la sesión: `space` (`own` o `demo`), `demo_available` y `can_issue` |
| Listado | Por factura: id, número o «borrador», clase (factura, rectificativa), fase, cliente, descripción, fecha, total, vencimiento, saldo del grupo (estado, pendiente, vencido, días) y si una rectificativa por diferencias la corrige (`rectified`, fase 2.7a). Recuento por filtro y total vencido. Paginación por cursor |
| Borrador | Cliente, descripción, líneas (con unidad, `is_material`, `outside_works`, origen), destinatario, vivienda, inversión, retención, garantía, fechas, totales, decisión de IVA con sus motivos, lista `missing`, avisos y `lock_version` |
| Facturar un presupuesto | Presupuestado, facturado, pendiente y diferencia; facturas y borradores de la obra con su fase; fases que se pueden preparar y, si no, por qué |
| Resumen de emisión | `GET` sin efecto: número que tocaría, fecha, vencimiento, partes, totales, `missing`, avisos y cuáles exigen confirmación |
| Emitir | `POST` con lo que el usuario vio: `lock_version`, número, fecha y exceso aceptado. Si algo no coincide, no emite y devuelve el resumen nuevo |
| Saldo | Cobrable, cobrado, pendiente, vencido, por devolver, facturas con las que se comparte, y los movimientos, también los anulados |
| Rectificar | Motivos posibles, clase y tipo que salen de cada uno, y si hay ya un borrador |
| Reclamación | Texto preparado por el servidor, sin IA |
| PDF | Una emitida, como descarga con su número; un borrador, solo para verlo (`Content-Disposition: inline`) |
| Exportar | Antes de descargar: periodo, cuántas facturas, base, cuota y total, y si es la demostración. Después, el fichero en Excel o CSV |
| Enviar un presupuesto | Sin «Mis datos» no se envía: 422 `faltan-datos-para-enviar` con `issuer` (07 §6.3, E10), porque el PDF enviado se quedaría para siempre sin decir de quién es |
| Historial | Eventos de la factura y de las que la rectifican, con fecha, actor y tipo |

**Errores nuevos** (slug → HTTP):

| Slug | HTTP | Cuándo |
|---|---|---|
| `emision-solo-en-demostracion` | 403 | Emitir en una cuenta normal con pendientes legales (ADR-012) |
| `espacio-cambiado` | 409 | La pestaña cree estar en otro espacio (§6) |
| `demostracion-no-disponible` | 404 | La cuenta no tiene espacio de demostración |
| `factura-modificada` | 409 | Otro dispositivo guardó antes (bloqueo optimista) |
| `resumen-de-emision-desactualizado` | 409 | Han cambiado el número, la fecha o el exceso desde que se abrió la hoja |
| `faltan-datos-obligatorios` | 422 | RN-F-06, con la lista `missing` (ya existe en el dominio) |
| `fase-no-disponible` | 409 | Esa fase no se puede preparar, emitir o cerrar ahora; lleva el motivo (`reason`, §8.3) |
| `fase-no-valida` | 422 | Las líneas de la final no valen: los trabajos suman menos de cero o alguno no es de la obra |
| `factura-ya-sustituida` | 409 | Cobrar, reclamar o corregir una que ya tiene sustituta (ADR-037). Lleva cuál (`substituted_by`) |
| `factura-sin-emitir` | 409 | Cobrar, reclamar o corregir un borrador |
| `factura-no-vencida` | 409 | Reclamar sin nada vencido |
| `correccion-no-disponible` | 409 | Esa corrección no se puede preparar; lleva el motivo (`reason`, §10.2) |
| `cobro-superior-al-pendiente` | 409 | RN-F-10, con lo pendiente (`pending`) |
| `cobro-no-valido` | 422 | Importe que no es mayor que cero, o fecha futura |
| `cobro-no-encontrado` | 404 | Anular un movimiento que no es de esa factura ni de las que comparten su saldo |
| `devolucion-superior-a-lo-cobrado-de-mas` | 409 | Con lo que hay que devolver (`refundable`) |
| `movimiento-ya-anulado` | 409 | Anular dos veces |
| `anulacion-no-permitida` | 409 | Lo devuelto pasaría a ser más que lo cobrado |
| `factura-no-encontrada` | 404 | No existe o es de otra cuenta (RN-10) |
| `factura-no-valida` | 422 | Un dato del borrador no vale |
| `lineas-con-otro-iva` | 422 | Con la obra al 10 % o con inversión, una línea que no es obra |
| `tipo-de-iva-no-valido` | 422 | Inversión del sujeto pasivo sin una empresa como destinatario |
| `fecha-anterior-a-la-ultima-emitida` | 409 | RN-F-04, si el reloj del servidor retrocede |
| `base-negativa` | 422 | RN-F-12 |
| `periodo-no-valido` | 422 | Exportar con una sola fecha o con las dos al revés |
| `consulta-demasiado-amplia` | 422 | Exportar más de 5.000 facturas de una vez |
| `regla-de-facturacion-incumplida` | 409 | Los `KZF` que siguen: un error nuestro |
| `factura-emitida-descuadrada` | 500 | Los importes guardados de una emitida no cuadran (RN-F-02) |
| `nif-con-facturas-emitidas` | 409 | Cambiar el NIF del profesional después de emitir |
| `serie-no-disponible` | 409 | Serie reservada, en uso este año o fijada. También al emitir, si choca con las facturas importadas |
| `datos-modificados` | 409 | Otro dispositivo guardó antes «Mis datos» o el cliente (bloqueo optimista) |

Además se traducen los `KZF` de la migración 0003 (`KZF00` a `KZF04`, `KZF07` y `KZF12`) y el nuevo `KZF10`. Son redes de seguridad: si la SPA llega a ver uno, es un error nuestro, y sale el texto genérico.

## 3. Rutas, navegación y estados

### 3.1 Rutas

| Ruta | Pantalla |
|---|---|
| `/facturas` | Listado |
| `/facturas/nueva` | Alta de una factura suelta: cliente y descripción |
| `/facturas/:id` | Editor si es borrador; ficha si está emitida |
| `/facturas/:id/pdf` | Vista previa del PDF y compartir |
| `/facturas/:id/corregir` | Preparar una rectificativa |
| `/presupuestos/:id/facturar` | Resumen de la obra y siguiente fase |
| `/mis-datos` | Datos fiscales y de cobro |

La hoja de emisión, los cobros, la reclamación, la exportación y la edición del cliente son hojas sobre su pantalla, sin ruta propia.

### 3.2 Navegación

El menú completo es del Bloque 10. Con cuatro enlaces, la cabecera no cabe a 360 px, así que por debajo de 640 px queda: **Chat · Presupuestos · Facturas · Más**. «Más» (`MoreMenu`) lleva Documentos, Mis datos y Demostración. Desde 640 px, los cuatro enlaces a la vista y «Más» con los otros dos. Si la página actual está dentro de «Más», el botón lo indica con `aria-current`.

### 3.3 Chips

Siempre icono y texto. Una factura emitida lleva como mucho dos: el de cobro y, si toca, «Rectificada», «Sustituida» o «Rectificativa».

| Qué | Chip | Tono | Icono |
|---|---|---|---|
| Borrador | Borrador | `draft` | lápiz |
| `pending` | Sin cobrar | `neutral` | círculo vacío |
| `partially_paid` | Cobrada en parte | `neutral` | círculo medio lleno |
| `paid` | Cobrada | `success` | marca de verificación |
| `nothing_due` | Nada que cobrar | `neutral` | guion |
| `refund_due` | Hay que devolver | `warning` | flecha de vuelta |
| Vencida (algo vencido) | Vencida hace 5 días | `danger` | reloj |
| Es una rectificativa | Rectificativa | `neutral` | capas |
| Tiene rectificativas por diferencias | Rectificada | `neutral` | capas |
| Tiene sustituta | Sustituida | `neutral`, texto atenuado | capas |

«Vencida» sustituye a «Sin cobrar» y a «Cobrada en parte». La sustituida no enseña chip de cobro: su saldo está en la nueva.

## 4. Mis datos (`/mis-datos`, D2)

```
+--------------------------------------+
| Mis datos                            |
| Salen en tus presupuestos y facturas.|
+--------------------------------------+
| Para facturar                        |
|  Nombre o razon social *             |
|  NIF *                               |
|  Domicilio *                         |
| Contacto                             |
|  Nombre comercial · Telefono · Email |
| Cobros                               |
|  IBAN                                |
|  Plazo de pago   [ 30 ] dias         |
| Numeracion                           |
|  Serie de las facturas  [ F ]        |
|  La proxima sera F-2026-0013         |
+--------------------------------------+
|            [*Guardar*]               |
+--------------------------------------+
```

- **Se guarda con botón**, no solo. Son datos que salen en documentos fiscales y un guardado a medias se imprime.
- **Todo es opcional menos el nombre**, para poder guardar a medias. Lo que hace falta para emitir lleva «Necesario para emitir» y se exige al emitir (RN-F-06).
- **Plazo de pago:** de 0 a 365 días, 30 por defecto. 0 es «al contado». Se aplica al emitir; no cambia las facturas ya emitidas ni el vencimiento que el usuario haya puesto a mano en un borrador.
- **NIF bloqueado** si hay facturas emitidas: solo lectura, con el motivo y «consúltalo con tu gestoría».
- **Serie (D4).** De 1 a 10 letras mayúsculas o cifras, empezando por letra. Están reservadas `R` y la de los presupuestos.
  - Si el histórico importado tiene números de esa serie en el año en curso, la app avisa con un ejemplo y propone otra libre. Se puede usar la propuesta con un botón. Guardar solo avisa; **emitir con una serie que choca se impide** (Borja, 16/12/2026), porque podría haber dos facturas con el mismo número.
  - Se fija al emitir la primera factura del año con ella. Desde ahí, el campo es de solo lectura hasta el 1 de enero. Excepción: si después se importan facturas con las que choca, se puede cambiar, porque si no, no se podría emitir hasta enero (Borja, 16/12/2026).
  - Los borradores no guardan compromiso con la serie: al emitir se usa la vigente.
- **En la demostración** la pantalla es la misma y edita los datos del espacio de demostración, con su banda. La demo emite en la serie `FK`, porque su histórico ya ocupa las otras (`tools/demo_billing.py`): la carga tiene que dejarla puesta en «Mis datos».
- **Conflicto:** si otro dispositivo guardó antes, el aviso de 07 §5.8, conservando lo escrito.

## 5. Editar un cliente (D3)

Hoja `CustomerSheet`, no pantalla: se abre desde «Cliente» en un borrador de factura, en un presupuesto y desde «Completar» cuando falta un dato. No hay listado de clientes en este bloque.

- Campos: nombre, NIF y domicilio. Al abrirse desde «Completar», el foco va al campo que falta.
- **Qué no cambia**, dicho en la hoja: «Las facturas ya emitidas y los presupuestos ya enviados se quedan como están.»
- **NIF repetido** (409 `cliente-con-nif-repetido`): se dice que otro cliente ya lo tiene, sin su nombre, y que los clientes no se pueden juntar todavía. No se guarda nada.
- El cliente no se puede cambiar por otro en una factura que sale de un presupuesto. En una suelta, sí, mientras sea borrador.
- Al cambiar el nombre se reindexan sus documentos en la misma operación (ADR-007).

## 6. Espacio de demostración (D1)

### 6.1 Entrar y salir

- **Entrar:** «Más» → «Demostración». Hoja sencilla: «Vas a entrar en la demostración. Tiene clientes y facturas inventados, y puedes emitir sin que cuente. Tus datos no se tocan.» Botones «Volver» y «Entrar en la demostración».
- **Sin espacio cargado:** la opción se llama «Probar con datos de ejemplo», deja elegir el oficio, los carga y entra (`docs/11` §7, desde la fase 9 del Bloque 10).
- **Banda fija** (`warning`, persistente, `role="status"`) en todas las pantallas: «Demostración: datos inventados, sin validez fiscal.» y los botones «Salir» y «Vaciar datos de ejemplo».
- **Al entrar o salir** se va al chat con una conversación nueva, y se borra de memoria y de `sessionStorage` todo lo cargado: no puede quedar a la vista un dato del otro espacio.
- **Cada inicio de sesión** empieza en la cuenta normal.

### 6.2 Reglas del servidor

- **El espacio es un dato de la sesión**, no de la petición. `sessions` guarda si está en la demostración; el id de esa cuenta se deriva del de la cuenta del usuario y se comprueba su `parent_tenant_id` (S3-09). Ningún endpoint acepta un id de cuenta.
- **Dos pestañas.** Cambiar de espacio cambia toda la sesión, así que una pestaña vieja podría escribir en el espacio que no es. La SPA manda en cada escritura el espacio que cree tener (`X-Kapataz-Space`). El servidor **solo lo compara**, nunca lo usa para elegir: si no coincide, 409 `espacio-cambiado` y la pestaña se recarga.
- **La suscripción y el límite de IA son de la cuenta que paga.** En la demostración se comprueban y se gastan los de la cuenta padre; si no, la demo daría un segundo límite mensual.
- **Usuario de otra cuenta.** `conversations` y `agent_runs` exigen hoy que el usuario sea de la misma cuenta (claves `fk_conversations_user` y `fk_agent_runs_user`, migración 0017). En la demostración el usuario es de la cuenta padre, así que el chat fallaría. La migración 0021 cambia esas claves para admitir al usuario de la cuenta o de su cuenta padre, con la misma comprobación que `audit_events` (S7-05).

### 6.3 En la cuenta normal

Donde iría «Emitir factura»: el botón `fiscal` deshabilitado y debajo, asociado con `aria-describedby`: «Todavía no se pueden emitir facturas reales con Kapataz. Puedes probarlo en la demostración.» con «Entrar en la demostración». El resto del borrador funciona igual.

## 7. Listado (`/facturas`)

Parte del boceto de `docs/02` §Diseño y de la mecánica de 07 §4 (tarjeta enlace de 56 px, búsqueda a los 400 ms, «Ver más», estado en la URL, esqueletos, error y sin conexión).

```
+--------------------------------------+
| Facturas                  [Exportar] |
+--------------------------------------+
| (!) Tienes 2 facturas vencidas por   |
|     1.980,00 €              [Verlas] |
| [Buscar por cliente o numero]        |
| (Todas) Borradores  Sin cobrar       |
| Vencidas  Cobradas                   |
| 14 facturas                          |
| +----------------------------------+ |
| | [lock] F-2026-0012               | |
| | (Vencida hace 5 dias)            | |
| | Construcciones Ruiz              | |
| | Reforma de local                 | |
| | 11/11/2026             1.210,00 €| |
| | Quedan 480,00 €                  | |
| +----------------------------------+ |
| += = = = = = = = = = = = = = = = = =+|
| | Borrador de factura  (Borrador)  | |
| | Pedro Sanz · Anticipo    242,00 €| |
| +- - - - - - - - - - - - - - - - - -+|
+--------------------------------------+
|          [*Nueva factura*]           |
+--------------------------------------+
```

- **Orden:** borradores primero, del más reciente al más antiguo según cuándo se crearon; después las emitidas, de la más reciente a la más antigua.
- **Filtros** (`?estado=`): Todas, Borradores, Sin cobrar (incluye cobradas en parte y vencidas), Vencidas, Cobradas. Además, en su propia fila si hay alguna, «Hay que devolver».
- **Aviso de vencidas (RF-FA-14):** arriba, con el número y el importe vencido, no el total de las facturas. Lo mismo, en una línea y con enlace, sobre el chat vacío, que es donde se abre la app: cumple «cuando abro la app veo un aviso».
- **Facturas que comparten saldo:** lo pendiente se escribe solo en la más antigua sin sustituir; las demás dicen «Saldo con F-2026-0012». Así la suma que haga el usuario a ojo no cuenta dos veces.
- **Vacío:** «Todavía no tienes facturas», con «Crear factura» y, si hay presupuestos aceptados, «Facturar un presupuesto aceptado».
- **Portátil (≥ 1024 px):** columnas de número y chips, cliente y descripción, fecha, vencimiento, total y pendiente.

## 8. Borradores

### 8.1 Factura suelta

`/facturas/nueva`: cliente (combobox, con alta rápida) y descripción de la operación. «Crear borrador» lleva al editor. No gasta número.

### 8.2 Editor

El mismo de 07 §5: guardado automático, líneas plegables, «Deshacer» al quitar, teclado numérico, conflicto 409. Cambia:

| Dato | Regla |
|---|---|
| Título | «Borrador de factura», con la fase si la hay: «Borrador · Certificación» |
| Cliente | Con «Editar datos» (§5). Si falta el NIF o el domicilio, una línea de aviso |
| Descripción de la operación | Obligatoria para emitir, hasta 500 caracteres. Viene del asunto del presupuesto |
| Para quién es la obra | Cuatro opciones en `fieldset`: «Un particular, en su vivienda», «Una comunidad de propietarios», «El dueño de una vivienda alquilada», «Una empresa o un profesional». Con las tres primeras se pregunta si la vivienda tiene más de dos años. Si sale de un presupuesto, no se preguntan: se enseñan, con enlace a él |
| Ayuda de la tercera | «Vivienda alquilada como vivienda habitual, sea el dueño una persona o una empresa. En vigor desde el 1 de diciembre de 2026.» |
| Origen de la línea | Si sale de un presupuesto, las añadidas llevan «Trabajo adicional». No sale en la factura |
| Más opciones (plegado) | Retención de IRPF, inversión del sujeto pasivo (solo empresa), garantía (solo completa y final), vencimiento a mano y fecha en que se terminó el trabajo |
| Barra inferior | «Revisar y emitir» (primario), «Vista previa» y «Guardar» (07 §5.7), anclada también en portátil. El borrador de una rectificativa lleva la misma (§10.2) |
| «Más» | Borrar borrador |

- **El presupuesto gana también la opción del dueño de una vivienda alquilada** (07 §5.3), con el mismo texto.
- **Retención de IRPF:** vacía por defecto. Si la última factura emitida a una empresa llevaba retención, se ofrece ese porcentaje con un botón: «La última vez pusiste un 15 %. [Usar 15 %]». Ayuda: «Si no sabes si te toca, pregunta a tu gestoría.» La app no lo decide. El servidor da ese porcentaje en `last_withholding_pct`, solo en un borrador y sin contar las rectificativas (fase 2.6).
- **Inversión del sujeto pasivo:** casilla con ayuda: «Habitual en obras para otra empresa de la construcción. La factura va sin IVA y lleva la mención legal. Si dudas, pregunta a tu gestoría.»
- **Garantía:** porcentaje y fecha, con atajos de 6, 12 y 24 meses. Enseña lo retenido y lo que se cobra ahora.
- **Vencimiento:** «A 30 días de la emisión», del plazo de «Mis datos», o una fecha puesta a mano.
- **La fecha de expedición no se elige:** es la del día en que se emite.
- **Borrar el borrador:** hoja sencilla. «No queda ninguna factura ni se pierde ningún número.» Si era de un presupuesto, su importe vuelve a estar pendiente de facturar.

### 8.3 Facturar un presupuesto (`/presupuestos/:id/facturar`)

En la ficha de un presupuesto aceptado o facturado en parte, el primario pasa a ser «Facturar». La pantalla es la de `docs/02` §Diseño «Facturación por fases»: resumen arriba (presupuestado, facturado, pendiente, diferencia), facturas y borradores de la obra, y abajo qué facturar ahora:

| Opción | Texto de ayuda | Cuándo se ofrece |
|---|---|---|
| Todo de una vez | «Una factura con todo el presupuesto.» | Si no hay ninguna factura ni borrador de la obra |
| Anticipo | «El cliente te ha pagado algo antes de empezar.» | Mientras no haya completa ni final |
| Certificación | «Facturas lo que llevas hecho.» | Igual |
| Final | «La obra está terminada. Se resta lo ya facturado.» | Si hay al menos un anticipo o una certificación emitidos |

Una opción que no se puede usar se queda a la vista, deshabilitada y con el motivo: «Tienes una certificación sin emitir. Emítela o bórrala primero.» Mientras exista el borrador de la completa o de la final, no se preparan más fases.

El motivo llega como código y la pantalla pone el texto:

| `reason` | Qué pasa |
|---|---|
| `quote_not_accepted`, `quote_invoiced` | El presupuesto no está aceptado, o ya está facturado |
| `already_prepared`, `already_issued` | Ya hay un borrador de la completa o de la final, o ya se emitió |
| `no_works` | El presupuesto solo tiene cosas que se venden, sin obra |
| `no_prior_phases` | No hay ningún anticipo ni certificación que restar en la final |
| `phase_not_issued` | Queda una fase o una rectificativa sin emitir |
| `prior_invoices_changed` | Lo que resta el borrador de la final ya no coincide con lo emitido. Al guardarlo otra vez se pone al día |
| `overbilled`, `nothing_to_invoice` | La final se queda por debajo de cero, o en cero: no se emite (tabla de abajo) |
| `still_to_invoice` | Se quiere dar la obra por facturada y aún queda importe |

**Anticipo.** Un solo campo: «¿Cuánto te ha pagado el cliente?», con IVA incluido. El servidor devuelve la base y la cuota. La línea se llama «Anticipo de {asunto}» y se puede cambiar el texto, no el importe en la línea.

**Certificación.** Lista de las líneas del presupuesto con la cantidad presupuestada, la ya certificada y un campo «Hecho ahora», vacío; un botón «Todo lo que queda» por línea. Las líneas a cero no entran. Se pueden añadir trabajos adicionales.

**Final.**

- Parte de **todo lo realizado**: las líneas del presupuesto con su cantidad, o con la certificada si es mayor, y los trabajos adicionales que ya se certificaron. Si no se precargaran, se perderían de la factura final.
- El usuario corrige cantidades, quita lo que no se hizo y añade lo que falte.
- Debajo, en solo lectura: «Servicio prestado», una línea por cada factura anterior («Ya facturado, F-2026-0009») y la base que queda. Esas restas las pone el servidor y no se editan. Van netas de las rectificativas emitidas, y una fase rectificada por completo no sale.
- El borrador se guarda aunque se quede en cero o en negativo mientras se corrige; lo que no se puede es emitirlo. Un borrador negativo no rebaja lo facturado.

**Cuando no sale una factura final:**

| Caso | Qué se ve |
|---|---|
| Lo hecho es menos que lo facturado | Aviso y el primario pasa a «Preparar rectificativa». Se crea el borrador de la rectificativa, o uno por tipo de IVA, con lo que no se ha hecho detallado en el motivo |
| Lo hecho es justo lo facturado | «No queda nada por facturar.» El primario es «Dar la obra por facturada»: pasa el presupuesto a «Facturado» sin emitir una factura de 0,00 €. Es también el último paso después de emitir la rectificativa del caso anterior; antes, la pantalla guarda otra vez el borrador de la final para poner al día sus restas (`prior_invoices_changed`). Se cierra con el borrador de la final a cero (`POST /api/quotes/{id}/close-billing`), que se borra |

**Dos tipos de IVA (D8).** Antes de crear: «Se van a preparar dos facturas: la obra al 10 % y lo que solo vendes, al 21 %. Emites cada una por separado.» Al crear, se abre la de la obra, con enlace a la otra. Las líneas de fuera de la obra no se ofrecen en el anticipo ni en la certificación.

Fase 2.7b, al programarlo:

- La pantalla prepara las fases sin inversión del sujeto pasivo: el resumen de la obra no trae el destinatario. Se marca después en el editor, que solo la ofrece con una empresa.
- «Preparar rectificativa» y «Dar la obra por facturada» van en el editor del borrador de la final, que es donde se ve el resultado (`final.outcome`). Si al cerrar llega `prior_invoices_changed`, el editor guarda otra vez el borrador y repite.
- En el borrador de un anticipo se cambian lo cobrado y el texto de la línea; la cantidad y el precio de la línea los pone el servidor.
- Cada borrador de la obra enlaza a los otros borradores sin emitir de la misma obra, con lo que da `GET /api/quotes/{id}/billing`.

### 8.4 Avisos del borrador

Van junto a los totales, en este orden, y salen de códigos del servidor:

| Código | Cuándo | Exige confirmar |
|---|---|---|
| `material_over_limit` | La obra va al 21 % por el material | No |
| `material_near_limit` | Material entre el 35 % y el 40 % | No |
| `extra_vat_due` | La final va al 21 % y hubo fases al 10 % | No |
| `bank_payment_required` | Factura al 10 % | No |
| `exceeds_pending` | Supera lo que queda por facturar (RN-F-11) | Sí, al emitir |

## 9. Emitir

1. «Revisar y emitir» guarda lo que quede pendiente y pide el resumen de emisión.
2. **Si falta algo**, no se abre la hoja: `MissingDataPanel` con cada dato y su «Completar». Los de «Mis datos» llevan a esa pantalla y vuelven; los del cliente abren su hoja; los de la factura llevan el foco al campo.
3. **Si está completo**, la hoja de `docs/02` §Diseño «Confirmación de emisión», con cliente, base, IVA, retención y garantía si las hay, total, lo que se cobra ahora, fecha y vencimiento. En la demostración: «Llevará la marca «Documento de demostración».»
4. Si hay `exceeds_pending`, una casilla sin marcar encima de los botones: «Lo he revisado: facturo 1.000,00 € más de lo que quedaba.» Sin ella, el botón está deshabilitado y dice por qué. Se acepta un importe concreto: si al emitir el exceso es otro, 409 con el resumen nuevo.
5. El botón repite el número: «Emitir factura F-2026-0013». Foco inicial en «Volver». No se emite con Intro desde un campo.

| Resultado | Qué pasa |
|---|---|
| Emitida | Se abre la ficha con el foco en el título y una banda `success`: «Factura F-2026-0013 emitida.» con «Compartir PDF». Si es un anticipo, también «Apuntar el cobro» |
| Ha cambiado el número, la fecha o el exceso (409) | La hoja sigue abierta con los datos nuevos y un aviso arriba: «Mientras tanto se ha emitido otra factura. Esta será la F-2026-0014.» La casilla se desmarca y el foco va al aviso |
| La editó otro dispositivo (409) | Se cierra la hoja; aviso de 07 §5.8 |
| Sin respuesta (red caída) | **No se dice que haya fallado.** «No sabemos si se ha emitido. Lo estamos comprobando.» Se vuelve a leer la factura: si está emitida, su ficha; si no, la hoja otra vez |
| Error del servidor | «No se ha emitido nada ni se ha gastado ningún número. Inténtalo de nuevo.» Solo si el servidor ha respondido con un error |

## 10. Ficha de una factura emitida

```
+--------------------------------------+
| < Facturas                     [Mas] |
| [lock] F-2026-0012                   |
| (Vencida hace 5 dias)                |
| Construcciones Ruiz                  |
| Emitida el 11/11/2026 · Vence el     |
| 11/12/2026                           |
+--------------------------------------+
| Quedan 480,00 €                      |
| Total 1.210,00 € · Cobrado 730,00 €  |
| [*Apuntar cobro*] [Reclamar]         |
+--------------------------------------+
| Cobros                               |
|  20/11/2026  Transferencia  730,00 € |
|                             [Anular] |
| > Lineas e importes                  |
| > Historial                          |
+--------------------------------------+
| [Compartir PDF] [Ver PDF]            |
+--------------------------------------+
```

- **Acción principal según el saldo:** «Apuntar cobro» si queda por cobrar; «Apuntar devolución» si hay que devolver; «Compartir PDF» si no hay nada pendiente.
- **«Más»:** Corregir la factura, Descargar PDF, Ver el presupuesto.
- **Nada es editable.** No hay «Editar» deshabilitado: «Corregir la factura» es el camino, y su pantalla explica por qué.
- **Saldo compartido:** bajo la cifra, «Cuenta junto con R-2026-0002», con enlace.
- **Sustituida:** banda `info`: «Esta factura se sustituyó por la R-2026-0002.» con enlace. Sin acciones de cobro.
- **Garantía:** línea propia en el saldo: «Incluye 500,00 € de garantía, hasta el 16/12/2027.»

### 10.1 Cobros y devoluciones (D6)

Hoja «Apuntar cobro»: importe (viene lo pendiente; con garantía sin vencer, lo que toca ahora), fecha (hoy; no admite futuras) y forma de pago (transferencia, tarjeta, efectivo, Bizum, cheque, ingreso en cuenta), sin ninguna marcada de antemano.

- **Aviso del 10 %,** dentro de la hoja al elegir la forma, sin bloquear:
  - Efectivo: «El 10 % de IVA exige pagar con tarjeta, transferencia, cheque nominativo o ingreso en cuenta. Con efectivo puedes perderlo. Pregunta a tu gestoría.»
  - Bizum: «La norma del 10 % no nombra Bizum, y no está claro si vale. Para ir sobre seguro, usa transferencia o tarjeta, o pregunta a tu gestoría.»
- **De más:** «Quedan 120,00 € por cobrar. Pon esa cantidad o una menor.», con el foco en el importe.
- **Se corta la conexión al apuntarlo** (S10-47): la hoja lee la factura. Si el movimiento está, sigue como si nada; si no, «Se ha cortado la conexión y no se ha apuntado. Inténtalo de nuevo.» Si tampoco puede leerla, no deja repetirlo: el botón pasa a «Comprobar».
- **Devolución:** la misma hoja, con «Hay que devolver 121,00 €» y ese importe puesto.
- **Anular:** hoja sencilla: «Se queda a la vista como anulado, pero deja de contar. Si te equivocaste, apunta después el bueno.» El anulado sigue en la lista, atenuado, con «Anulado el 16/12/2026» en texto y sin tachar el importe como única señal.

### 10.2 Corregir una factura (`/facturas/:id/corregir`, D9)

**Paso 1, qué ha pasado.** Lista de opciones; cada una fija la clase y el tipo, que no se enseñan salvo en «Detalles para la gestoría».

| Opción | Clase | Tipo | Después |
|---|---|---|---|
| Hay un dato mal: cliente, NIF, domicilio o descripción | R4 | Sustitución | Copia de la factura para corregir el dato |
| Me equivoqué en una cantidad o en un precio | R4 | Diferencias | Líneas con su valor correcto |
| He hecho un descuento, me han devuelto material o se ha quitado un trabajo | R1 | Diferencias | Líneas con su valor correcto |
| El IVA está mal | R1 | Sustitución | Se corrigen los datos que lo deciden |
| Esta factura no tenía que existir, o era para otro cliente | R4 | Diferencias | Por el importe entero, en negativo |
| El cliente no me paga, o está en concurso | — | — | No se prepara nada: «Tiene requisitos y plazos propios. Habla con tu gestoría.» |

La correspondencia con R1 y R4 es provisional y va a la lista del asesor fiscal.

**Paso 2, cómo tenía que ser.** El usuario corrige cantidades y precios sobre las líneas originales. El servidor crea una línea por cada cambio, por la diferencia de base: «Alicatado de paredes: de 24 a 20 m²», −128,00 €. Nadie escribe un negativo. Si no hay diferencia, no se crea nada.

**Paso 3, borrador de la rectificativa.** Editor en solo lectura, salvo el motivo (obligatorio, ya escrito a partir de la opción) y la descripción. Para cambiar las cantidades, «Empezar de nuevo», que borra el borrador. Se emite con la misma hoja, que dice además qué pasará con el dinero: «Después habrá que devolver 121,00 €.»

Fase 2.7b, al programarlo: con «Hay un dato mal», los datos del cliente se corrigen en su hoja, porque la nueva los copia al emitirla; la pantalla solo manda la descripción y el texto de las líneas. «Empezar de nuevo» vuelve a «Corregir la factura» de la primera factura que rectifica. «El cliente no me paga» no es una opción del servidor: la añade la pantalla y no manda nada.

Fase 4b (R8-F-03): si no cambia ningún texto, la pantalla lee el cliente y solo prepara la rectificativa si sus datos ya no son los de la factura, corregidos en la hoja o en su ficha; si no puede leerlo, decide el servidor. El borrador de la rectificativa guarda en serie (salir del campo y «Revisar y emitir» no mandan la misma `lock_version` dos veces) y avisa al salir con el motivo sin guardar, como el editor de la factura (R8-F-02 y R8-F-09).

Reglas:

- Copia el destinatario, la vivienda, la inversión y la retención de la original.
- Solo un borrador de rectificativa entre las facturas que comparten saldo; si ya existe, «Corregir» lo abre.
- Una segunda corrección parte de lo que dejó la primera: cada línea guarda cuál corrige, así que no se resta dos veces.
- Un anticipo se corrige por lo cobrado de verdad, con IVA incluido, no por líneas.
- Al sustituir, la nueva hereda el vencimiento; si ya pasó, vence el día en que se emite.
- Una factura sustituida no se corrige: se enlaza la que la sustituye.
- Con garantía, solo por diferencias (ADR-037). Si el error es de un dato, se explica y se remite a la gestoría.
- **El IVA no se sube a un particular** (RN-F-13): si el cambio pasa del 10 % al 21 % y el destinatario es un particular o una comunidad de propietarios, no se prepara la rectificativa. «A un particular no se le puede subir el IVA de una factura ya emitida. Te tocará ingresar a ti 110,00 €. Habla con tu gestoría.»
- Cada factura redondea su propia cuota de IVA. Al quitar entera una factura que ya tenía una rectificativa por diferencias puede quedar un céntimo de IVA entre las dos: es correcto y no se ajusta (E9).
- Rectificar entera la factura completa o la final no devuelve el presupuesto a «aceptado»: sigue «facturado» y no se puede volver a facturar. Hasta el Bloque 11 (`docs/pendientes.md`), se duplica el presupuesto y se factura el nuevo.

El motivo por el que no se puede corregir llega como código, al abrir la pantalla y al crear el borrador:

| `reason` | Qué pasa |
|---|---|
| `draft_exists` | Ya hay un borrador de rectificativa: se abre ese |
| `difference_corrective` | Es una rectificativa por diferencias: se corrige la factura original |
| `guarantee` | Tiene garantía y ese motivo la sustituiría |
| `shared_correction` | Una rectificativa ya la corrigió junto con otras: solo admite cambios por diferencias |
| `vat_increase` | Subiría el IVA a un particular o a una comunidad; `extra_vat` es lo que ingresa el profesional |
| `nothing_to_correct` | Los valores nuevos son los que ya hay, o no queda nada facturado |
| `exceeds_invoiced` | Quitaría más de lo que queda facturado |
| `not_overbilled` | La fase final no está facturada de más (`POST /api/invoices/{id}/overbilling-corrections`) |

### 10.3 Reclamar (RF-FA-14)

Hoja con el texto ya escrito por el servidor, editable, y los botones «Compartir» y «Copiar». Casilla «Adjuntar la factura», marcada, si el navegador admite compartir ficheros. Lo que se edite no se guarda. Plantilla:

> Hola: te escribo por la factura F-2026-0012, del 11/11/2026, que venció el 11/12/2026. Quedan 480,00 € por pagar. Puedes hacer la transferencia a la cuenta ES00 0000 0000 0000 0000 0000. Si ya lo has pagado, no tengas en cuenta este mensaje. Gracias. {nombre comercial o nombre}

El IBAN es el actual de «Mis datos», no el de la copia guardada al emitir (D11): si el profesional cambió de cuenta, la antigua puede estar cerrada (E8). Sin IBAN, se quita la frase de la cuenta. El importe es lo vencido, no todo lo pendiente. Si comparte saldo, se cita la factura que lo lleva en el listado. El texto lleva datos personales: no va a los logs ni a Claude.

### 10.4 Historial (RF-FA-08)

Plegado. Una línea por evento, del más reciente al más antiguo: «16/12/2026, 10:42 · Cobro apuntado con el asistente». El actor se dice solo si no es el usuario desde el formulario. Incluye los de sus rectificativas.

Fase 2.7a: `GET /api/invoices/{id}/history` junta los eventos de la factura y de las emitidas que comparten su saldo (ADR-037), con la factura de la que es cada uno si no es la pedida, la fase, el tipo de corrección y la forma de pago. Se pide al abrir el plegable. Un borrador solo enseña los suyos.

## 11. PDF y exportación

### 11.1 PDF de la factura

Base en 07 §10 y cambios en 07 §10.7. Se precisa:

| Aspecto | Regla |
|---|---|
| Rótulo | «FACTURA» o «FACTURA RECTIFICATIVA», filete en tinta. Un anticipo o una certificación lo dicen debajo, en pequeño |
| Borrador | Marca «BORRADOR», sin número: «Sin número hasta que se emita» |
| De / Para | De las copias guardadas al emitir, también el contacto y el IBAN (D11) |
| Fechas | De expedición, de vencimiento y, si es otra, de operación |
| Final | Los trabajos realizados y, debajo, una línea por factura anterior: «A deducir: factura F-2026-0009 de 02/11/2026» |
| Totales | Base, tipo y cuota, total; después, si las hay, «Retención IRPF 15 %», «Garantía 5 %, hasta el 16/12/2027» y «A pagar ahora» en grande. En una rectificativa, «Total menos retención»: puede que ya esté cobrada o que haya que devolver |
| Inversión | Cuota 0,00 € y «Inversión del sujeto pasivo, art. 84.Uno.2.º f) de la Ley 37/1992 del IVA» |
| Pago | Vencimiento e IBAN, en grupos de cuatro; si no hay nada que cobrar, sin IBAN. Al 10 %: «Para aplicar el 10 % de IVA, el pago tiene que hacerse con tarjeta, transferencia, cheque nominativo o ingreso en cuenta (Real Decreto-ley 29/2026).» |
| Rectificativa | Facturas que rectifica, con fecha, motivo y si es por diferencias o por sustitución; en esta, la base y la cuota rectificadas |
| Verifactu | Nada: ni QR ni frase, hasta el Bloque 12. Queda libre su sitio, 40 × 40 mm, encima del pie de la primera página, también si está llena |
| Lo interno | No salen «trabajo adicional», «es material» ni el aviso de IVA por ingresar |
| Fichero | `F-2026-0013.pdf`; un borrador, `borrador-factura.pdf` |

Compartir y descargar son los de 07 §6, sin hoja de confirmación: una emitida no cambia al compartirla. Un borrador se puede ver, pero no compartir ni descargar: su PDF no es una factura y podría confundirse con una. Servirlo como `inline` no impide guardarlo desde el navegador; lo protegen la marca «BORRADOR» y que no lleva número.

### 11.2 Exportar el libro (RF-FA-09, D10)

Hoja desde el listado: periodo (trimestre en curso, anterior u otro año y trimestre, o entre dos fechas) y formato (Excel, primario, o CSV). Enseña cuántas facturas entran antes de descargar. Por fecha de expedición; solo emitidas con la app, sin borradores ni histórico.

| Columnas |
|---|
| Número · Fecha de expedición · Fecha de operación · Clase (F1, R1, R4) · NIF del cliente · Cliente · Descripción · Base · Tipo de IVA · Cuota · Inversión del sujeto pasivo · Retención (%) · Retención · Total · Rectifica a · Por sustitución o diferencias · Base rectificada · Cuota rectificada |

- **Periodo:** sin fechas, el trimestre en curso en España; con ellas, los dos días incluidos. No se recorta: con más de 5.000 facturas se pide un periodo más corto, porque un libro a medias daría una cifra falsa.
- **Sin suscripción** también se exporta y se ve el PDF (RN-12).
- **Totales:** en Excel, una fila al final, con valores ya calculados y no con fórmulas. Una rectificativa por sustitución suma su base menos la rectificada, como en lo facturado (ADR-017): sumar la columna «Base» sin más contaría dos veces. La retención, igual. Si hay alguna, una nota debajo lo explica.
- **CSV:** UTF-8 con BOM, `;` como separador y coma decimal, que es lo que abre bien un Excel en español. Sin fila de totales.
- **Textos peligrosos:** uno que empiece por `=`, `+`, `-`, `@`, tabulador o retorno se escribe con un apóstrofo delante. En Excel, además, los textos se guardan como texto, nunca como fórmula. Los importes son números y no pasan por esa regla, aunque sean negativos.
- **Importes:** de `Decimal`, sin pasar por `float` en nuestro código. `XlsxWriter` escribe las cifras del `Decimal` tal cual, comprobado en la 2.5 leyendo el fichero de vuelta. Sus anotaciones no admiten `Decimal`, así que una versión nueva podría cambiarlo: la prueba lo detectaría.
- **Nombre:** `facturas-2026-T4.xlsx`; un año entero, `facturas-2026.xlsx`; otro periodo, `facturas-2026-10-01-a-2026-10-31.xlsx`; en la demostración, `facturas-2026-T4-DEMOSTRACION.xlsx` y una primera fila en Excel que lo dice.

## 12. Agente y chat

### 12.1 Tarjetas (D5)

La `ProposalCard` de 07 §8, con los mismos estados. Botón `primary`, nunca `fiscal`: ninguna confirma una emisión.

| Herramienta | Título | Contenido | Al confirmar |
|---|---|---|---|
| `proponer_factura` | «Preparar la factura final para Ana Gil» | Cliente, presupuesto, fase, líneas, totales y avisos. «Se guarda como borrador: no se emite.» | «Borrador de factura creado» y «Revisar y emitir», que abre el editor |
| `proponer_rectificativa` | «Corregir la factura F-2026-0012» | Motivo, cambios línea a línea, diferencia y qué pasará con el saldo. Misma frase | «Borrador de rectificativa creado» y «Revisar y emitir» |
| `proponer_cobro` | «Apuntar un cobro de 480,00 €» | Factura, cliente, importe, fecha, forma y lo que quedará pendiente, con el aviso de efectivo o Bizum | «Cobro apuntado» y «Ver la factura» |

Si el borrador se borró después: «Ese borrador ya no existe.», sin enlace.

El backend de las tres herramientas se hizo en la fase 2.8b, con el alcance y las reglas de ADR-018 («Precisiones de la fase 2.8b»): la factura sin líneas adicionales ni garantía, la rectificativa sin el motivo del IVA y el cobro sin importe por lo que vence ya. La API devuelve en `PendingActionOut` los campos `invoice`, `correction` y `payment`, y en `result`, `exists` e `invoice_id`.

Las tarjetas se hicieron en la fase 2.8c. Lo decidido al programarlas:

- Es la misma `ProposalCard`, con un cuerpo por herramienta. La SPA solo acepta la carga de la herramienta de la propuesta, y solo si la entiende; si no, la tarjeta dice «Esta propuesta ya no está disponible.» y no tiene botones.
- Mientras confirma: «Creando…» en la factura y la rectificativa, y «Apuntando…» en el cobro. Si falla: «No se ha podido crear el borrador…» o «No se ha podido apuntar el cobro…», siempre con «No se ha guardado nada».
- La nota del cobro: «Se apunta al confirmar. Si te equivocas, lo anulas desde la factura.»
- Factura: «Factura suelta» si no viene de un presupuesto, con el origen de cada precio y la frase «El IVA puede cambiar cuando digas en el borrador para quién es la obra.» (la suelta nace al tipo general). Con dos borradores (D8), cada uno con su total, como «Borrador 1 de 2»; al confirmar, «2 borradores de factura creados», sin sumar los totales, y «Revisar y emitir» abre el primero, que enlaza al otro (§8.3).
- Rectificativa: el motivo, lo que ha pasado y cada cambio como «Punto de luz: era 3 × 45,00 €; tiene que ser 2 × 45,00 €.» (o «no se hizo»). Sin cambios de líneas, «Se anula entera, por el importe completo.» o «Se corrigen los datos de la factura; los importes no cambian.». El total se llama «Diferencia» en una por diferencias y «Total de la que la sustituye» en una por sustitución; la SPA no calcula la diferencia de esta última (RN-02). Lo que pasará con el saldo usa las frases de la hoja de emisión (§9).
- Cobro: si no queda nada, «Con este cobro, la factura queda cobrada.»; el aviso de efectivo o Bizum es el de la hoja de cobro (§10.1), sin bloquear el botón.
- Un presupuesto creado por el agente que ya no existe dice «Ese presupuesto ya no existe.», también sin enlace.

Arreglos de la revisión de seguridad del Bloque 8 (fase 3, 18/12/2026):

- S8-01: todo lo firmado que acaba en el borrador sale en la tarjeta, como el asunto del presupuesto (S7-02). Cada borrador de la carga lleva su descripción (el asunto del PDF y la `DescripcionOperacion` del registro de alta), que en la factura suelta escribe el modelo y en la de un presupuesto es su asunto; la tarjeta la enseña como «Asunto: …» y, como va en los borradores firmados, al confirmar se compara con lo que sale. La carga sube al formato 2 en la factura y en la rectificativa: una propuesta anterior no se entiende y no se confirma. Una prueba exige que cada dato firmado para volver a preparar la factura tenga su sitio en la tarjeta y que el borrador creado sea el que enseñaba.
- S8-02: la rectificativa de un anticipo por cantidad o por trabajo cambiado no cambia ninguna línea, pero sí el importe. La carga lleva lo facturado hoy y lo cobrado de verdad (`advance`), y la tarjeta dice «Del anticipo se facturaron 500,00 €; lo cobrado de verdad es 400,00 €.», nunca «los importes no cambian».

### 12.2 Enlaces del chat (RF-CO-03)

Las fuentes que son una factura emitida o un presupuesto enlazan a su pantalla (`/facturas/:id`, `/presupuestos/:id`), con el chevron y el subrayado del documento del histórico y sin su insignia. Los clientes siguen sin enlace, porque no tienen vista. Hecho en la fase 2.8a; CA-CH-25 de `docs/06` ya lo recoge.

### 12.3 Facturas en la búsqueda (ADR-007, «Bloque 8»)

`buscar_trabajos_similares` encuentra también las facturas completas y finales emitidas con la app, como `f1`, igual que `listar_facturas`. Una obra presupuestada y facturada con la app sale dos veces, como presupuesto y como factura, sin agrupar; la factura que viene de un presupuesto lleva su referencia (`presupuesto: p1`), para que el modelo sepa que son la misma obra (Borja, 17/12/2026, fase 2.8a).

## 13. Accesibilidad y uso con una mano

Se aplica 07 §11. Lo propio de este bloque:

- El candado lleva texto («Emitida») para lectores de pantalla; el borde doble del botón fiscal no es la única señal.
- En la hoja de emisión, el resumen es una lista de definiciones (`<dl>`) y el botón deshabilitado tiene su motivo asociado.
- Al cambiar el número con la hoja abierta, el aviso es `role="alert"` y recibe el foco: es información que cambia lo que se va a confirmar.
- Los importes negativos se leen como «menos»; nunca van solo en rojo ni entre paréntesis. `SignedAmount` da al lector la frase entera («menos 15,00 €») y pinta el signo menos tipográfico, no el guion. La retención y la garantía se restan; en una rectificativa por diferencias llegan negativas, salen igual y se suman (fase 4b, R8-F-04 y R8-F-06).
- «Por devolver» y «Por cobrar» se distinguen por el texto, no por el signo.
- La banda de la demostración está en el orden de lectura, después del enlace de salto, y no tapa el foco (2.4.11).
- Pares de color: los de `issued` ya están medidos en `docs/02` (10,69:1 y 13,11:1 en claro). No hay tokens nuevos. No se pone texto `primary` sobre `issued-bg` sin medirlo antes en la 2.6.

### 13.1 Auditoría en navegador (fase 2.9c, 17/12/2026)

Chromium con axe-core, con el build de la SPA y la API con datos en memoria, a 360 px, a 320 px en oscuro con movimiento reducido y a 1280 px. Pantallas: listado, nueva, borradores (uno con cliente y concepto largos sin espacios, y una final), ficha de una certificación cobrada en parte, de una vencida, de una rectificada y de su rectificativa, corregir, facturar un presupuesto (nuevo y por fases), PDF de una emitida y de un borrador, y «Mis datos», en la cuenta normal y en la demostración. Hojas: emitir, cobro, reclamar, exportar, entrar en la demostración y el menú de la ficha.

- Sin infracciones de WCAG 2.2 AA, un solo `h1`, sin desplazamiento horizontal ni texto recortado, y objetivos de 44 × 44 px a 360 px, en todas.
- Los únicos avisos son los tres de buenas prácticas del chat, ya apuntados para el Bloque 11.
- Solo la barra inferior es fija; la banda de la demostración y la cabecera se van con el desplazamiento, así que a 320 × 640 queda sitio para el contenido.
- Criterio de terminado, desde la interfaz y a 360 px: en la cuenta normal el borrador no ofrece emitir y la API lo rechaza (403 `emision-solo-en-demostracion`); en la demostración, el presupuesto aceptado pasa por «Facturar» y «Todo de una vez» a un borrador, se emite, se comparte su PDF (menú sustituido: Chromium sin ventana no tiene `navigator.share`) y se cobra entero, y el listado la da por «Cobrada» y el presupuesto por «Facturado».
- Visto sin tocar: a 320 px, el botón de emitir parte el número por el guion («F-» / «2026-0004»). Arreglado en la fase 4b (R8-F-07): el número va en un bloque (`inline-block`) que baja entero a la línea siguiente; solo se parte si ni solo cabe, con una serie de 10 caracteres, para no desbordar.

## 14. Microcopias

Claves `invoices.*`, `payments.*`, `profile.*` y `demo.*`. Las que ya se han escrito arriba valen como texto final. El resto:

| Situación | Texto |
|---|---|
| Falta para emitir | «Falta esto para poder emitirla» |
| `issuer_name`, `issuer_tax_id`, `issuer_address` | «Tu nombre», «Tu NIF», «Tu domicilio» |
| `recipient_tax_id`, `recipient_address` | «El NIF del cliente», «El domicilio del cliente» |
| `description`, `lines` | «Qué trabajo es», «Al menos una línea» |
| `recipient_type`, `dwelling_over_two_years` | «Para quién es la obra», «Si la vivienda tiene más de dos años» |
| Material cerca | «El material es el 36 % de la base. Si pasa del 40 %, toda la obra irá al 21 %.» |
| Material superado | «El material es el 50 % de la base. Con más del 40 %, toda la obra va al 21 %.» |
| IVA por ingresar | «La obra acaba al 21 % y ya facturaste una parte al 10 %. No se puede subir lo ya facturado: tendrás que ingresar tú 110,00 € de IVA. Habla con tu gestoría.» |
| Supera lo presupuestado (completa) | «Esta factura supera lo presupuestado en 3.000,00 €.» |
| Supera lo pendiente (fase) | «Quedan 3.000,00 € por facturar; esta fase lo supera en 1.000,00 €.» |
| Facturado de más | «Has facturado 1.000,00 € más de lo que has hecho. En lugar de una factura final, hace falta una rectificativa.» |
| NIF bloqueado | «No se puede cambiar: ya has emitido facturas con este NIF. Si ha cambiado, habla con tu gestoría.» |
| Serie en el histórico | «Ya tienes facturas importadas con la serie F de 2026, como la F-2026-0031. Para no repetir números, usa otra.» |
| Serie fijada | «Ya has emitido facturas con esta serie en 2026. Podrás cambiarla en enero.» |
| Espacio cambiado | «Has cambiado de espacio en otra pestaña. Recarga esta para seguir.» |
| Cobro guardado | «Cobro apuntado. Quedan 120,00 €.» o «Cobro apuntado. Factura cobrada.» |
| Fecha futura | «La fecha no puede ser posterior a hoy.» |
| Solo lectura (RN-12) | «Tu suscripción ha terminado. Puedes ver, descargar y exportar tus facturas, pero no crear ni cobrar.» |

## 15. Componentes

| Componente | Cambio |
|---|---|
| `BaseButton` | Variante `fiscal` |
| `BaseBadge` | Iconos `lock`, `circle`, `return`, `minus` |
| `ConfirmSheet` | Variante fiscal: cabecera en tinta y botón `fiscal` |
| `AppHeader` (sale de `App.vue`) | «Más» por debajo de 640 px y banda de la demostración |
| `components/editor` | Lo común de los borradores con líneas. En la fase 2.6 se copió de presupuestos, porque la línea de factura no tiene id, precio de referencia ni propuesta del catálogo, y el precio es obligatorio. **Se extrajo antes de la fase 5 del Bloque 9b (26/12/2026)**, sin cambiar el comportamiento: `useDocumentDraft` (guardado automático, reintentos, conflicto y «Deshacer»; cada documento pone qué manda y qué vuelca), `lineForm` (campos y validación), `LineCard` y `LinesSection` (lo propio entra por ranuras), `useLineCards` (tarjeta abierta y foco), `useLeaveGuard` y `LeaveSheet`, `DraftStatus`, `SaveDraftButton` («Guardar» y su confirmación, 30/12/2026), `SaveErrorAlert`, `DocumentTotals` y `StickyTotal` |
| `components/list` | Lo común de los listados (26/12/2026): `useCursorList` (páginas por cursor), `useListQuery` (filtro y búsqueda en la URL), `ListSearch`, `FilterChips` y `ListResults` (recuento, esqueleto, fallos, vacíos y «Ver más») |
| Borrador de factura y de rectificativa | Comparten `useIssueFlow`, `IssueBar` e `IssueAlerts` (26/12/2026). Los datos del borrador están en `InvoiceDataFields`, y las fases de la obra, en `useInvoicePhase` e `InvoicePhaseAlerts` |
| `MissingDataPanel` | Sale de `features/quotes` a `components`; recibe los textos por código |
| `ProposalCard` | Contenido según la herramienta |
| Nuevos en `features/invoices` | `InvoiceTotals`, `BalancePanel`, `IssueSheet`, `PaymentSheet`, `ReminderSheet`, `ExportSheet`, `CorrectionForm`, `QuoteBillingView`. Fase 2.7a: el saldo se quedó en la ficha; además, `InvoiceMovements` (lista y anular), `InvoiceHistory` y `CustomerChangeSheet`. Fase 2.7b: la corrección se reparte en `CorrectionView` (pasos 1 y 2) y `CorrectiveEditor` (paso 3) en vez de `CorrectionForm`, y `SignedAmount` lee «menos» en los importes negativos |
| `useCustomerChoice` (`features/customers`, fase 2.7a) | Buscar o crear el cliente con el combobox; lo usan el alta de una factura suelta y «Cambiar de cliente» |
| Nuevos en otras | `CustomerSheet` (`features/customers`), `ProfileView` (`features/profile`), `useSpace` (`features/demo`) |

## 16. Criterios de aceptación

Prefijo CA-FA. Entre paréntesis, la fase que los cumple en la interfaz.

**Base (2.6)**
- CA-FA-01. A 360 px la cabecera enseña Chat, Presupuestos, Facturas y «Más» en una línea, sin desplazamiento horizontal.
- CA-FA-02. «Mis datos» guarda con botón; solo el nombre es obligatorio y los datos para emitir lo dicen en su etiqueta.
- CA-FA-03. Con facturas emitidas, el NIF es de solo lectura, con su motivo asociado.
- CA-FA-04. Si la serie choca con el histórico del año, se ve el aviso con un número de ejemplo y «Usar» con la propuesta.
- CA-FA-05. La hoja del cliente guarda nombre, NIF y domicilio, dice qué no cambia y, con un NIF repetido, no guarda ni da el nombre del otro cliente.
- CA-FA-06. En la demostración, la banda está en todas las pantallas con sesión y «Salir» vuelve a la cuenta normal.
- CA-FA-07. Al entrar o salir no queda en pantalla, en memoria ni en `sessionStorage` ningún dato del otro espacio.
- CA-FA-08. Con 409 `espacio-cambiado` no se guarda nada y la pestaña ofrece recargar.
- CA-FA-09. En la cuenta normal, «Emitir factura» está deshabilitado con su motivo y el enlace a la demostración; el resto del borrador se puede editar.

**Listado y borrador (2.6)**
- CA-FA-10. El aviso de vencidas da el número de facturas y el importe vencido, y lleva al filtro.
- CA-FA-11. Con facturas vencidas, el chat vacío enseña el aviso con enlace.
- CA-FA-12. Dos facturas con el mismo saldo enseñan lo pendiente solo en una.
- CA-FA-13. Un borrador tiene borde discontinuo y «Borrador de factura», sin número en ningún sitio.
- CA-FA-14. Una emitida tiene candado con texto accesible, borde continuo y fondo `issued-bg`.
- CA-FA-15. Las cuatro opciones de «Para quién es la obra» salen también en el presupuesto, y la del dueño de una vivienda alquilada pregunta la antigüedad.
- CA-FA-16. No hay selector de tipo de IVA; «¿Por qué?» explica el resultado.
- CA-FA-17. La inversión solo se ofrece con una empresa; la garantía, solo en la completa y en la final.
- CA-FA-18. La retención va vacía y ofrece el último porcentaje sin aplicarlo.
- CA-FA-19. La SPA no calcula importes (probado con un servidor que devuelve otros distintos de cantidad × precio).
- CA-FA-55. «Guardar» está siempre a la vista en el borrador de factura y en el de rectificativa, guarda al momento y lo confirma con «Guardado»; si no puede, dice por qué junto al botón (Borja, 30/12/2026). Se apaga mientras se emite y mientras no se sepa si se emitió. En la rectificativa, un envío sin respuesta se repite antes de confirmar, aunque el texto vuelva a ser el de antes: pudo llegar al servidor.

**Emisión (2.6)**
- CA-FA-20. Si falta un dato no se abre la hoja: se ve la lista, y cada «Completar» lleva al campo, a «Mis datos» o a la hoja del cliente.
- CA-FA-21. La hoja tiene el foco en «Volver», repite el número en el botón y no se confirma con Intro desde un campo.
- CA-FA-22. Con `exceeds_pending`, no se puede emitir sin marcar la casilla.
- CA-FA-23. Si cambia el número, no se emite: la hoja enseña el nuevo, desmarca la casilla y lleva el foco al aviso.
- CA-FA-24. Con la red caída a mitad, la pantalla comprueba la factura antes de decir nada y no ofrece emitir otra vez hasta saberlo.
- CA-FA-25. Un doble toque emite una sola factura.

**Fases (2.7)**
- CA-FA-26. «Facturar» es el primario de un presupuesto aceptado o facturado en parte.
- CA-FA-27. Una fase que no se puede preparar se ve deshabilitada con su motivo.
- CA-FA-28. El anticipo pide solo lo cobrado y enseña la base y la cuota del servidor.
- CA-FA-29. La certificación enseña por línea lo presupuestado, lo certificado y lo que queda.
- CA-FA-30. La final precarga también los trabajos adicionales ya certificados y cita cada factura que resta.
- CA-FA-31. Si lo hecho es menos que lo facturado, el primario es «Preparar rectificativa»; si es igual, «Dar la obra por facturada».
- CA-FA-32. Con líneas de dos tipos se avisa antes de crear los dos borradores, y cada uno enlaza al otro.

**Ficha, cobros y corrección (2.7)**
- CA-FA-33. La acción principal depende del saldo: cobro, devolución o compartir.
- CA-FA-34. La hoja del cobro propone lo pendiente, no marca la forma de pago y no admite una fecha futura.
- CA-FA-35. En una obra al 10 %, efectivo y Bizum enseñan cada uno su aviso y dejan guardar.
- CA-FA-36. Un cobro de más se rechaza con lo que queda y el foco en el importe.
- CA-FA-37. Un cobro anulado sigue en la lista con el texto «Anulado el…» y no suma.
- CA-FA-38. Tras una rectificativa a la baja de una factura cobrada, se lee «Hay que devolver…» y la acción principal es «Apuntar devolución».
- CA-FA-39. «Corregir la factura» pregunta qué ha pasado en lenguaje llano; R1 y R4 solo salen en «Detalles para la gestoría».
- CA-FA-40. El usuario escribe el valor correcto; la línea de diferencia la da el servidor.
- CA-FA-41. Un impago no prepara nada y remite a la gestoría; subir el IVA a un particular, tampoco.
- CA-FA-42. La reclamación es editable, usa lo vencido y solo sale de la app si el usuario comparte o copia.
- CA-FA-43. El historial dice qué se hizo con el asistente.
- CA-FA-44. La exportación enseña cuántas facturas entran antes de descargar.

**PDF y exportación (2.5, con pruebas del servidor)**
- CA-FA-45. El PDF de una emitida es igual antes y después de cambiar los datos del profesional y del cliente.
- CA-FA-46. El PDF no lleva QR ni menciona VERI\*FACTU.
- CA-FA-47. Al 10 %, dice las formas de pago; con inversión, la mención legal y cuota cero.
- CA-FA-48. Un borrador lleva «BORRADOR», no lleva número y no se puede compartir ni descargar.
- CA-FA-49. Un cliente llamado `=HYPERLINK(…)` no se ejecuta como fórmula en el CSV ni en el Excel.
- CA-FA-50. Con una rectificativa por sustitución, el total del Excel coincide con lo facturado del chat en el mismo periodo.

**Agente (2.8)**
- CA-FA-51. Confirmar una factura o una rectificativa crea el borrador; ninguna tarjeta usa el botón fiscal ni emite.
- CA-FA-52. Un importe que el usuario no ha escrito en la conversación no llega a una propuesta de anticipo ni de cobro.
- CA-FA-53. Si el borrador creado ya no existe, la tarjeta lo dice y no enlaza.
- CA-FA-54. Las fuentes que son facturas o presupuestos enlazan a su pantalla; las de clientes, no.

## 17. Lo que se ha decidido al escribir esto

La propuesta 02 no lo decía y hace falta para programar. Está escrito arriba con la opción recomendada. Borja confirmó E1 a E5 el 16/12/2026, E6 y E7 el 17/12/2026, y E8 a E10 el 22/12/2026, al cerrar el bloque.

| # | Decisión | Fase |
|---|---|---|
| E1 | El espacio (cuenta normal o demostración) vale para toda la sesión, y cada escritura comprueba que la pestaña está en el mismo (§6.2) | 2.1 |
| E2 | En la demostración se gasta el límite de IA de la cuenta normal (§6.2) | 2.1 |
| E3 | «Dar la obra por facturada» cuando no queda nada que facturar, sin emitir una factura de 0,00 € (§8.3). Añade el evento `quote_billing_closed` (ADR-035) | 2.3 |
| E4 | Las rectificativas por diferencias las calcula el servidor a partir del valor correcto, y el borrador no se edita línea a línea (§10.2) | 2.4 |
| E5 | Una factura con garantía no se corrige por sustitución (§10.2, ADR-037) | 2.4 |
| E6 | Un borrador de factura se ve, pero no se comparte ni se descarga (§11.1) | 2.5 |
| E7 | En móvil, «Documentos» pasa dentro de «Más» hasta el menú del Bloque 10 (§3.2) | 2.6 |
| E8 | La reclamación usa el IBAN actual de «Mis datos», no el de la factura emitida (§10.3) | 4 |
| E9 | El céntimo de IVA que puede quedar al quitar entera una factura ya corregida no se ajusta (§10.2) | 4 |
| E10 | Un presupuesto no se envía sin «Mis datos»; basta el nombre (07 §6.3). Antes solo se avisaba | 4c |

**Qué documentos cambian después.** El modelo de datos (§4.5 del plan y `docs/02` §5.2) se actualiza con la migración 0021, en la fase 2.1; ADR-024 y ADR-025, con la entrada en la demostración, en la misma; el flujo de emisión (`docs/02` §7), en la 2.2, con la migración 0022.
