# ADR-018 — Confirmación humana obligatoria para escrituras del agente

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-04. Borja aprueba, en la fase 1 del Bloque 6, la caducidad de 30 minutos, la firma con un secreto propio y el alcance del bloque. Ver «Precisiones del Bloque 6 (Borja, 04/12/2026)». Sigue aceptado.
- **Modificado:** 2026-12-08. Borja pasa el registro en `audit_events` a los Bloques 7 y 8. Ver la última precisión del Bloque 6. Sigue aceptado.
- **Modificado:** 2026-12-09 (cierre). Se cierra en la fase 4 del Bloque 6 la parte del bloque: la infraestructura de la propuesta. Lo que necesita herramientas de escritura llega con ellas en los Bloques 7 y 8. Ver «Cierre en el Bloque 6». Sigue aceptado.
- **Modificado:** 2026-12-15. Se añade lo hecho en la fase 2.5 del Bloque 7: primer ejecutor, tarjeta y registro del evento. La decisión no cambia. Ver «Precisiones del Bloque 7 (fase 2.5)». Sigue aceptado.
- **Modificado:** 2026-12-15 (cierre). Borja cierra la parte del Bloque 7. Ver «Cierre en el Bloque 7». Sigue aceptado.
- **Modificado:** 2026-12-16. Borja aprueba qué hace el agente al confirmar una factura, una rectificativa o un cobro. Ver «Precisiones del Bloque 8». Sigue aceptado.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RN-04, RN-05, RF-PR-03, RF-FA-01, RF-FA-08, RN-F-10, RN-F-11
- **Se cierra en:** Bloque 6. Cerrado el 09/12/2026 en su parte del Bloque 6, la infraestructura (ver «Cierre en el Bloque 6»), y el 15/12/2026 en la del Bloque 7, `proponer_presupuesto` con su ejecutor, la tarjeta y `audit_events` (ver «Cierre en el Bloque 7»). Las herramientas de factura, cobro y rectificativa, en el Bloque 8.

## Contexto

El agente tiene herramientas que crean o cambian datos con efecto fiscal: `proponer_presupuesto`, `proponer_factura`, `proponer_cobro` y `proponer_rectificativa` (§4.6). Un error del modelo, una petición mal entendida o una instrucción escondida en un PDF (RN-05, ADR-019) no puede acabar en una factura emitida o en un cobro registrado.

RN-04 exige que ninguna escritura se ejecute desde el agente sin confirmación explícita del usuario en la interfaz. RF-PR-03 añade que el agente siempre crea un borrador y lo muestra. Una factura emitida no se puede deshacer, solo rectificar (RN-F-02), así que «ejecutar y deshacer después» no sirve.

La confirmación tiene que resistir manipulación: una propuesta alterada en el navegador, reutilizada desde otra cuenta, confirmada dos veces o confirmada días después.

## Opciones consideradas

1. **El agente ejecuta y el usuario deshace si no está de acuerdo.**
   - Ventajas: flujo más corto en el chat.
   - Inconvenientes: incumple RN-04. Una emisión no se deshace, consume número y genera `BillingRecord`.
2. **Confirmación conversacional: el usuario escribe «sí» y el modelo llama a la herramienta de escritura.**
   - Ventajas: natural en un chat; no necesita componentes nuevos.
   - Inconvenientes: quien decide sigue siendo el modelo. Un PDF con instrucciones o una respuesta ambigua bastan para escribir. No hay prueba de qué vio el usuario.
3. **Propuesta guardada en el servidor y confirmada por identificador, sin firma.**
   - Ventajas: sencilla; el servidor conoce el contenido exacto.
   - Inconvenientes: la integridad depende de que nadie altere la fila ni el identificador; sin ligar a cuenta y usuario es vulnerable a reutilización.
4. **`PendingAction` firmada, con caducidad, ligada a cuenta y usuario, que solo confirma la interfaz.**
   - Ventajas: el modelo nunca escribe; la propuesta no se puede alterar sin que falle la firma; caduca; se ejecuta una sola vez.
   - Inconvenientes: más piezas (clave, endpoint, tarjeta en la UI) y un paso más para el usuario.

## Decisión

Se elige la opción 4.

