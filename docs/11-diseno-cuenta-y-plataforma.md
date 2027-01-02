# Diseño de la cuenta, el pago y la plataforma (Bloque 10, fase 1)

> Amplía §Diseño de [`02-arquitectura.md`](./02-arquitectura.md), que sigue mandando en paleta, tipografía, componentes y accesibilidad general: aquí solo se escribe lo que añade el Bloque 10. Alcance, decisiones D1 a D12 y reparto en 20 fases, en la [propuesta 04](./propuestas/04-bloque-10-cuenta-pwa-y-produccion.md). Requisitos: RF-AC-01 a RF-AC-06, RF-CF-01, RF-CF-03, RF-CF-04, RF-CM-02, RF-MO-01 a RF-MO-04, RF-PG-01 a RF-PG-04, RF-SA-01 a RF-SA-07, RF-UC-01, RF-UC-02, RN-12, RN-13, RNF-01, RNF-02, RNF-09 a RNF-11. Fuera: catálogos de proveedor (fase 13, con su propio cambio de requisitos) y todo lo que no tiene pantalla, que está en los ADR 014, 016, 025, 027, 028, 031, 038 y 039.

Los puntos marcados **K1 a K28** son decisiones que se han tomado al escribir este diseño y los ADR de la fase 1, y que Borja confirmó el 27/12/2026 (apartado 14). Cada fase puede ajustar el detalle de su pantalla; si cambia algo de aquí, se corrige en el mismo PR.

## 1. Decisiones que conviene conocer

1. **La cuenta no estorba al trabajo.** Todo lo de este bloque vive en Ajustes. El chat, los presupuestos y las facturas no ganan ningún paso, salvo el aviso de IA, una vez.
2. **Cancelar y cerrar no se parecen.** Cancelar la suscripción está en «Suscripción» y es un botón normal. Cerrar la cuenta está al final de «Tus datos», pide la contraseña y dice qué se borra y qué día (D2, [ADR-039](./adr/ADR-039-exportacion-y-borrado-de-una-cuenta.md)).
3. **Solo lectura no es un error.** La app abre y enseña todo. Los botones de crear y emitir siguen a la vista, deshabilitados y con su motivo, y «Exportar mis datos» está siempre a mano.
4. **El servidor dice en qué estado está la cuenta.** La SPA no deduce nada de la respuesta de Stripe ni de una fecha: pinta el modo de acceso que llega en la sesión (apartado 2).
5. **Lo que no revela nada, lo dice igual siempre.** Registro, acceso y recuperación responden lo mismo exista o no el email. Los textos lo asumen: «Si hay una cuenta con ese email, te hemos enviado un enlace».
6. **La superadministración es otra aplicación.** Página, sesión, cookie y código aparte. Nada del JavaScript de un cliente la menciona (D7, [ADR-031](./adr/ADR-031-zona-superadministracion.md)).
7. **Textos por código**, como en 05 a 10. Los importes, las fechas y los porcentajes llegan calculados de la API.

## 2. Qué necesita cada pieza del servidor

No fija la forma del JSON; es la información que hace falta. Los tipos de error nuevos sí se fijan aquí (`/problemas/<código>`, RFC 9457).

| Pieza | Fase | Información |
|---|---|---|
| Sesión | 2, 8 y 10 | `access`: modo (`full`, `pending_payment`, `read_only`), motivo (`payment_failed`, `subscription_ended`, `closing`) y fecha límite. En periodo de gracia el modo es `full` con motivo `payment_failed` y la fecha en que pasará a solo lectura. Además, si falta aceptar el aviso de IA y si el primer arranque está hecho |
| Consumo de IA | 2 | `GET /api/usage`: porcentaje usado, si está cerca del límite, si se ha alcanzado, fecha de renovación, y tokens usados y límite, en la unidad de ADR-028 |
| Aviso de IA | 2 | Versión vigente, y versión y fecha que aceptó el usuario |
| Contraseña | 3 | Cambiarla con la actual; pedir el enlace; fijar la nueva con el enlace |
| Segundo factor | 4 | Preparar (clave en texto y matriz del QR), activar con contraseña y código, códigos de recuperación una sola vez, desactivar, y cuántos códigos quedan |
| Sesiones | 4 | Por sesión: navegador, sistema, última actividad y si es esta. Cerrar una o todas las demás |
| Exportación | 7 | Estado (`preparing`, `ready`, `failed`, `expired`), tamaño, cuándo caduca, y la descarga |
| Proveedores | 7a | Ficha con el número de sus compras, edición, fusión (`POST /api/suppliers/{id}/merge`, donde `id` es el que se queda) y borrado, todas con `lock_version` |
| Cierre de cuenta | 8 | Pedirlo con la contraseña, fecha de borrado, y anularlo |
| Demostración | 9 | Cargarla y vaciarla, con su progreso |
| Suscripción | 10 | Estado, precio con y sin IVA, próximo cobro o fecha de fin, y las direcciones de pago y del portal, creadas al pulsar |
| Textos legales | 11 | Texto y versión de condiciones, privacidad y aviso de IA |

