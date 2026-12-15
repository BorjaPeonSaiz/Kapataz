# ADR-034 — Ciclo de vida y numeración del presupuesto

- **Estado:** Aceptado
- **Fecha:** 2026-12-10
- **Modificado:** 2026-12-15. Borja lo acepta al cerrar el Bloque 7 (fase 4), con el ciclo de vida probado en el dominio, en PostgreSQL y en la API.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-PR-01 a RF-PR-08, RN-02, RN-03, RN-04, RN-06, RN-07, RN-F-13 (historias HU-01, HU-02 y HU-19)
- **Se cierra en:** Bloque 7. Cerrado el 15/12/2026.

> Recoge la propuesta de la fase 1 del Bloque 7 (decisiones D1 a D3, aprobadas por Borja el 10/12/2026 con las respuestas P3, P4 y P9) y las decisiones D1, D2, D4 y D5 de `docs/07-diseno-presupuestos.md` §15 (Borja, 10/12/2026). Para no confundir las dos series, aquí se citan como «D1 de la fase 1» y «D1 de `docs/07`».

## Contexto

El modelo de presupuesto del Bloque 2 (`domain/billing/quote.py`) tenía estados y versiones, pero no decía cuándo se numera, qué queda fijo al enviar, qué falta para enviar ni cómo se caduca. El Bloque 7 lo pone en uso desde el formulario, el agente y el PDF, y hay varias fuerzas:

- **El número.** RF-PR-05 pide una numeración propia por año (`P-2026-0001`). Un presupuesto no es una factura: su serie no tiene que ir sin huecos ni lleva registro de facturación. La demo ya trae presupuestos `P-2026-00NN` cargados por `seed_demo` sin contador (M-5 del Bloque 3).
- **Lo que vio el cliente.** Un presupuesto enviado es una oferta: si cambia después, el profesional tiene que poder enseñar la versión que mandó. RF-PR-04 dice que modificar un enviado crea una versión nueva.
- **El borrador incompleto.** El agente propone un presupuesto sin saber si la obra es para un particular o una empresa ni la antigüedad de la vivienda, y algunas líneas sin precio (RN-06). El borrador tiene que existir así y decir qué le falta.
- **Enviar no lo hace la app** (RF-PR-08): el usuario comparte o descarga el PDF. «Enviado» significa que lo ha sacado para mandarlo.
- **Concurrencia.** El editor guarda solo; dos pestañas o dos dispositivos pueden pisarse.

## Opciones consideradas

1. **Número al enviar, con contador como las facturas.**
   - Ventajas: ningún borrador gasta número; la serie no tiene huecos.
   - Inconvenientes: el borrador no tiene con qué citarse en la pantalla, en el chat ni en la vista previa; hace falta un contador nuevo, que choca con los `P-2026-00NN` de la demo; y una serie sin huecos no aporta nada en un documento no fiscal.
2. **Número al crear el borrador, `MAX + 1` del año con bloqueo consultivo, sin contador.**
   - Ventajas: el borrador tiene número desde el alta («P-2026-0014»), igual en la pantalla, la tarjeta del agente y el PDF; convive con los números ya cargados, porque parte del máximo que hay; no necesita tabla nueva.
   - Inconvenientes: un borrador que no se envía deja su número ocupado. Se acepta: no se borran presupuestos en la v1 (P3), así que no quedan huecos por borrados.
3. **Editar en sitio también el enviado y guardar un historial aparte.**
   - Ventajas: un solo registro vivo.
   - Inconvenientes: incumple RF-PR-04 y obliga a reconstruir la versión enviada desde el historial.

## Decisión

Se elige la opción 2, con versiones inmutables al enviar.

### Número y cliente (D3 y D1 de la fase 1, P3)

- El número se asigna al crear el borrador (`Quote.create_draft`), con el año en curso en España (`domain/spain_time.py`). Lo da `QuoteRepository.next_number(series, year)`: `pg_advisory_xact_lock` sobre la cuenta, la serie y el año, y `MAX(number) + 1` de los presupuestos de esa cuenta, serie y año, en la misma transacción que el alta. La restricción única `uq_quotes_number` sigue siendo la última barrera.
- La serie es la de presupuestos de la cuenta: `P` (`Series.quotes()`) hasta que RF-CF-01 permita elegirla. El dominio no fija la letra, porque la demo del albañil usa `PA`.
- El número y el cliente no cambian nunca. La base de datos lo repite con el trigger `KZQ01` (UPDATE de `number`, `series`, `year` o `customer_id` en `quotes`).
- En la v1 no se borra ningún presupuesto, tampoco un borrador (P3). Lo único que se descarta es una versión nueva sin enviar (más abajo), que no gasta número.