- Las herramientas de escritura no ejecutan nada. Validan sus parámetros con su esquema Pydantic, definido en `application/agent`, y devuelven una `PendingAction` con la operación exacta, el `tenant_id`, el `user_id` y la fecha de caducidad (leída del `Clock`).
- La `PendingAction` va firmada con HMAC de 256 bits. La clave está en los secretos del servidor. La firma se compara con `hmac.compare_digest`.
- La interfaz muestra la propuesta con los botones Confirmar y Descartar. Solo un endpoint de la API, llamado desde esa tarjeta, confirma. El modelo no tiene ninguna herramienta de confirmación.
- Al confirmar, el servidor comprueba firma, caducidad, cuenta y usuario. Cualquier fallo o excepción es un rechazo (fallo cerrado).
- La confirmación ejecuta el mismo caso de uso que el formulario, con las mismas reglas: RN-F-10 rechaza un cobro superior al pendiente y RN-F-11 pide confirmar si se supera lo pendiente, también cuando propone el agente.
- Cada `PendingAction` se ejecuta una sola vez. Confirmarla dos veces, o un doble clic, no repite la operación.
- La confirmación queda en `audit_events` con el actor «agente con confirmación» (RF-FA-08).
- Un corte del SSE nunca ejecuta una escritura.
- La duración de la caducidad se fija en el Bloque 6.

## Consecuencias

- **Positivas:**
  - Cumple RN-04 por diseño, no por el comportamiento del modelo.
  - Limita el daño de una inyección de instrucciones: como mucho aparece una propuesta que el usuario ve y descarta (ADR-019).
  - El registro de eventos distingue lo que hizo el usuario de lo que propuso el agente.
- **Negativas y mitigación:**
  - Un paso más para el usuario. Se mitiga con una tarjeta clara que muestra el borrador completo (ui-ux).
  - La clave HMAC es un secreto más. Se guarda fuera del repo y de las imágenes (ADR-022, plataforma-entrega).
  - Hay que guardar qué propuestas se han ejecutado para la idempotencia. Es una tabla pequeña con la cuenta fijada (ADR-024).
- **Qué haría reconsiderarla:** que la interfaz deje de ser la única vía de uso (por ejemplo, una integración sin pantalla), o que la ley o el producto permitan escrituras automáticas sin revisión humana.

## Verificación

- `test_llm06_ninguna_herramienta_escribe_directamente`: recorre el registro de herramientas y comprueba que las de escritura solo devuelven `PendingAction` (`@pytest.mark.req("RN-04")`, `@pytest.mark.owasp("LLM06")` si se confirma el marcador para LLM, ver ADR-021).
- `test_llm06_pending_action_caducada` y `test_a04_firma_alterada_rechazada` (`req("RN-04")`, `owasp("A04")`).
- `test_a10_verificacion_falla_cerrada`: una excepción al verificar la firma equivale a rechazo.
- Prueba de idempotencia: una `PendingAction` confirmada dos veces, y un doble clic en Confirmar, emiten una sola factura.
- Escenario «Presupuesto por voz con precios del histórico»: el presupuesto no se guarda hasta pulsar Confirmar (`req("RF-PR-03")`).
- Regla Semgrep `comparacion-de-firma-con-==` en CI.
- Prueba de caos: cierre del navegador con una `PendingAction` abierta.

## Precisiones del Bloque 6 (Borja, 04/12/2026)

Aprobadas en la fase 1 del Bloque 6. Concretan la decisión sin cambiarla.

- **Caducidad:** una `PendingAction` caduca a los **30 minutos** de crearse, contados con el `Clock`. Confirmarla o descartarla después es un rechazo; queda como caducada.
- **Firma:** HMAC-SHA256 con un **secreto propio**, que no se comparte con ninguna otra firma ni clave del servidor. La firma se compara en tiempo constante (`hmac.compare_digest`).
- **Una sola ejecución:** los estados solo avanzan de pendiente a confirmada y de confirmada a ejecutada, o de pendiente a descartada o a caducada. Una `PendingAction` ejecutada no se vuelve a ejecutar.
- **Alcance del Bloque 6:** solo la infraestructura (dominio, firma, tabla y transiciones). Las herramientas de escritura y sus ejecutores llegan en los Bloques 7 y 8, y la tarjeta de confirmación de la interfaz, en el 7.
- **Registro en `audit_events` (Borja, 08/12/2026):** pasa a los Bloques 7 y 8, con el primer ejecutor y con la tabla `audit_events`, que aún no existe y que también necesita la emisión (RF-FA-08). En el Bloque 6 el registro de ejecutores está vacío, así que ninguna confirmación llega a ejecutar nada que registrar. Mientras tanto, la confirmación y el descarte quedan en la propia fila de `pending_actions` (estado y horas).

## Cierre en el Bloque 6 (09/12/2026)

Cerrado en la fase 4 del Bloque 6, en lo que el bloque construye: la propuesta firmada de punta a punta, sin ninguna escritura detrás. La decisión (opción 4) y las precisiones del 04/12/2026 y del 08/12/2026 no cambian.

