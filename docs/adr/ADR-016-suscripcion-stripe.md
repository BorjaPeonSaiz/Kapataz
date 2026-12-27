# ADR-016 — Suscripción con Stripe

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-27. Precio, estados de la suscripción y diferencia entre cancelarla y cerrar la cuenta (D1 y D2 de la propuesta 04, aprobadas por Borja). Ver «Precisiones del Bloque 10».
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-PG-01, RF-PG-02, RF-PG-03, RF-PG-04, RF-SA-03, RF-SA-04, RF-SA-07, RN-12, RN-13
- **Se cierra en:** Bloque 10

## Contexto

Kapataz se cobra con una cuota mensual. El usuario paga con tarjeta o PayPal en la página de pago de la pasarela (RF-PG-01) y el acceso se abre cuando la pasarela confirma el pago (RF-PG-02). Puede ver sus recibos, cambiar el medio de pago y cancelar (RF-PG-03).

Reglas de impago y baja:

- Si un cobro falla, se avisa y se reintenta durante 14 días con la app completa (RF-PG-04).
- Después, o al terminar el periodo pagado tras una baja, la cuenta pasa 90 días a solo lectura y luego se borra (RN-12).
- El superadministrador fija los plazos de gracia y de solo lectura (RF-SA-03), crea cuentas de cortesía sin pago (RF-SA-04) y, con el registro cerrado, habilita emails concretos para probar el pago (RF-SA-07, RN-13).

Los datos de tarjeta nunca deben pasar por nuestro servidor.

## Opciones consideradas

1. **Stripe Checkout y Billing**, con tarjeta y PayPal, detrás de `SubscriptionPort`.
   - Ventajas: página de pago y portal de cliente alojados por Stripe; recibos, reintentos y cambios de medio de pago incluidos; los datos de tarjeta no tocan nuestro servidor; modo de pruebas.
   - Inconvenientes: dependencia de un proveedor y sus comisiones; el estado llega por webhooks, que pueden retrasarse o repetirse.
2. **Formulario de pago propio**
   - Ventajas: control total de la experiencia.
   - Inconvenientes: los datos de tarjeta pasan por nuestro servidor y amplían mucho las obligaciones de seguridad. Descartado.
3. **PayPal por un lado y otra pasarela para tarjetas**
   - Ventajas: sin intermediario para PayPal.
   - Inconvenientes: dos integraciones, dos conciliaciones y dos fuentes de verdad del estado de la suscripción.
4. **TPV virtual bancario**
   - Ventajas: contrato directo con el banco, sin otro intermediario.
   - Inconvenientes: cobros recurrentes, recibos y portal de cliente habría que construirlos.

## Decisión

Opción 1.

- `SubscriptionPort` → `StripeSubscriptions`; `FakeSubscriptions` en pruebas y hasta el Bloque 10.
- **El estado de la suscripción solo cambia por webhook**, nunca por lo que diga el navegador al volver de la página de pago.
- Webhooks con firma verificada; cada evento se guarda en `payment_events` y no se aplica dos veces.
- Plazos por defecto: 14 días de gracia y 90 días de solo lectura, configurables por el superadministrador en `platform_settings`.
- Cuentas de cortesía sin pago para demos y pruebas, creadas solo por el superadministrador.
- **Papel de Stripe ante el RGPD:** solo trata datos de los suscriptores; es encargado para el cobro y responsable independiente para fraude y cumplimiento normativo, según su contrato de tratamiento.

## Precisiones del Bloque 10 (fase 1, 27/12/2026)

Lo que lleva una **K** no venía en la propuesta 04; Borja lo confirmó el 27/12/2026: `docs/11-diseno-cuenta-y-plataforma.md` §14.

- **Precio (D1):** 29 € al mes más IVA, 35,09 € en total. Un solo plan, sin periodo de prueba. Es la cuota de referencia de ADR-028 y se puede cambiar antes de abrir el registro. Vive en Stripe, y la app enseña el que lee de allí (K10).
- **Estados en el dominio** (`SubscriptionStatus`), con sus transiciones validadas:

  | Estado | Acceso | Se llega |
  |---|---|---|
  | `pending_payment` | Solo la pantalla de pago | Al verificar el email |
  | `active` | Completo | Pago confirmado. Cancelada, sigue así hasta el final del periodo pagado |
  | `grace` | Completo, con aviso | Un cobro falla |
  | `read_only` | Consultar y exportar (RN-12) | Vence la gracia, o acaba el periodo pagado tras cancelar |

  Volver a pagar devuelve la cuenta a `active` desde cualquiera. Al vencer la solo lectura, la cuenta se borra (ADR-039).