| Código | HTTP | Cuándo |
|---|---|---|
| `aviso-de-ia-pendiente` | 403 | Usar la IA (chat, dictado, subir, reintentar o rescatar un documento) sin haber aceptado el aviso vigente |
| `aviso-de-ia-cambiado` | 409 | Aceptar una versión del aviso que ya no es la vigente: la pestaña tiene que recargarse |
| `demasiados-intentos` | 429 | Acceso, segundo factor o recuperación bloqueados por intentos; lleva `Retry-After`. Igual exista o no el email |
| `segundo-factor-incorrecto` | 422 | Código que no vale, caducado o ya usado. No es un 401: la sesión, si la hay, sigue valiendo |
| `segundo-factor-caducado` | 401 | Pasaron 5 minutos desde la contraseña, o van 5 fallos: hay que empezar otra vez |
| `segundo-factor-cambiado` | 409 | La pestaña va por detrás: ya está activado o ya está quitado |
| `sesion-no-encontrada` | 404 | Cerrar una sesión que ya no está o que es de otra persona |
| `contrasena-del-registro-incorrecta` | 422 | Al verificar el email con una contraseña que no es la de ese registro |
| `contrasena-actual-incorrecta` | 422 | Al cambiar la contraseña, tocar el segundo factor o cerrar la cuenta |
| `enlace-no-valido` | 400 | El de la verificación, que ya existe, también para la recuperación: usado o caducado |
| `exportacion-en-curso` | 409 | Ya se está preparando una |
| `limite-de-exportaciones` | 429 | Más de 3 en un día (K12) |
| `cuenta-en-cierre` | 403 | Escritura en una cuenta con el cierre pedido. Mismo trato que `suscripcion-inactiva`, con otro texto |
| `pago-pendiente` | 403 | Cualquier ruta de la app antes del primer pago, salvo pagar, la contraseña, las sesiones y cerrar la cuenta |
| `proveedor-con-compras` | 409 | Borrar un proveedor que tiene compras: se ofrece fusionarlo |
| `fusion-no-valida` | 422 | Fusionar un proveedor consigo mismo |

## 3. Menú completo (fase 2)

Por debajo de 640 px no cambia: **Chat · Presupuestos · Facturas · Más**. Desde 1024 px, la cabecera enseña todo y «Más» desaparece (K14).

| Anchura | A la vista | En «Más» |
|---|---|---|
| < 640 px | Chat, Presupuestos, Facturas | Documentos, Compras, Catálogo, Mis datos, Ajustes, Demostración, Cerrar sesión |
| 640 a 1023 px | Chat, Presupuestos, Facturas, Documentos | Compras, Catálogo, Mis datos, Ajustes, Demostración, Cerrar sesión |
| ≥ 1024 px | Chat, Presupuestos, Facturas, Documentos, Compras, Catálogo y un menú «Cuenta» | En «Cuenta»: Mis datos, Ajustes, Demostración, Cerrar sesión |

- «Cerrar sesión» sale de la cabecera del chat, donde a 320 px desplazaba la página (CA-CH-38), y queda en un solo sitio.
- Antes de cerrar la sesión, la pantalla abierta puede guardar o preguntar, como al salir por un enlace. Si se decide seguir en ella, la sesión no se cierra.
- Si el servidor no confirma el cierre (sin red, error o más de 8 s), la app borra lo que tenía en pantalla y va al acceso, pero avisa de que la sesión puede seguir abierta y lo reintenta: con un botón, al volver la conexión y al abrir la app. Hasta que se confirme, no abre esa sesión en ese navegador. La marca `kapataz.logoutPending` se guarda en el dispositivo, sin datos de nadie.
- El enlace a los avisos importantes (apartado 9) no va en el menú: es una banda.

## 4. Ajustes (`/ajustes`)

```
+--------------------------------------+
| Ajustes                              |
| Uso de la IA este mes                |
| [##########------------]  42 %       |
| Se renueva el 1 de enero             |
|--------------------------------------|
| Apariencia                           |
| (o) Como el sistema ( ) Claro        |
| ( ) Oscuro                           |
|--------------------------------------|
| Seguridad                          > |
| Suscripción                        > |
| Tus datos                          > |
| Cómo usa Kapataz la IA             > |
| Condiciones y privacidad           > |
|--------------------------------------|
| Versión 3f2a91c                      |
+--------------------------------------+
```

- **Uso de la IA (D5):** barra con el porcentaje en texto, «Se renueva el 1 de {mes}» y, debajo en pequeño, «{usados} de {límite} tokens». Al 80 %, tono warning con «Te queda poco». Al 100 %, el texto de «IA agotada» de `docs/02`. La demostración enseña el mismo dato, porque comparten límite, y lo dice.
- **Apariencia:** tres opciones. Se guarda en el dispositivo, no en la cuenta: no es un dato personal y cada pantalla puede querer una. Se aplica antes de pintar, sin destello.
- Cada fila que aún no exista no se enseña: «Suscripción» aparece en la fase 11 y «Tus datos», en la 7.
- La versión es el commit hasta la 1.0.0 (ADR-032).

### 4.1 Aviso de IA (RNF-01, S6-13)