### Versiones y envío (D1 de la fase 1; D1, D2 y D5 de `docs/07`)

- **Un borrador puede estar incompleto.** En borrador, `recipient_type` y `dwelling_over_two_years` pueden faltar, y las líneas pueden ir sin precio (RN-06). La validez es un número de días (`validity_days`, 30 por defecto hasta RF-CF-01, P9; de 1 a 365), sin fecha.
- **Enviar** (`Quote.send(clock)`) es compartir o descargar un borrador desde la interfaz (P4, con hoja de confirmación). Exige:
  - al menos una línea;
  - que **toda línea tenga precio**; un precio 0 puesto a propósito vale (D5 de `docs/07`);
  - el destinatario y, con un particular o una comunidad, la antigüedad de la vivienda (RN-F-13).

  Si falta algo, lanza `QuoteNotReadyToSendError` (slug `faltan-datos-para-enviar`) con la lista `missing` de `MissingQuoteData`: un dato por código (`lines`, `recipient_type`, `dwelling_over_two_years`) y uno por cada línea sin precio (`line_price` con su `line_id`). La API la pasa tal cual en el 422; el mensaje solo lleva códigos, nunca un concepto.
- **La fecha del presupuesto es la del envío** (D1 de `docs/07`). `send` guarda `sent_at` en la versión, y `valid_until` es el día del envío en España más `validity_days`. La vista previa de un borrador enseña la fecha de hoy como provisional (`valid_until_if_sent_on`). Las consultas del agente por periodo usan la fecha del último envío y, si no se ha enviado nunca, la del alta.
- **Una versión enviada no cambia**, ni ella ni sus líneas. Modificar un enviado (`revise`) crea la versión n+1 en borrador; el presupuesto pasa a borrador y la versión n sigue guardada tal cual. La base de datos lo repite con el trigger `KZQ02` (UPDATE o DELETE de una `quote_versions` con `sent_at`, e INSERT, UPDATE o DELETE de `quote_lines` de una versión enviada).
- **El envío no se revierte** (D2 de `docs/07`). Si el usuario cancela el menú de compartir, el presupuesto sigue enviado. No hay transición de enviado a borrador.

### Versión nueva sin enviar (D4 de `docs/07`)

- Mientras exista la versión n+1 en borrador (`has_unsent_version`), la versión enviada n no se acepta ni se rechaza: `accept` y `reject` lanzan `UnsentQuoteVersionError` (slug `version-nueva-sin-enviar`).
- `discard_new_version` descarta la versión n+1 y vuelve a la n, que sigue enviada, con el presupuesto otra vez en «enviado». Solo vale para una versión nueva sobre una enviada; la versión 1 de un borrador no se descarta, porque sería borrar el presupuesto (P3).
- Si la validez de la versión n pasa mientras la n+1 está en borrador, la tarea diaria no la caduca (el presupuesto está en borrador). Al descartar la n+1 vuelve a «enviado» y la siguiente pasada la caduca.

### Estados y actores

- Borrador → enviado → aceptado / rechazado / caducado, y de aceptado → facturado parcialmente → facturado (RF-PR-04).
- **Aceptar y rechazar solo desde el formulario.** El agente no tiene herramienta para ello. `audit_events` lo comprueba: esos eventos solo admiten el actor `user` ([ADR-035](ADR-035-registro-de-eventos-de-negocio.md)).
- **Caducar** lo hace una tarea diaria del worker, con el actor `system`. `expire(clock)` caduca un enviado cuya fecha de validez ya pasó en España (`is_expired_on`).
- **Duplicar** (`duplicate`, solo desde el formulario) crea un borrador nuevo, con su número, cuyas líneas con precio citan el presupuesto de origen como presupuesto parecido (`similar_quote` con `reference_kind = quote`, RN-06). Copia el asunto, las condiciones, las unidades y los días de validez. El destinatario y la vivienda son de la obra, así que solo se copian para el mismo cliente.

### Datos nuevos (D2 de la fase 1)