- **Los plazos los cuenta Kapataz**, con su `Clock` y los días de `platform_settings`, no Stripe. Los reintentos de Stripe se configuran en dos semanas, lo mismo que los 14 días de gracia: si el superadministrador cambia uno, hay que cambiar el otro en el panel, y la pantalla de plazos lo recuerda.
- **Webhooks.** Stripe no garantiza el orden de los eventos y puede repetirlos. Por eso:
  - la ruta verifica la firma sobre el cuerpo sin tocar, guarda el identificador en `payment_events` y encola una tarea, todo en una transacción, y responde. No lleva sesión ni CSRF;
  - la tarea **no aplica lo que dice el evento**: pide a Stripe el estado actual de esa suscripción y aplica ese. Un evento viejo que llega tarde no deshace nada;
  - el acceso se calcula con **todas** las suscripciones de ese cliente de Stripe, no solo con la del evento: quien paga dos veces por error y cancela una no pierde el acceso. Más de una activa genera un aviso en la zona de superadministración;
  - la cuenta se busca por el identificador de cliente de Stripe que guardó el servidor al crear el pago, nunca por el email ni por un dato del evento;
  - se rechaza un evento cuyo `livemode` no es el del entorno;
  - de cada evento se guardan el identificador, el tipo, la fecha y el objeto, no el contenido, que lleva datos personales.
- **Un solo pago abierto por cuenta:** pedir otro caduca el anterior, y con una suscripción activa no se crea ninguno.
- **Comprobación diaria** de todas las suscripciones contra Stripe, por si se pierde un webhook. Corrige el estado y lo anota en el log. Precisa «el estado solo cambia por webhook»: también lo cambian esta comprobación, que pregunta a Stripe, y los plazos que vencen. Nunca el navegador.
- **Cancelar no es cerrar la cuenta (D2).** Cancelar se hace en el portal de Stripe, vale hasta el final del periodo pagado y sigue RN-12. Cerrar la cuenta se hace en Kapataz y borra los datos a los 7 días (ADR-039). Pedir el cierre apaga la renovación y anularlo la vuelve a encender; no se devuelve la parte no usada del mes (K11).
- **Cuenta de cortesía:** no tiene suscripción ni pasa por estos estados. Deja de guardarse como una cuenta normal: `tenants.kind` gana el valor `courtesy` en la fase 5. Esa migración adapta además el trigger `KZF14`, que hoy solo admite una demostración bajo una cuenta `standard` y no deja cambiar `kind`: una cuenta de cortesía necesita su demostración, el único sitio donde puede emitir (RN-13), y hay que convertir las que ya existen. El rol de la aplicación puede insertar en `tenants`, así que el trigger le rechaza `courtesy`: solo entra por la función de la zona (ADR-031).
- **Sin factura de KodigoLab al suscriptor** por ahora: en el modo de pruebas bastan los recibos de Stripe. Es un pendiente del asesor.

Fuentes, consultadas el 27/12/2026: [webhooks de Stripe](https://docs.stripe.com/webhooks) (orden y repeticiones) y [reintentos](https://docs.stripe.com/billing/revenue-recovery/smart-retries).

## Consecuencias

- **Positivas**
  - Sin datos de tarjeta en nuestro servidor.
  - Recibos, reintentos y portal de cliente sin construirlos.
  - Las pruebas no dependen de Stripe gracias a `FakeSubscriptions`.
- **Negativas y mitigación**
  - Webhooks retrasados → la interfaz muestra «pago pendiente de confirmar» hasta recibirlo.
  - Webhooks repetidos o desordenados → `payment_events` sin repetición y transiciones de estado validadas en el dominio.
  - Dependencia de Stripe → `SubscriptionPort` permite cambiar de pasarela sin tocar el dominio.
- **Qué haría reconsiderarla**
  - Que Stripe deje de ofrecer PayPal para la cuenta de KodigoLab.
  - Comisiones que no quepan en la cuota.

## Verificación

- **import-linter:** `stripe` solo se importa desde `kapataz.infrastructure.payments`.
- `tests/integration/payments/test_webhook_firma.py`: un webhook con firma inválida se rechaza y no cambia el estado. `@pytest.mark.req("RF-PG-02")`.
- `tests/integration/payments/test_webhook_repetido.py`: el mismo evento dos veces produce un solo efecto. `@pytest.mark.req("RF-PG-02")`.
- `tests/integration/payments/test_retorno_navegador.py`: volver de la página de pago sin webhook no abre el acceso. `@pytest.mark.req("RF-PG-02")`.
- `tests/integration/payments/test_gracia_y_solo_lectura.py` con `FrozenClock`: tras un cobro fallido, la app sigue completa durante los 14 días de gracia y después pasa a solo lectura; pasados 90 días se inicia el borrado. `@pytest.mark.req("RF-PG-04")` y `@pytest.mark.req("RN-12")`.
- Eventos desordenados: un evento antiguo que llega después de otro no cambia el estado, porque manda lo que responde Stripe (`RF-PG-02`).
- **Escenarios** «Acceso tras pagar la cuota» y «Suscripción terminada».
- **Local y, desde el Bloque 12, producción,** con el modo de pruebas de Stripe (no hay staging, ADR-014). En el Bloque 10, alta y pago con tarjeta y con PayPal en modo de pruebas, con `stripe listen` para los webhooks, en cuentas habilitadas por el superadministrador (RN-13). El pago real es un pendiente legal (plan maestro, §1.5).