El texto es el de `docs/02`, «Microcopias clave». Sale como hoja la primera vez que se va a usar la IA, en el chat o al subir un documento, y no se puede usar sin aceptarlo; el resto de la app sí. Se guarda la versión y la fecha por usuario. Si el texto cambia de versión, vuelve a salir. Se relee en Ajustes. Lo exige el servidor (403 `aviso-de-ia-pendiente`), no solo la pantalla, y también para dictar, reintentar y rescatar un documento. Aceptarlo en la cuenta vale en su demostración: es de la persona, no del espacio. Con «Ahora no», lo escrito y las fotos hechas no se pierden. Cambiar de pantalla con la hoja abierta cuenta como «Ahora no». Si el texto cambia con la app abierta, hay que recargar, y lo que no se haya enviado se pierde; la hoja lo dice. El aviso se comprueba al subir, no al leer: lo que ya esté en la cola al desplegar un texto nuevo se lee sin volver a preguntar, y por eso se despliega con la cola vacía (`docs/operacion/despliegue.md` §5). El chat lleva siempre bajo el campo «Responde una IA. Revisa lo importante.»

## 5. Acceso (fases 3 y 4)

En la app se dice «correo», no «email». El email escrito pasa de una pantalla a otra en memoria, no en la dirección.

### 5.1 Recuperar la contraseña

1. En el acceso, «He olvidado mi contraseña» lleva a `/recuperar`, con el email ya escrito si lo había.
2. Siempre responde: «Si hay una cuenta con ese email, te hemos enviado un enlace. Caduca en una hora.» Con «Volver a enviarlo» a los 60 segundos.
3. El enlace abre `/restablecer`, con la contraseña nueva. Al guardarla se cierran todas las sesiones y se vuelve al acceso, que lo dice. No entra solo: con segundo factor, hace falta el código (P-03).
4. Un enlace que no vale: «Este enlace ya no sirve. Pide otro.», con el botón.
5. Con la sesión abierta se cambia en `/ajustes/seguridad`: la actual y la nueva. Se cierran las demás sesiones y en ese dispositivo se sigue dentro.

Tras cualquier cambio de contraseña sale un email que lo avisa, sin enlaces de un solo uso.

### 5.2 Registro y verificación

- **Con el registro cerrado, la respuesta es la misma para todos** (F-03, K4): «Si tu email está habilitado, te hemos enviado un enlace». La página dice arriba que el registro está cerrado (`GET /api/auth/registration`). Se vuelve a mirar al enviar el enlace y al usarlo: si se cierra el registro, o se quita un email habilitado, las altas a medias dejan de valer mientras siga así (S20-01, 31/12/2026).
- **La página de verificación pide la contraseña** (F-02, K3): quien abre un enlace que no pidió no conoce la contraseña de ese registro, y no lo puede activar sin querer. La cuenta se crea en ese momento. Equivocarse no gasta el enlace.
- El registro lleva una casilla sin marcar, «Acepto las condiciones y he leído la política de privacidad», con enlaces. Se guarda la versión aceptada (D6). Llega en la fase 11, con los textos legales.

### 5.3 Demasiados intentos

«Demasiados intentos. Espera {tiempo} y vuelve a probar, o recupera la contraseña.» El botón se habilita solo al acabar la espera. El tiempo se dice en texto y no en una cuenta atrás leída por el lector de pantalla cada segundo. Los límites están en [ADR-025](./adr/ADR-025-autenticacion-sesiones-cookie.md).

### 5.4 Segundo factor

```
+--------------------------------------+
| Activar el segundo factor            |
| 1. Abre tu app de códigos            |
| 2. Escanea este código               |
|        [ QR ]                        |
|    o escribe esta clave:             |
|    JBSW Y3DP EHPK 3PXP   [Copiar]    |
| 3. Contraseña       [            ]   |
|    Código           [ _ _ _ _ _ _ ]  |
| [*Activar*]            [Cancelar]    |
+--------------------------------------+
```

- **En el móvil** no se puede escanear la propia pantalla: la clave y «Abrir en mi app de códigos» (enlace `otpauth:`) van primero, y el QR, detrás de «Ver el código QR».
- La API da la matriz del QR y la SPA la dibuja como SVG. No se inserta HTML del servidor.
- **Al activarlo**, 10 códigos de recuperación, una sola vez, con «Copiar» y «Descargar». No se puede seguir sin marcar «Los he guardado».
- **Al entrar**, tras la contraseña, una segunda pantalla pide el código (`autocomplete="one-time-code"`, `inputmode="numeric"`), con «Usar un código de recuperación». Tras usar uno, un aviso dice cuántos quedan.
- **Desactivarlo o pedir códigos nuevos** exige la contraseña y un código.
- **Sin móvil y sin códigos** no hay salida desde la app: la pantalla lo dice y da el email de soporte (K6). La dirección se pone en `/plataforma` (§12, «Soporte»); hasta entonces dice solo «Escríbenos».
- En la app se llama «Verificación en dos pasos». Activarlo, quitarlo y pedir códigos nuevos sale en un email.

### 5.5 Sesiones abiertas

Lista en «Seguridad»: «Chrome en Android · Activa hace 5 minutos · Esta sesión». Cada una con «Cerrar», y «Cerrar todas las demás» al final. Sin dirección IP ni lugar aproximado (K7). Cerrar otra sesión no pide confirmación: solo obliga a entrar otra vez.

**Sesión perdida (S7-06, fase 15):** si una petición responde 401 en una pantalla con sesión, la app vacía sus datos de la memoria y va al acceso con «Tu sesión se ha cerrado». Tras entrar vuelve a la misma página.

