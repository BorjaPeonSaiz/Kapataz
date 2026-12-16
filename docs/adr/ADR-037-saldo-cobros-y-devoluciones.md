# ADR-037 — Saldo de una factura, anulación de cobros y devoluciones

- **Estado:** Aceptado
- **Fecha:** 2026-12-16
- **Decide:** hilo principal (aprueba: Borja)
- **Requisitos relacionados:** RF-FA-04, RF-FA-06, RF-FA-08, RF-FA-14, RF-FA-15, RN-F-02, RN-F-03, RN-F-10 (ADR-012, ADR-017, ADR-033, ADR-035)
- **Se cierra en:** Bloque 8

> Recoge la decisión D6 de la propuesta 02, aprobada por Borja el 16/12/2026. El detalle de las reglas (grupo, tramos, orden de los bloqueos) se fija aquí, en la fase 2.0, y se revisa en la 2.4 al programarlo. El 036 queda reservado para las compras del Bloque 9b.

## Contexto

El estado de cobro sale de los cobros registrados, no de la factura, que no cambia una vez emitida (RN-F-02). Desde el Bloque 2 hay `Payment`, `pending_amount` y `check_payment`, y la tabla `payments` solo admite inserciones. Faltaban tres cosas:

- **Corregir un cobro mal apuntado.** Hoy no se puede de ninguna forma.
- **Una factura cobrada que después se rectifica a la baja.** La original quedaría cobrada de más y la rectificativa, en negativo y sin cobrar. Ninguna de las dos cifras le dice al profesional qué tiene que hacer.
- **Una factura sustituida.** `is_outstanding` la saca de las pendientes de forma provisional, pero sus cobros se quedan en ella y la que la sustituye aparece sin cobrar.

## Opciones consideradas

**A. Saldo**

1. **Uno por factura**, con los cobros repartidos a mano entre la original y la rectificativa.
   - Ventajas: sin reglas nuevas.
   - Inconvenientes: deja cifras sin sentido, como una factura cobrada de más y otra negativa; el reparto lo hace el usuario.
2. **Uno común para la factura y sus rectificativas.**
   - Ventajas: una sola cifra, «quedan 120,00 €» o «hay que devolver 121,00 €»; los cobros no se mueven al sustituir.
   - Inconvenientes: hay que saber qué facturas van juntas, y una rectificativa puede citar varias.

**B. Corregir un cobro**

1. **Editarlo.**
   - Inconvenientes: se pierde lo que había; no casa con RF-FA-08.
2. **Anularlo y apuntar otro.**
   - Ventajas: todo queda a la vista; la tabla sigue siendo de solo inserción.
   - Inconvenientes: un paso más.

## Decisión

A2 y B2.

### Qué facturas comparten saldo

- El grupo es una factura emitida con todas las emitidas unidas a ella por una rectificación, en cualquier sentido. Si una rectificativa corrige dos fases a la vez, las dos fases y la rectificativa son un solo grupo. Así no hace falta repartir su importe entre ellas.
- Un borrador no cuenta: una rectificativa entra en el saldo al emitirse.
- Una factura sustituida no se vuelve a corregir: se corrige la que la sustituye. Al sustituir una factura que ya tenía rectificativas por diferencias, la nueva las cita también. Sin esta regla, una misma factura se restaría dos veces.

### Cómo se calcula (`InvoiceBalance`, función pura en `domain/billing`)

- **Cobrable:** la suma de lo cobrable de cada factura del grupo (total menos retención de IRPF, garantía incluida). Las rectificativas por diferencias suman con su signo. Las sustituidas no cuentan.
- **Cobrado:** los cobros sin anular menos las devoluciones sin anular, de todo el grupo.
- **Pendiente** = cobrable − cobrado. Si es positivo, queda por cobrar; si es negativo, hay que devolver esa cantidad.

| Situación | Estado | Texto |
|---|---|---|
| Pendiente positivo, sin nada cobrado | `pending` | Sin cobrar |
| Pendiente positivo, con algo cobrado | `partially_paid` | Cobrada en parte |
| Pendiente cero, con algo cobrado | `paid` | Cobrada |
| Pendiente cero, sin nada cobrado (por ejemplo, rectificada entera) | `nothing_due` | Nada que cobrar |
| Pendiente negativo | `refund_due` | Hay que devolver |

Ejemplos, que son también casos de prueba:

| Caso | Cobrable | Cobrado | Pendiente |
|---|---|---|---|
| Factura de 1.210,00 €, cobrada; rectificativa de −121,00 € | 1.089,00 € | 1.210,00 € | −121,00 € |
| Lo mismo, con 121,00 € devueltos | 1.089,00 € | 1.089,00 € | 0,00 € |
| Factura de 1.210,00 € con 500,00 € cobrados, sustituida por otra de 968,00 € | 968,00 € | 500,00 € | 468,00 € |
| Anticipo de 3.630,00 € y certificación de 4.840,00 €, sin cobrar; una rectificativa de −6.050,00 € sobre las dos | 2.420,00 € | 0,00 € | 2.420,00 € |

### Cobros, devoluciones y anulaciones

