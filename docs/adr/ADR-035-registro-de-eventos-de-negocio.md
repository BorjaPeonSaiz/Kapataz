# ADR-035 — Registro de eventos de negocio (`audit_events`)

- **Estado:** Aceptado
- **Fecha:** 2026-12-10
- **Modificado:** 2026-12-15. Borja lo acepta al cerrar el Bloque 7 (fase 4), con el texto ajustado a lo construido: `result` es obligatorio y los eventos se guardan, pero aún no se enseñan.
- **Modificado:** 2026-12-16. Se definen los eventos de la facturación y quién puede ser su usuario (propuesta 02, Bloque 8). Ver «Precisiones del Bloque 8». Sigue aceptado.
- **Modificado:** 2026-12-27. Los eventos se borran con la cuenta (D3 de la propuesta 04, aprobada por Borja). Ver «Precisiones del Bloque 10».
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-FA-08, RF-PR-04, RN-04, RN-09, RN-10 (ADR-015, ADR-018, ADR-024, ADR-034)
- **Se cierra en:** Bloque 7 (presupuestos), cerrado el 15/12/2026; el Bloque 8 añade los eventos de la facturación

> Recoge la decisión D6 de la propuesta de la fase 1 del Bloque 7, aprobada por Borja el 10/12/2026, y la parte de dominio de D5 (resultado de una propuesta ejecutada).

## Contexto

RF-FA-08 pide un registro de los cambios de estado de facturas y cobros: quién hizo qué y cuándo. El Bloque 7 necesita lo mismo para los presupuestos, por tres motivos:

- **Quién lo hizo.** Un presupuesto lo puede crear el usuario desde el formulario o el agente con una propuesta confirmada (ADR-018). Aceptar y rechazar solo se hace desde el formulario, y caducar lo hace una tarea del sistema (ADR-034). Hace falta poder enseñarlo y comprobarlo.
- **Lo que no guarda el agregado.** `Quote` guarda su estado actual y la hora de envío de cada versión, pero no cuándo se aceptó o se rechazó ni quién.
- **Lo que no puede llevar.** El registro se conserva y se exporta, así que no puede guardar nombres, conceptos ni textos libres (ADR-015, RN-09). Los logs no sirven: no llevan datos de negocio y no se consultan desde la app.

Además, una propuesta del agente ejecutada (`PendingAction`) no decía qué creó: la tarjeta del chat no podía enlazar al presupuesto nuevo.

## Opciones consideradas

1. **Columnas de auditoría en cada tabla** (`accepted_at`, `accepted_by`…).
   - Ventajas: consulta directa.
   - Inconvenientes: una columna por transición y por tabla; no guarda la historia de varias versiones; cada bloque añade columnas.
2. **Tabla de eventos única, solo de inserción, con listas cerradas y detalles sin texto libre.**
   - Ventajas: una estructura para presupuestos, facturas y cobros; el dominio valida cada evento; la base de datos impide modificarlo; se lee por sujeto en orden.
   - Inconvenientes: los detalles van en `jsonb` y su forma la vigila el dominio, no un `CHECK` por evento.
3. **Event sourcing del presupuesto.**
   - Ventajas: la historia completa es la fuente de verdad.
   - Inconvenientes: desproporcionado para la v1; las facturas ya tienen su propio registro inmutable (ADR-012) y no encajan.

## Decisión

Se elige la opción 2.

### El evento en el dominio (`domain/audit/`)

- `AuditEvent` (dataclass inmutable) lleva `id`, `tenant_id`, `occurred_at` (del `Clock`, con zona), `actor`, `user_id`, `event_type`, `subject_id` y `details`. Se crea con `AuditEvent.record(..., clock)`, que lo valida entero.
- **Actor** (`AuditActor`): `user` (formulario), `agent_confirmed` (propuesta del agente confirmada, ADR-018) o `system` (tarea del worker). `user_id` falta si y solo si el actor es `system`.
- **Eventos** (`AuditEventType`), lista cerrada: `quote_created`, `quote_version_created`, `quote_sent`, `quote_accepted`, `quote_rejected` y `quote_expired`. Cada uno declara su tipo de sujeto (`AuditSubjectKind`, hoy solo `quote`), los actores que admite y sus detalles:

  | Evento | Actores | Detalles |
  |---|---|---|
  | `quote_created` | `user`, `agent_confirmed` | `source_quote_id` (id, opcional: al duplicar) |
  | `quote_version_created` | `user` | `version` (entero) |
  | `quote_sent` | `user` | `version` |
  | `quote_accepted` | `user` | `version` |
  | `quote_rejected` | `user` | `version` |
  | `quote_expired` | `system` | `version` |