- La detecta el cliente de la API, para todas las pantallas, y `App.vue` quita la vista en el momento: ningún editor pregunta antes de salir, y lo escrito sin guardar se pierde.
- La página se recuerda en la memoria de la pestaña, y solo vale si entra la misma persona. Desde la demostración no se recuerda: se vuelve a entrar en la cuenta, y ese documento no está en ella.
- Cerrar la sesión a propósito no dice que se haya cerrado ni recuerda la página.

## 6. Tus datos (`/ajustes/datos`)

### 6.1 Exportar (RF-CF-03, fase 7b)

- «Prepara un fichero con todo lo tuyo: facturas, presupuestos, clientes, compras, documentos y sus PDF.» Botón «Preparar exportación».
- Mientras se prepara: «Preparando tu exportación. Puedes seguir usando la app.» No hace falta quedarse en la página.
- Lista: «Exportación del 27/12/2026 · 48 MB · Caduca mañana a las 10:30. [Descargar]». Fallida: «No se ha podido preparar. [Intentarlo otra vez]».
- En la demostración no se ofrece (K12): «Sal de la demostración para exportar tus datos».

### 6.2 Cerrar la cuenta (RF-AC-06, fase 8)

```
+--------------------------------------+
| Cerrar la cuenta                     |
| El 3 de enero de 2027 se borrará     |
| todo: 38 facturas, 52 presupuestos,  |
| 21 clientes y 156 documentos.        |
| No se puede recuperar.               |
|                                      |
| Guardar tus facturas es obligación   |
| tuya. Descárgalas antes.             |
| [Exportar mis datos]                 |
|                                      |
| Hasta ese día podrás consultar,      |
| exportar y anular el cierre. No se   |
| te cobrará otra cuota.               |
|                                      |
| Contraseña          [            ]   |
| [Cerrar la cuenta]        [Volver]   |
+--------------------------------------+
```

- Botón `danger`, no el fiscal. Si no hay ninguna exportación reciente, la hoja lo dice encima de la contraseña, sin impedir seguir.
- «¿Solo quieres dejar de pagar? Cancela la suscripción.», con enlace, arriba.
- Con el cierre pedido, banda fija: «Tu cuenta se borrará el 3 de enero. [Exportar] [Anular el cierre]». Anularlo no pide la contraseña: no hace daño.

### 6.3 Proveedores (RF-CM-02, S9b-21, fase 7a)

Se entra desde Compras, «Proveedores» (`/compras/proveedores`): buscador y 20 como mucho. Misma ficha que la de un cliente: nombre, NIF (que puede ser extranjero) y dirección. Como la de un cliente, no lleva contacto.

- **Corregir:** en una hoja, como la del cliente. Los documentos conservan lo impreso.
- **Fusionar:** se elige con cuál se queda, se enseñan los datos de los dos y cuántas compras se mueven. No se puede deshacer, y lo dice. El que se queda conserva sus datos y solo toma del otro el NIF o la dirección que le falten: sin el NIF, la siguiente compra volvería a crear el duplicado. Con dos NIF distintos se puede, porque uno puede estar mal leído, pero la hoja avisa de que una compra con el NIF que desaparece lo crearía otra vez (las dos cosas, confirmadas por Borja el 02/01/2027).
- **Borrar:** solo sin compras. Con ellas no se ofrece, y la ficha dice por qué: «Tiene 4 compras, así que no se puede borrar. Puedes fusionarlo con otro o corregir sus datos.» Si le llega una compra entretanto, `proveedor-con-compras`.

### 6.4 Documentos descartados (S4-11, fase 8)

En la ficha de un descartado o fallido, «Borrar documento», con confirmación: se borran el documento y su PDF. Uno aprobado se excluye, como hasta ahora.

## 7. Demostración (RF-CF-04, fase 9)

- «Probar con datos de ejemplo» está en «Más», en el estado vacío del chat y de los listados, y al final del primer arranque.
- La primera vez carga: se elige el oficio (electricista o albañil), «Preparar y entrar» y «Preparando los datos de ejemplo. Tarda unos segundos.» Va en la misma petición, sin pasos: medida en local el 30/12/2026, tarda entre 2 y 3 segundos con unos 55 PDF, no el minuto previsto. Al terminar, entra. La búsqueda encuentra los documentos algo después, cuando el worker los indexa.
- Con los datos ya cargados, la opción de «Más» se llama «Demostración» y solo entra. Sin suscripción activa, los estados vacíos solo la ofrecen si ya están cargados.
- **«Vaciar datos de ejemplo»** en la banda de demostración, con una confirmación: «Se borran los datos de ejemplo. Los tuyos no se tocan.» Al terminar vuelve a la cuenta. Después se puede cargar otra vez.
- Si la carga falla a medias, el espacio se vacía y se ofrece repetirla: nunca queda una demostración a medias. Si ni eso se puede (se para el servidor), nadie entra en ella y la vacía la siguiente carga, a partir de los 5 minutos.
- En el móvil, el botón de la banda enseña «Vaciar»; su nombre accesible es el entero.

## 8. Suscripción y pago (fases 10 y 11)

### 8.1 Alta