- Solo se apuntan sobre una factura emitida. El anticipo se emite al cobrarlo (RN-F-12) y su cobro se apunta después.
- **Cobro:** mayor que cero y no mayor que lo pendiente del grupo (RN-F-10).
- **Devolución:** mayor que cero y no mayor que lo que hay que devolver. Lleva fecha y forma de pago, como un cobro.
- **Anulación:** de un cobro o de una devolución, una sola vez y sin vuelta atrás. Lo anulado se sigue viendo, pero no suma. No se anula un cobro si lo devuelto pasaría a ser más que lo cobrado: antes se anula la devolución.
- La fecha no puede ser futura, en el calendario español. Puede ser anterior a la expedición, porque el anticipo se cobra antes de facturarlo.
- Cada operación escribe su evento en `audit_events` en la misma transacción (ADR-035).

### Vencidas

- Cada factura del grupo aporta tramos con su fecha: lo que se cobra ahora, con el vencimiento de la factura, y la garantía, con el suyo.
- **Vencido** = pendiente − los tramos que aún no han vencido, y nunca menos de cero. Dicho de otra forma: los cobros y las rectificativas a la baja se aplican primero a lo que vence antes, así que la app nunca reclama de más.
- Una factura con garantía no se corrige por sustitución, solo por diferencias: una rectificativa no lleva garantía y se perdería su fecha.

### Dónde se guarda (migración 0021)

- `payments` gana `kind` (`payment` o `refund`). El importe sigue siendo positivo. Se guarda en la factura desde la que se apunta; el saldo es el del grupo.
- `payment_voids`: una fila por anulación, con `payment_id` como clave primaria, quién y cuándo. Las dos tablas son de solo inserción para la aplicación.
- La base de datos rechaza con `KZF10` un cobro o una devolución sobre una factura que no está emitida. Los topes los comprueba el dominio, porque dependen de todo el grupo.

### Concurrencia

Cobrar, devolver y anular bloquean la cabeza de la cadena de la cuenta (`billing_chain_heads`), la misma fila que bloquea toda emisión (ADR-012). Así, ni dos cobros a la vez ni un cobro y una rectificativa a la vez calculan el saldo con datos viejos. Las operaciones de una cuenta se esperan entre sí, pero son pocas y cortas, y no se añade otro bloqueo que ordenar.

### Precisiones de la fase 2.4 (16/12/2026)

Al programarlo no cambia ninguna regla. Se fija lo que faltaba:

- **Dónde se ve el saldo:** en el listado lo lleva la factura más antigua del grupo sin sustituir; las demás dicen con cuál lo comparten. Así cada saldo cuenta una vez en los filtros y en lo vencido.
- **Anular** vale desde cualquier factura del grupo, también desde una sustituida, porque sus cobros siguen contando. Cobrar y devolver, no: se hace en la que la sustituye.
- **Orden de los tramos:** si dos vencen el mismo día, la garantía se cobra la última.
- **Segunda corrección de una línea** (migración 0023): cada línea de una rectificativa por diferencias guarda qué línea corrige. La siguiente parte de lo que quedó.
- **Un solo borrador de rectificativa por grupo.** Crearlo bloquea también la cabeza de la cadena.
- **Dos facturas corregidas por la misma rectificativa** solo admiten después correcciones por diferencias: no se sabe cuánto queda de cada una, y quitarla o sustituirla entera restaría de más.
- **Cobros repetidos:** no llevan clave de idempotencia. Los limita lo pendiente, y uno repetido a la vista se anula.

## Consecuencias

- **Positivas:**
  - Una sola cifra por trabajo, que dice qué hacer: cobrar, devolver o nada.
  - Los cobros no se mueven ni se editan nunca, tampoco al sustituir una factura.
  - El listado, la ficha, el agente (`pendientes_de_cobro`) y la reclamación usan la misma función.
- **Negativas y mitigación:**
  - Para dar el saldo de una factura hay que leer su grupo. Suelen ser una o dos facturas, y las consultas de listado lo resuelven en SQL (`balance_sql`); una prueba (`test_saldo_en_sql`) compara las dos vías sobre los mismos datos, como ya se hace con lo facturado (ADR-017).
  - Dos fases corregidas por la misma rectificativa comparten saldo aunque una estuviera cobrada y la otra no. La ficha dice con qué facturas lo comparte.
  - Es la regla con más riesgo del bloque. Se prueba con propiedades y mutación.
- **Qué haría reconsiderarla:** que el profesional necesite saber lo cobrado de cada fase por separado después de una rectificativa común, o que se concilien movimientos bancarios.

## Verificación

- Dominio, con `req("RN-F-10")`: los cuatro ejemplos de arriba, los topes de cobro y devolución, y las reglas de anulación.
- Propiedades con hypothesis: el orden de las operaciones no cambia el saldo; anular deja el saldo como si el cobro no hubiera existido; lo vencido nunca supera lo pendiente; sin rectificativas, lo pendiente es lo cobrable de la factura menos sus cobros.
- Mutación sobre `domain/billing`, como el resto del módulo.
- PostgreSQL: `KZF10`; solo inserción en las dos tablas; dos cobros a la vez que juntos pasan de lo pendiente dejan uno solo; un cobro y una rectificativa a la vez.
- Escenarios «Cobro superior al pendiente», «Cobro mal apuntado» y «Factura cobrada que se rectifica a la baja», por la API.