- Con `agent_confirmed`, el evento lleva además `pending_action_id`, la propuesta que confirmó el usuario; con los otros actores no puede llevarlo.
- **Detalles sin texto libre:** solo un identificador, un entero no negativo o el valor de una enumeración cerrada. Nada de nombres, conceptos, importes con texto ni NIF. `details_json()` y `details_from_json()` pasan del dominio al `jsonb` y vuelven, validando otra vez al leer.
- El dominio no importa nada de la base de datos: el puerto es `AuditEventRepository` (`application/ports/audit.py`), con `add(event)` y `list_for_subject(subject_id)`, en la unidad de trabajo como `uow.audit_events`.

### En la base de datos (migración 0019, `backend-fastapi`)

- Tabla `audit_events`: `id uuid` PK, `tenant_id` (FK a `tenants`), `occurred_at timestamptz`, `actor text` con `CHECK` de los tres valores, `user_id` (FK a `users`) con `CHECK ((actor = 'system') = (user_id IS NULL))`, `event_type text` con `CHECK` de la lista, `subject_kind text` con `CHECK (subject_kind = 'quote')`, `subject_id uuid` **sin FK** (el sujeto puede ser de varias tablas) y `details jsonb` con `CHECK (jsonb_typeof(details) = 'object')`. `ck_audit_events_pending_action` exige `pending_action_id` en los detalles si y solo si el actor es `agent_confirmed`.
- Índice `(tenant_id, subject_id, occurred_at)` para leer la historia de un presupuesto.
- RLS como el resto de tablas de la cuenta (ADR-024): `tenant_id = current_setting('app.tenant_id')`.
- **Solo inserción:** el rol de la aplicación tiene `SELECT` e `INSERT`, sin `UPDATE` ni `DELETE`, y un trigger rechaza `UPDATE`, `DELETE` y `TRUNCATE` con SQLSTATE `KZA01`, también para el propietario. La excepción es la función de mantenimiento que vacía un espacio de demostración (§5.4 de la arquitectura), que solo actúa sobre ese tipo de cuenta, igual que con las facturas de la demo.
- **Misma transacción** que el cambio que registra: el caso de uso guarda el agregado y el evento en la misma unidad de trabajo. Si falla uno, no queda ninguno.
- El Bloque 8 amplía los `CHECK` de `event_type` y `subject_kind` (factura, rectificativa y cobro) en su migración.

### Resultado de una propuesta ejecutada (D5, parte de dominio)

- `PendingAction.mark_executed(clock, result)` guarda `ExecutionResult(kind, id)`: qué creó la propuesta. El tipo (`ExecutionResultKind`: `quote`, `invoice`, `payment`) tiene que ser el de su herramienta (`RESULT_KIND_BY_TOOL`), y solo una propuesta ejecutada lleva resultado.
- En `pending_actions` son dos columnas, `result_kind text` y `result_id uuid`, las dos nulas o las dos con valor, con `CHECK` del tipo y `CHECK (result_kind IS NULL OR status = 'executed')`. El trigger `KZR04` las deja escribir solo en la transición de confirmada a ejecutada.

### Precisiones del Bloque 8 (16/12/2026)

Se programan en las fases 2.1 a 2.4. Un solo tipo de sujeto nuevo, `invoice`: los cobros van en los detalles, para que la ficha de una factura lea su historia de una vez.

| Evento | Actores | Detalles |
|---|---|---|
| `invoice_draft_created` | `user`, `agent_confirmed` | `source_quote_id` (opcional) |
| `invoice_draft_deleted` | `user` | — |
| `invoice_issued` | `user` | `phase_type`; `source_quote_id` (opcional) |
| `corrective_issued` | `user` | `correction_type` |
| `payment_registered` | `user`, `agent_confirmed` | `payment_id`, `method` |
| `refund_registered` | `user` | `payment_id`, `method` |
| `payment_voided` | `user` | `payment_id` (el cobro o la devolución que se anula) |
| `quote_billing_closed` (sujeto `quote`) | `user` | `version` |