1. Tras verificar el email, el acceso lleva a **la pantalla de pago**, la única que se ve en modo `pending_payment`: «Kapataz cuesta 29 € al mes más IVA: 35,09 €. Un solo plan, sin permanencia.» Lista corta de lo que incluye y «Pagar con tarjeta o PayPal».
2. Stripe Checkout, en su página. «Cancelar» vuelve aquí sin haber cambiado nada.
3. Al volver, **«Estamos confirmando tu pago»**. El acceso se abre cuando llega el webhook (RF-PG-02). A los 30 segundos: «Está tardando más de lo normal. Te avisaremos por email; no hace falta que pagues otra vez.»
4. Confirmado, el primer arranque (apartado 10).

En el modo de pruebas la pantalla dice «Modo de pruebas: no se cobra nada».

Quien no quiere pagar puede cerrar la cuenta desde esa misma pantalla. Si no hace nada, se borra a los 30 días del alta, con un email antes (K24).

### 8.2 «Suscripción» en Ajustes

| Estado | Qué enseña |
|---|---|
| Activa | «Activa. Próximo cobro: 35,09 € el 27 de enero.» [Recibos y forma de pago] [Cancelar la suscripción] |
| Cancelada, con periodo pagado | «Cancelada. Puedes usar todo hasta el 27 de enero.» [Volver a activarla] |
| Cobro fallido (gracia) | «No hemos podido cobrar la cuota. Revisa tu forma de pago antes del 10 de enero.» [Cambiar la forma de pago] |
| Terminada (solo lectura) | «Terminó el 10 de enero. Tus datos se borrarán el 10 de abril.» [Volver a suscribirme] [Exportar mis datos] |
| Cortesía | «Cuenta de cortesía, sin cuota.» Sin botones |

Los recibos, la forma de pago y la cancelación se hacen en el portal de Stripe. El precio de la pantalla es el que tiene Stripe, no un texto fijo (K10).

### 8.3 Textos legales (D6)

`/condiciones` y `/privacidad`, públicas, con la fecha y la versión. Mientras no los revise un abogado, arriba: «Borrador pendiente de revisión legal». La privacidad dice que las copias de seguridad conservan lo borrado hasta 21 días (ADR-038).

## 9. Solo lectura y avisos de cuenta

Una sola banda, bajo la cabecera, en todas las pantallas. Si hay varias, sale la primera de esta tabla; la de demostración va aparte y siempre.

| Situación | Tono | Texto y acciones |
|---|---|---|
| Cierre pedido | danger | «Tu cuenta se borrará el {fecha}.» [Exportar] [Anular el cierre] |
| Solo lectura | warning | «Tu suscripción ha terminado. Puedes consultar y exportar tus datos hasta el {fecha}, pero no crear documentos.» [Volver a suscribirme] [Exportar] |
| Cobro fallido | warning | «No hemos podido cobrar la cuota. Tienes hasta el {fecha}.» [Cambiar la forma de pago] |

- La banda no se puede cerrar. En el móvil ocupa dos líneas como mucho, y las acciones van en la segunda.
- En solo lectura, el chat enseña las conversaciones pero no el campo: en su sitio, el motivo.
- Las escrituras las rechaza el servidor siempre; deshabilitar botones es solo cortesía.

## 10. Primer arranque (`/bienvenida`, RF-CF-01, fase 12)

Cuatro pasos, con el progreso en texto («Paso 2 de 4»). Meta: menos de 5 minutos desde el alta (RNF-02).

| Paso | Contenido |
|---|---|
| 1. Tus datos | Nombre, NIF y domicilio. Los mismos campos y validaciones que «Mis datos» |
| 2. Cómo cobras y numeras | IBAN, plazo de pago, IVA por defecto y serie de las facturas, `F`. Todo opcional o ya relleno |
| 3. Tu logotipo | Opcional. PNG o JPEG de hasta 2 MB, con vista previa sobre un presupuesto |
| 4. Listo | «Crea tu primer presupuesto», «Sube tus facturas antiguas» o «Prueba con datos de ejemplo» |

- **Se puede dejar para luego** en cualquier paso (K19). Lo guardado, guardado queda. Los presupuestos se preparan sin él; al enviar o emitir ya se pide lo que falte (`MissingDataPanel`).
- Junto a la serie: «¿Ya has hecho facturas con la serie F? Usa otra letra para no repetir números.» (K27).
- Solo sale una vez. Después, todo se edita en «Mis datos», que gana el logotipo.
- **Logotipo (P-04):** el servidor comprueba el tipo por el contenido, limita las dimensiones y lo recodifica sin metadatos. SVG no se admite. Sin logotipo, el PDF queda como hoy.

## 11. PWA (fase 14)