### Decidido y hecho

- **Dominio** (`domain/assistant/pending_action.py`): estados pendiente → confirmada → ejecutada y pendiente → descartada o caducada; caducidad de 30 minutos contada con el `Clock`; contenido en JSON canónico (claves ordenadas, sin `float` ni `Decimal`: los importes van como texto) con su huella SHA-256. `confirm` comprueba cuenta, usuario, firma, estado y caducidad; cuenta, usuario y firma dan el mismo error, y una excepción al verificar es un rechazo.
- **Firma:** el puerto `PendingActionSigner` está en el dominio (Borja, 04/12/2026) y decide qué se firma (`signing_message`). `HmacPendingActionSigner` (`infrastructure/security/pending_action_signer.py`) firma con HMAC-SHA256 y `PENDING_ACTION_SECRET`, un secreto propio de al menos 32 bytes, obligatorio en producción, y compara con `hmac.compare_digest`. La regla de Semgrep contra `==` en firmas corre en CI.
- **Tabla** `pending_actions` (migración 0017), con RLS y la clave `(tenant_id, conversation_id, user_id)`: el contenido va en `text` para que no cambie ni un byte; un `CHECK` exige que la huella sea su SHA-256 y otro, que la caducidad no pase de 30 minutos. El trigger `pending_actions_check_update` (`KZR04`) deja el contenido inmutable y solo permite las transiciones de arriba; el paso a ejecutada lleva `WHERE status = 'confirmed'`, así que dos confirmaciones a la vez no ejecutan dos veces. Detalle en `docs/02-arquitectura.md` §5.3.
- **Endpoints:** `POST /api/pending-actions/{id}/confirm` y `POST /api/pending-actions/{id}/discard` (`api/routers/pending_actions.py`, casos de uso en `application/use_cases/pending_actions/`), con sesión, CSRF y 404 para una propuesta de otra cuenta o de otro usuario. Confirmar exige la suscripción activa (RN-12). El modelo no tiene ninguna herramienta que confirme.
- **Registro de ejecutores vacío** (`application/agent/action_executors.py`): solo admite herramientas de escritura, y el ejecutor recibirá la unidad de trabajo de la confirmación, así que la operación y los dos cambios de estado se confirman juntos o no se confirma nada. Sin ejecutor, confirmar es `PendingActionNotExecutableError` y la propuesta sigue pendiente.
- **Sin escrituras en el chat:** la ruta del chat solo ofrece las ocho herramientas de lectura (`ROUTE_TOOLS`, `domain/assistant/policy.py`). Una llamada del modelo a una de escritura no permitida en el turno se rechaza y queda en la traza (ADR-019).

Pruebas en verde: `test_llm06_ninguna_herramienta_escribe_directamente` (`tests/unit/domain/test_assistant_tools.py`); `test_llm06_pending_action_caducada`, `test_a04_firma_alterada_rechazada` y `test_a10_verificacion_falla_cerrada` (`tests/unit/domain/test_pending_action.py`); la idempotencia, con un ejecutor de prueba, en `test_doble_clic_en_confirmar_ejecuta_una_sola_vez` (`tests/e2e_api/test_pending_actions_api.py`), `test_dos_confirmaciones_a_la_vez_ejecutan_una_sola_vez` (`tests/integration/persistence/test_acciones_pendientes_sql.py`) y `test_llm06_una_accion_pendiente_se_ejecuta_una_sola_vez_en_la_base_de_datos` (`tests/integration/persistence/test_agente_sql.py`); y el contrato de confirmar y descartar en su camino feliz (`tests/contract/test_openapi_schemathesis.py`).

### Queda abierto, para los Bloques 7 y 8

Todo está en `docs/pendientes.md`, «Bloques 7 y 8»:

- las herramientas `proponer_*`, con su esquema Pydantic, y sus ejecutores. Al añadirlas a la ruta del chat cambia una vez el prefijo del caché (ADR-019);
- la tarjeta de confirmación de la interfaz (Bloque 7);
- `audit_events` con el actor «agente con confirmación» (RF-FA-08);
- RN-F-10 y RN-F-11 al confirmar, con el mismo caso de uso que el formulario;
- guardar el resultado del ejecutor, para que una segunda confirmación lo devuelva;
- las notas de seguridad de S6-15.

Quedan con ellas el escenario «Presupuesto por voz con precios del histórico» (`req("RF-PR-03")`) y la prueba de caos del cierre del navegador con una propuesta abierta.

**Criterio para cerrarlo del todo:** el primer ejecutor real (Bloque 7), con su tarjeta, su registro en `audit_events` y la idempotencia probada con una escritura de verdad, no con el ejecutor de prueba.