- **Emitir solo admite `user`.** Es la comprobación en el registro de que el agente nunca emite (ADR-018).
- **Sin importes en los detalles:** están en el cobro, que no se borra ni se edita (ADR-037).
- `corrective_issued` se escribe en la rectificativa; la ficha de la original la enseña a través de la relación entre las dos.
- El cambio de estado del presupuesto al facturarlo no tiene evento propio: lo explica el `source_quote_id` de la factura. Solo lo tiene cerrarlo a mano, sin factura (`quote_billing_closed`, ADR-033).
- **El usuario es de la cuenta** (S7-05). Un trigger (`check_user_of_account`, `KZA02`, migración 0021) exige que `user_id` sea de la cuenta del evento o, en un espacio de demostración, de su cuenta padre. Es `AFTER`, para que RLS rechace antes una fila de otra cuenta. Vigila también `conversations`, `agent_runs` y `payment_voids`. `KZA02` no se traduce: sería un error nuestro.
- **Se enseña.** La ficha de la factura tiene una sección «Historial». La de los presupuestos sigue sin pantalla.

### Precisiones del Bloque 10 (fase 1, 27/12/2026)

- **Al borrar una cuenta se borran sus eventos (D3).** No se anonimizan: sin la factura o el presupuesto al que se refieren no dicen nada, y conservarlos solo mantendría los identificadores de alguien que ha pedido irse. De la cuenta queda una fila en `platform_audit_events` (ADR-039).
- `KZA01` deja pasar un `DELETE` solo dentro de la transacción de la función de borrado de ADR-039, para una demostración o para una cuenta con la fecha de borrado vencida. Sustituye a la excepción de «En la base de datos», que solo hablaba de la demostración. `UPDATE` y `TRUNCATE` siguen prohibidos siempre.
- Cerrar la cuenta, anular el cierre, exportar y tocar el segundo factor no son eventos de negocio: no van aquí.

## Consecuencias

- **Positivas:**
  - La historia de un presupuesto (quién lo creó, cuándo se envió cada versión, quién lo aceptó) queda registrada sin columnas nuevas por transición. Ninguna pantalla la enseña todavía (`docs/pendientes.md`).
  - Las reglas de actor de ADR-034 («aceptar y rechazar solo desde el formulario», «caducar solo el sistema») se comprueban al crear el evento.
  - El registro no puede guardar datos personales: no hay campo en el que meterlos.
  - La tarjeta del chat enlaza a lo que creó la propuesta.
- **Negativas y mitigación:**
  - La forma de `details` la valida el dominio, no la base de datos. Se mitiga validando también al leer (`details_from_json`) y con una prueba de integración que inserta cada evento.
  - `subject_id` sin FK permite un id que no existe. Se mitiga porque solo escribe el caso de uso, en la misma transacción que el sujeto.
  - El registro crece sin límite. Se acepta en la v1: unos pocos eventos por presupuesto.
- **Qué haría reconsiderarla:** que haga falta reconstruir un presupuesto desde sus eventos, o que la exportación del registro pida firmarlo (en ese caso, encadenarlo como los registros de facturación de ADR-012).

## Verificación

- Dominio (`tests/unit/domain/test_audit_event.py`, `req("RF-FA-08")`): actores por evento, `pending_action_id` si y solo si `agent_confirmed`, `user_id` nulo solo con `system`, detalles fuera de lista o de tipo rechazados, hora sin zona rechazada y vuelta por JSON.
- Dominio (`tests/unit/domain/test_limites_y_resultado_de_propuestas.py`, `req("RN-04")`): el resultado solo en una propuesta ejecutada y con el tipo de su herramienta.
- Base de datos (fase 2.1, `backend-fastapi`): `KZA01` rechaza por SQL `UPDATE` y `DELETE`; RLS aísla las cuentas; los `CHECK` de actor y usuario; `KZR04` con las columnas del resultado.
- Casos de uso (fase 2.1): cada transición del presupuesto escribe su evento en la misma transacción.