- **Instalar:** en Android y escritorio, «Instalar Kapataz» en Ajustes, y una sola sugerencia por dispositivo, tras enviar el primer presupuesto o emitir la primera factura. En iPhone, que no deja ofrecerlo, la misma fila explica: «Pulsa Compartir y luego “Añadir a pantalla de inicio”». Instalada, la fila desaparece.
- **Sin conexión:** la app abre y enseña el aviso de `docs/02`. Lo ya cargado en la pestaña sigue a la vista; al abrirla sin red no hay datos, porque el dispositivo no guarda ninguno, y lo dice: «Sin conexión. Tus datos están en el servidor: vuelve a intentarlo cuando tengas cobertura.» Guardar, emitir, cobrar, confirmar y enviar mensajes quedan deshabilitados. El aviso se queda arriba al desplazar la página, porque es el que explica por qué; en una hoja, el motivo va junto al botón. Si hay red y el servidor no contesta al abrir: «No hemos podido conectar».
- **Versión nueva:** «Hay una versión nueva», con su número y «Actualizar». No recarga sola. Con cambios sin guardar, pregunta antes, con la misma guarda que ya usan los editores. Las demás pestañas no se recargan: avisan.
- **De uno en uno:** sin conexión, versión nueva y la sugerencia de instalar, por ese orden. Van por debajo de las hojas: con una abierta no se puede actualizar.
- Nada de `/api` ni de `/plataforma` pasa por el service worker.

## 12. Zona de superadministración (`/plataforma`, fases 5 y 6)

Página propia, sobria y pensada para el escritorio, aunque se puede usar en el móvil. Sin enlaces desde la app ni hacia ella, con `noindex`.

**Hecha** en la fase 5 (servidor, 28/12/2026) y en la 6 (pantallas, 01/01/2027; `frontend/src/plataforma/`). API en `docs/api/openapi-plataforma.json`. Lo mismo se puede hacer desde el servidor con `kapataz-admin` (`docs/operacion/despliegue.md` §4.5 a §4.8). El estado de la suscripción y «Comprobar con Stripe» esperan a los pagos (fases 10 y 11).

**Acceso:** email, contraseña y código en un solo formulario. Si algo falla: «No se ha podido entrar.», sin decir qué. La sesión dura 8 horas como mucho y se cierra tras 30 minutos sin uso (K8).

| Pantalla | Contenido |
|---|---|
| Resumen | Gasto de IA del mes frente al tope global, cuentas por estado, avisos abiertos y si el registro está abierto |
| Cuentas | Email, tipo, estado de la suscripción, alta, porcentaje de IA y coste del mes. En la ficha: cambiar su límite de IA, «Comprobar con Stripe» y un enlace a su cliente en el panel de Stripe, donde se hacen las devoluciones y las cancelaciones a mano (K20). Con «Crear cuenta de cortesía» |
| IA | Modelo y `effort` por ruta, límite por defecto y tope global |
| Plazos | Días de gracia y de solo lectura, que no bajan de 7 (ADR-039) |
| Registro | Abierto o cerrado, y la lista de emails habilitados |
| Soporte | Dirección de correo de soporte (RF-SA-08) |
| Cambios | Fecha, autor, qué, valor anterior y valor nuevo. Solo lectura |

- **Nunca** aparecen nombres de clientes, facturas, documentos ni el nombre fiscal del profesional (RF-SA-05). El email es el dato del suscriptor.
- Todo cambio pasa por una hoja «Antes / Después» que dice a cuántas cuentas afecta. Si solo el servidor sabe que hace falta el código (volver al límite de la plataforma puede subirlo), la hoja lo pide entonces.
- Al acabar la sesión con la página abierta, los datos se quitan de la pantalla y el acceso lo dice.
- **Abrir el registro, cambiar el modelo, subir un límite de IA** (el de una cuenta o el de la plataforma; Borja, 29/12/2026) **y crear una cuenta de cortesía** (Borja, 01/01/2027) piden otra vez el código (K22). Bajar un límite y habilitar un correo, no. Abrir el registro enseña además la lista de pendientes legales (§1.5 del plan) y exige marcar que están cerrados (RN-13).
- Cambiar el modelo recuerda que hay que repetir la evaluación (ADR-031). Un modelo fuera de la lista permitida no se puede elegir.
- **Aviso de un Opus nuevo** (Borja, 28/12/2026; ADR-005). El servidor lo comprueba una vez al día y la zona avisa en «Resumen» y en «IA», que tiene los enlaces a los precios y a las condiciones de datos de Anthropic. Allí, el superadministrador escribe sus precios y «Activar» abre la hoja «Antes / Después», donde marca que ha mirado la retención y los cambios, y pide el código (K22). Ese paso es el que lo añade a la lista permitida, que no se llena sola: hasta entonces, el servidor lo rechaza. «Volver al anterior» hace lo contrario. Nunca cambia solo.
- **Dirección de soporte** (Borja, 28/12/2026; RF-SA-08). Empieza vacía. Con dirección, cada «Escríbenos» de la app pasa a ser un enlace de correo y los emails la llevan escrita; también se ve sin haber entrado, porque quien pierde el móvil y los códigos la necesita ahí (K6). Vacía, los textos se quedan como están, y «Resumen» y la hoja de abrir el registro avisan de que falta. Además:
  - cambiarla pide otra vez el código, como en K22: quien la cambiara recibiría los correos de los clientes que no pueden entrar;
  - «Cambios» guarda la dirección anterior y la nueva (RF-SA-06). Es un contacto público de la plataforma y no el dato de un cliente, así que es la única excepción a «nunca se escribe en ella un email» de ADR-039.
- Los plazos nuevos valen para las cuentas que entren después en ese estado, no para las que ya están (K23).

## 13. Estados, accesibilidad y criterios de aceptación

### 13.1 Estados de todas las vistas (fase 15)