## Precisiones del Bloque 7 (fase 2.5, 15/12/2026)

Recogen cómo queda `proponer_presupuesto`, la primera herramienta de escritura con ejecutor. Siguen el diseño de la fase 1 del Bloque 7 (D5, P1, P5, P6 y P10; Borja, 10/12/2026) y no cambian la decisión.

- **Proponer.** El modelo solo da el cliente, el asunto, los conceptos, las cantidades y, si lo hay, el presupuesto parecido; el esquema no admite precios. El servidor calcula los precios y su origen con la regla de ADR-023, restituye los seudónimos por campo y firma el resultado. Si queda un seudónimo sin restituir, la llamada se rechaza. Máximo, 30 líneas.
- **Tarjeta.** Se pinta con la carga firmada, nunca con el texto del modelo. Llega por SSE en el evento `proposal`, con el mismo contenido que `GET /api/pending-actions/{id}`, que es lo que se lee al recargar. El navegador solo guarda el identificador.
- **Ejecutar.** `CreateQuoteFromProposal` usa la misma alta que el formulario (`create_quote_in`) dentro de la transacción de Confirmar: número, borrador, cliente nuevo si lo hay, resultado de la propuesta y evento `quote_created` con el actor `agent_confirmed` (ADR-035).
- **Volver a validar al confirmar.** El cliente y cada precio se comprueban contra el estado actual. Si algo difiere de lo firmado, la respuesta es 409 `propuesta-desactualizada` y no se guarda nada, tampoco el cliente nuevo. La propuesta sigue pendiente hasta que se descarta o caduca.
- **Segunda confirmación.** Devuelve el mismo presupuesto, sin crear otro.
- **Límites (P10).** Una propuesta por turno, tres vivas por conversación y diez decisiones (confirmar o descartar) por usuario y minuto (`api/rate_limit.py`, 429 con `Retry-After`). El contador de decisiones es del proceso.

Pruebas con una escritura de verdad:

- `test_dos_confirmaciones_a_la_vez_crean_un_solo_presupuesto` y `test_si_ya_no_esta_al_dia_no_queda_ni_el_cliente_nuevo` (`tests/integration/persistence/test_presupuesto_del_agente_sql.py`);
- `test_escenario_presupuesto_por_voz_con_precios_del_historico`, `test_un_segundo_confirmar_devuelve_el_mismo_presupuesto` y `test_al_undecimo_confirmar_o_descartar_en_un_minuto_responde_429` (`tests/e2e_api/test_propuestas_del_chat_api.py`).

## Cierre en el Bloque 7 (15/12/2026)

Se cumple el criterio que fijó el cierre del Bloque 6: hay un ejecutor real, con su tarjeta y su registro en `audit_events`, y la idempotencia está probada con una escritura de verdad contra PostgreSQL. Las revisiones de seguridad (fase 3) y de cierre (fase 4) no dejan abierto ningún hallazgo grave sobre la confirmación.

**Queda abierto** (`docs/pendientes.md`):

- para el Bloque 8, los ejecutores de factura, cobro y rectificativa, con RN-F-10 y RN-F-11, y el paso explícito de la emisión;
- sin bloque asignado, la prueba de caos del cierre del navegador con una propuesta abierta y la rotación del secreto de firma;
- dos propuestas con el mismo cliente nuevo, confirmadas a la vez, pueden crear dos clientes.

## Precisiones del Bloque 8 (16/12/2026)

Aprobadas por Borja con D5 de la propuesta 02. No cambian la decisión. Se programan en la fase 2.8.

- **Confirmar una factura o una rectificativa crea solo el borrador.** Emitir es siempre un paso aparte, en la pantalla de la factura, con su hoja de confirmación (RF-FA-01; S6-15). Ninguna herramienta emite, ni hay ejecutor que llame a `IssueInvoice`. Una propuesta confirmada con prisa no puede acabar en una factura que no se borra.
- **Confirmar un cobro lo deja registrado.** Se puede anular (ADR-037). Devolver y anular solo se hace desde la ficha: el agente no tiene herramienta para ello.
- **Importes.** El modelo no da precios: los de una factura directa salen de la regla de ADR-023, como en `proponer_presupuesto`, y los de una que sale de un presupuesto, de sus líneas. El importe de un anticipo o de un cobro sí lo da el usuario: el servidor solo lo acepta si esa cifra está en un mensaje suyo de la conversación; si no, la llamada se rechaza y el asistente pregunta. Un cobro sin importe lo calcula el servidor: es lo que vence ya (`due_now`), como concreta la fase 2.8b.
- **Al confirmar se vuelve a validar:** el estado del presupuesto o de la factura, lo pendiente de cobro (RN-F-10) y lo pendiente de facturar (RN-F-11). Si ha cambiado, 409 `propuesta-desactualizada`.
- **Aviso al superar lo presupuestado:** sale en la tarjeta, y se confirma otra vez al emitir.
- **Resultado:** la factura y la rectificativa, `invoice`; el cobro, `payment`, con enlace a su factura. Un borrador se puede borrar después, así que la tarjeta tiene que saber decir que ya no existe.