- **Versión:** `subject` (asunto, una línea de hasta 200 caracteres, como el del histórico, para indexarlo igual, P8), `conditions` (hasta 2000 caracteres, con saltos de línea y sin otros caracteres de control), `validity_days` y `sent_at`. El asunto y las condiciones no salen en el `repr`.
- **Línea:** `unit` (la que se imprime, hasta 20 caracteres), que filtra las muestras del precio habitual (ADR-023).
- **Origen del precio:** la mediana lleva `sample_count`, `minimum`, `maximum` y `excluded_count`, y el precio tiene que estar dentro del rango. Una cita lleva `reference_id` y `reference_kind` (`catalog_item`, `quote` o `historical_quote`), porque un presupuesto parecido puede ser de la app o del histórico (ADR-017).
- **Bloqueo optimista:** `Quote.lock_version`. El repositorio lo incrementa al guardar con `WHERE lock_version = :leído` y, si no actualiza ninguna fila, lanza `QuoteModifiedError` (slug `presupuesto-modificado`, 409). `ensure_lock_version` compara con el valor que trae la pantalla.

### Totales (D2 de la fase 1; D3 de `docs/07`)

- `quote_totals(version)` es una función pura, la misma para la pantalla, la tarjeta del agente y el PDF (RN-02, RN-03). Devuelve la base de las líneas con precio, cuántas no lo tienen, el peso del material, la decisión del tipo de la obra y una fila de IVA por tipo: la obra con su tipo y lo que va fuera de ella al 21 %, juntas si coinciden, como las facturas que saldrían (RN-F-13).
- Sin destinatario, o sin la vivienda cuando hace falta, no hay tipo: `vat_pending`, sin cuota ni total. Nunca se inventa un tipo.
- **El tipo lo decide siempre la regla.** No hay selección manual de 10 % o 21 % en el presupuesto (D3 de `docs/07`).
- Sin retención de IRPF (P9) ni inversión del sujeto pasivo: el presupuesto enseña el IVA que se repercutiría. La inversión la elige el profesional al facturar (RF-FA-05).

### Lo que no hace el dominio

- La migración 0019 (columnas, CHECK y triggers `KZQ01` y `KZQ02`), el repositorio y el contrato son de `backend-fastapi`. El detalle que necesitan está en `docs/02-arquitectura.md` §5.2.
- El dominio no genera identificadores: los recibe (`duplicate` recibe una función para los de las líneas).

## Consecuencias

- **Positivas:**
  - Un borrador se cita por su número desde que existe, en la pantalla, en el chat y en el PDF.
  - La versión que vio el cliente se conserva tal cual, en el dominio y en la base de datos.
  - Lo que falta para enviar se dice dato a dato y línea a línea, sin interpretar textos.
  - El IVA del presupuesto sale de la misma regla que el de la factura (`works_vat`), sin un selector que permita un 10 % que no cabe.
- **Negativas y mitigación:**
  - Un borrador abandonado deja su número ocupado. Se acepta (P3); el listado lo enseña y «Duplicar» reutiliza su contenido.
  - Un presupuesto a una constructora enseña IVA aunque la factura vaya después con inversión del sujeto pasivo. Se mitiga con el texto del PDF («IVA que se repercutiría») y se revisa con el asesor fiscal (ADR-033).
  - `MAX + 1` lee la tabla en cada alta. Con el índice único `(tenant_id, series, year, number)` es una lectura de índice; si algún día pesa, se pasa a un contador.
  - Los presupuestos que cargó `seed_demo` antes de la 0019 no tienen `sent_at` ni `validity_days`: la migración los rellena (`sent_at` = alta de la versión en las enviadas; `validity_days` = `valid_until` − fecha de alta, o 30; `valid_until` a NULL en los borradores).
- **Qué haría reconsiderarla:** que un presupuesto pase a tener efectos fiscales o se envíe desde la app; que Borja quiera borrar borradores (habría que decidir qué pasa con su número); que el asesor pida tratar la inversión del sujeto pasivo ya en el presupuesto.

## Verificación

- Dominio (`tests/unit/domain/test_quote.py`): estados y transiciones (`req("RF-PR-04")`), número del año de España al crear (`req("RF-PR-05")`), envío con su fecha y su validez, `faltan-datos-para-enviar` dato a dato y línea a línea, precio 0 que sí se envía, versión nueva que impide aceptar o rechazar y se descarta, duplicado que cita el origen (`req("RN-06")`), bloqueo optimista y totales con `vat_pending` y dos tipos (`req("RN-F-13")`).
- Base de datos (fase 2.1, `backend-fastapi`): `KZQ01` y `KZQ02` rechazan por SQL el cambio de número o cliente y cualquier cambio en una versión enviada o en sus líneas; dos altas a la vez reciben números distintos y consecutivos; el 409 del bloqueo optimista.
- Escenario «Presupuesto por voz con precios del histórico» (`req("RF-PR-03")`, `req("RN-06")`): criterio de terminado del Bloque 7.