Cada vista con datos tiene cinco estados, y ninguno es una pantalla en blanco: cargando (esqueleto, sin saltos al llegar los datos), vacío (qué es y qué hacer), vacío por filtro («Quitar filtros»), error (qué ha pasado y «Reintentar») y sin conexión.

**Chat:** «Parar» sustituye a «Enviar» mientras llega la respuesta; lo recibido se queda, marcado «Respuesta interrumpida». «Conversaciones» lista las de los últimos 90 días por fecha y primera frase, se reabren y se pueden borrar (K21). Al reabrir una, «Cómo lo he calculado» no está, y lo dice.

**Cómo queda (30/12/2026):**

- `LoadState` pinta cargando, sin conexión y error donde no hay un listado; `ListResults`, los listados. «Reintentar» es «Volver a intentarlo», como en el resto de la app, y al volver la red se carga solo. El aviso de facturas vencidas del chat calla si falla, a propósito.
- En la revisión de un documento, si solo falla el PDF se vuelve a pedir solo el PDF: lo que se esté corrigiendo se queda.
- «Parar» no corta en el primer medio segundo, porque aparece donde estaba «Enviar» y un doble toque cortaría lo recién enviado. En una conversación nueva espera hasta 2 segundos a saber cuál es, para que el siguiente mensaje siga en ella. Lo gastado hasta ese momento cuenta: la entrada que informa la API y la salida estimada por el texto emitido (ADR-028).
- Una respuesta parada o cortada no se guarda en el servidor: al reabrir la conversación, el mensaje sale sin respuesta.
- Se enseñan los últimos 200 mensajes, y si había más lo dice. La conversación abierta en la pestaña no se vuelve a pedir, para no perder sus fuentes.
- Borrar pide confirmación y se lleva los mensajes y las propuestas sin confirmar. Las demás pestañas del navegador la olvidan también. Lo creado desde ella se queda, y las trazas del agente, que no llevan texto, también.
- Ver, abrir y borrar conversaciones no exige suscripción activa ni haber aceptado el aviso de IA. Mientras el asistente responde no se abre ni se borra ninguna.

### 13.2 Accesibilidad específica

- Pegar está permitido en todos los campos de contraseña y de código (WCAG 3.3.8), y ninguno bloquea el gestor de contraseñas.
- El código de 6 cifras es un solo campo, no seis.
- La barra de consumo lleva su valor en texto; el color no es la única señal.
- La banda de cuenta es una región con nombre, sin `role="alert"`: no interrumpe en cada página.
- Los contrastes de los tokens, en claro y en oscuro, los comprueba una prueba automática (fase 2, RNF-10).

### 13.3 Criterios de aceptación

| Fase | Criterio |
|---|---|
| 2 | A 320 px, ninguna cabecera desplaza la página. El consumo coincide con `ai_usage`. Sin aceptar el aviso no se envía nada a Claude |
| 3 | Con un email que existe y otro que no, la respuesta y el tiempo del registro y de la recuperación no se distinguen. Un enlace sirve una vez |
| 4 | Con el segundo factor activo, la contraseña sola no da acceso a ninguna ruta, y recuperarla no lo desactiva. Un código no vale dos veces |
| 5 y 6 | Con sesión de cliente, toda la API de la zona responde 404. El JavaScript de la app no contiene `/plataforma`, salvo `sw.js`, que lo nombra para dejarlo fuera (ADR-027). Cada cambio aparece en «Cambios» |
| 7a | Fusionar dos proveedores no cambia el total comprado. Una compra que se aprueba a la vez que se fusiona o se borra su proveedor no se queda sin él |
| 7b | La exportación se pide y se descarga en solo lectura y no contiene nada de otra cuenta |
| 8 y 9 | Cerrar, anular y volver a cerrar. A los 7 días no queda una fila ni un fichero. Vaciar la demostración no toca la cuenta |
| 10 y 11 | Volver del pago sin webhook no abre el acceso. Con el reloj adelantado, gracia y solo lectura. El borrado, con la fecha vencida preparada en la base de pruebas (ADR-039) |
| 12 | Del alta al primer presupuesto en menos de 5 minutos, con el asistente entero y saltándoselo |
| 14 | Sin red, la app abre y no deja emitir. Una versión nueva no borra lo que se está escribiendo |
| 15 | Todas las vistas tienen sus cinco estados. Perder la sesión no deja datos en pantalla |

## 14. Decisiones de la fase 1, confirmadas por Borja (27/12/2026)

K26 y K27 esperan además al asesor fiscal, antes de emitir la primera factura real.