## Precisiones de la fase 2.8b (Borja, 17/12/2026)

No cambian la decisión; concretan cómo se cumple en el Bloque 8.

- **Alcance de `proponer_factura`:** una factura suelta a un cliente existente, con precios de ADR-023, y las cuatro fases de un presupuesto (completa, anticipo, certificación y final). Las líneas de una certificación se citan por concepto y el servidor busca la del presupuesto; si no la encuentra o hay varias iguales, la llamada se rechaza. Sin líneas adicionales ni garantía: se añaden en el editor del borrador.
- **Factura suelta sin precio:** si alguna línea no tiene precio en el catálogo ni en el histórico, la llamada se rechaza; no se crea una factura con importe 0.
- **Alcance de `proponer_rectificativa`:** todos los motivos menos el IVA mal aplicado, que se corrige desde «Corregir la factura». Las líneas se citan por concepto; un precio corregido solo vale si el usuario lo ha escrito, como el importe de un anticipo.
- **Cifras del usuario:** el servidor reúne las cifras de los mensajes del usuario de la conversación, en bruto, antes de seudonimizar, y sin contar las que forman parte de un número de documento («F-2026-0012»). Un importe que no esté entre ellas se rechaza.
- **Cobro sin importe:** se propone por lo que vence ya (`due_now`), no por todo lo pendiente; si no vence nada, la llamada se rechaza.
- **Al confirmar se recalcula todo** con la misma función que usa la pantalla y se compara con lo firmado: los borradores, el cambio de la rectificativa o lo que quedará pendiente tras el cobro. Si algo difiere, 409 `propuesta-desactualizada` y no queda nada hecho.
  - Lo que se compara es el contenido de lo que se crea: los borradores de la factura, el de la rectificativa y lo que quedará pendiente tras el cobro (R8-B-03, 22/12/2026). El aviso de superar lo presupuestado y el saldo que dejará la rectificativa no se comparan: son información de la tarjeta y no cambian lo que se crea. El aviso se vuelve a confirmar al emitir (`accepted_excess`); el saldo depende del día en que se calcula, y compararlo daría un 409 falso al cambiar de fecha.
- **Resultado en la API:** `result.exists` dice si lo creado sigue existiendo (un borrador borrado da `false`) y `result.invoice_id`, de qué factura es un cobro.

## Prueba de caos (fase 2.9 del Bloque 8, 17/12/2026)

Cierra la prueba de caos de «Verificación», que quedó sin bloque en el cierre del Bloque 7. No cambia la decisión.

`tests/e2e_api/test_caos_cierre_del_navegador.py` pide un presupuesto en el chat y corta el flujo SSE en cuanto llega el evento `proposal`, antes de `done`, con las dos formas en que el servidor ASGI avisa de que el cliente se ha ido: `http.disconnect` (ASGI 2.3, la de uvicorn) y un `OSError` al escribir (2.4). Comprueba que no se escribe nada, que el turno queda como «cortada» y suelta su hueco (el siguiente mensaje no recibe un 429), que la propuesta se confirma una sola vez si se vuelve antes de 30 minutos y que, pasados, caduca sin escribir nada. Al cerrar el navegador se pierde el `sessionStorage` de la conversación, así que la tarjeta no vuelve: la propuesta queda huérfana hasta que caduca.

## Dos confirmaciones a la vez (fase 2.9b del Bloque 8, 17/12/2026)

No cambia la decisión. `tests/integration/persistence/test_propuestas_de_facturas_a_la_vez.py` lo prueba con PostgreSQL y dos conexiones, con las dos transacciones abiertas a la vez (una barrera espera a que las dos hayan bloqueado su propuesta). Dos propuestas de cobro por todo lo pendiente de la misma factura: la cabeza de la cadena deja pasar una y la otra sale con 409 `propuesta-desactualizada`, sigue pendiente y no deja nada. Igual con dos propuestas de la factura completa de la misma obra, que bloquea el presupuesto: un solo borrador. Y la misma propuesta confirmada dos veces apunta un solo cobro. Sin el bloqueo de la cabeza, la prueba de los cobros falla: se apuntan los dos.