| # | Decisión tomada al escribir esto | Alternativa | Fase |
|---|---|---|---|
| K1 | Límite de intentos: por email e IP, 5 fallos y después 1, 2, 4, 8 y 15 minutos; por email desde cualquier IP, 20 en una hora; por IP, 30 en 15 minutos. Recuperación y registro: 10 por hora por IP y, por email, 3; pasadas esas 3 se responde igual y no se envía | Otras cifras | 3 |
| K2 | Los contadores van en la base de datos con el email y la IP resumidos con una clave, y se borran a las 24 horas | En memoria, como los del chat: se pierden al reiniciar | 3 |
| K3 | La página de verificación pide la contraseña del registro (F-02) | Dejarlo como riesgo aceptado, con un paso menos | 3 |
| K4 | Con el registro cerrado, misma respuesta para todos los emails (F-03) | Seguir diciendo que el email no está habilitado | 3 |
| K5 | El secreto del segundo factor se cifra con `cryptography`, con una clave propia en el `.env`. Ya está instalada, por pdfplumber, pero pasa a ser dependencia directa, además de las de D11 | Guardarlo sin cifrar, contra P-03 | 4 |
| K6 | Sin móvil y sin códigos, el segundo factor lo quita el operador desde el servidor, tras comprobar quién es, y queda registrado | Que no haya recuperación | 4 |
| K7 | Las sesiones enseñan el dispositivo, sin IP ni lugar | Guardar y enseñar la IP | 4 |
| K8 | Superadministración: 30 minutos sin uso, 8 horas como mucho; su API, en un contrato OpenAPI aparte; los ajustes solo se cambian por una función de la base de datos que escribe a la vez el registro de cambios | Un solo contrato, y permiso de escritura directo para el rol de la app | 5 |
| K9 | Un cambio hecho con `kapataz-admin` queda registrado con autor «servidor» | Obligar a indicar qué superadministrador lo hace | 5 |
| K10 | El precio que enseña la app se lee de Stripe | Escribirlo también en la configuración | 10 |
| K11 | Cerrar la cuenta apaga la renovación y no devuelve la parte no usada del mes | Devolver la parte proporcional | 8 y 10 |
| K12 | Una exportación a la vez y 3 al día, con las conversaciones del chat; no en la demostración | Sin conversaciones | 7 |
| K13 | Emails antes de borrar: en el cierre, al pedirlo y el día anterior; en la solo lectura, al empezar y a falta de 30, 7 y 1 días | Solo al empezar y al final | 8 y 10 |
| K14 | Desde 1024 px, todo el menú a la vista y «Cuenta» en lugar de «Más» | «Más» en todas las anchuras | 2 |
| K15 | Copia base diaria, WAL y ficheros nuevos cada 5 minutos, todos los ficheros una vez a la semana, y retención de 14 días para la base de datos y 21 para los ficheros | Más retención, con más espacio y más tiempo hasta borrar del todo una cuenta | 18 |
| K16 | Siete tablas globales más, sin RLS porque se usan antes de conocer la cuenta o después de borrarla: `auth_throttles`, `password_resets`, `login_challenges`, `platform_sessions`, `platform_allowed_emails`, `account_deletions` y `account_file_purges`. **Cambia ADR-024**: amplía su lista cerrada y, por ADR-039, su función de borrado deja de actuar solo sobre demostraciones (también lo dicen `docs/02` §5.4 y el plan, §4.5) | — | 3, 4, 5 y 8 |
| K17 | El escenario «Zona de superadministración» dice «Cuando intento abrir la zona […] recibo 404», y con D7 la página de acceso sí carga. Pasa a «Cuando llamo a cualquier ruta de la API de la zona de superadministración» | Que `/plataforma` responda 404 a quien tenga sesión de cliente | 5 |
| K18 | La apariencia se guarda en el dispositivo | En la cuenta | 2 |
| K19 | El primer arranque se puede dejar para luego | Obligatorio hasta tener nombre, NIF y domicilio | 12 |
| K20 | «Gestionar suscripciones» (RF-SA-04) es ver el estado, comprobarlo con Stripe y dar cortesías; cobros, devoluciones y cancelaciones a mano, en el panel de Stripe | Hacerlo todo desde Kapataz | 6 y 11 |
| K21 | El usuario puede borrar una conversación del chat; hoy solo caducan a los 90 días | Solo listarlas | 15 |
| K22 | Abrir el registro y cambiar el modelo piden otra vez el código del segundo factor. Desde el 28/12/2026, también cambiar el soporte, y desde el 29/12/2026, subir un límite de IA, y desde el 01/01/2027, crear una cuenta de cortesía (Borja) | Solo la confirmación «Antes / Después» | 6 |
| K23 | Cambiar los plazos no afecta a las cuentas que ya están en gracia o en solo lectura, y ninguno baja de 7 días | Aplicarlos a todas | 6 |
| K24 | Una cuenta que nunca llega a pagar se puede cerrar, y se borra sola a los 30 días | Conservarla sin límite | 10 |
| K25 | RN-F-02 dice que ningún camino del código permite borrar una factura emitida, y borrar la cuenta entera es uno. Se le añade la excepción | Dejar el texto, con la contradicción | 8 |
| K26 | Tras restaurar una copia con pérdida, la emisión se bloquea hasta que el titular confirma su última factura; si falta alguna, serie nueva. Falta la opinión del asesor fiscal | Seguir emitiendo, con riesgo de repetir números | 18 |
| K27 | El primer arranque avisa de usar otra serie a quien ya ha emitido con la `F`, por ejemplo en una cuenta que cerró. Falta la opinión del asesor fiscal | Pedir el último número y seguir desde él | 12 |
| K28 | Un rol de base de datos más, `kapataz_operator`, solo para lo que `kapataz-admin` hace como «servidor»: cambiar ajustes y repetir borrados tras restaurar. Corre en un servicio de un solo uso | Dar a `kapataz-admin` el rol del propietario, que puede desactivar triggers | 5 |
