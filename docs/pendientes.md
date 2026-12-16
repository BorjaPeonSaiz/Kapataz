# Pendientes por bloque

Trabajo conocido que no es del bloque en curso, ordenado por el bloque que lo resuelve. Desde el 24/11/2026 (Borja) sustituye a la lista larga de «Pendiente» de `HANDOFF.md`, que se queda solo con lo del bloque en curso.

- Cada bloque empieza leyendo su sección y la pasa a `HANDOFF.md` → «Pendiente».
- El PR que resuelve una entrada la borra en el mismo diff.
- Lo que aparezca y no sea del bloque en curso se añade aquí, en la sección del bloque que lo resuelve, con su origen (hallazgo, fecha, agente).
- Lo que depende de terceros (asesor, abogado, Anthropic, proveedor de envío) está al final y en el plan maestro, §1.5.

## Bloque 8 (facturas), en curso

El reparto por fases está en `HANDOFF.md`. Cada fase borra de aquí lo que resuelve. Revisado en la fase 2.0 (16/12/2026) con §4 de la propuesta 02.

- R6-09 (revisión de cierre del Bloque 6, `revisor-codigo`, 09/12/2026), para el Bloque 8: el `set_config` de la cuenta y del `statement_timeout` está copiado entre adaptadores.
- Búsqueda (Bloque 5; Borja, 01/12/2026, decisión 7), para el Bloque 8: indexar las facturas que emite la app. Sus fragmentos no pueden enlazar el núcleo fiscal por clave foránea (`test_historico_separado`). Los presupuestos ya se indexan (ADR-007, «Bloque 7»).
- Búsqueda, al editar clientes (fase 2.6 del Bloque 7, 15/12/2026): el nombre del cliente va en el texto de los fragmentos. Hoy no se puede editar un cliente; cuando se pueda, hay que reindexar sus presupuestos en la misma operación.
- Cobros de la demo (fase 2.3 del Bloque 6, `qa-testing`, 08/12/2026): `tools/seed_demo.py` los registra con `check_payment` y el repositorio, porque aún no hay caso de uso de cobro. Cuando exista, pasar `seed_demo` a él.
- Conectar `IssueInvoice` a `bootstrap` con `SystemInfo` configurable (NIF de KodigoLab y número de instalación).
- Entrada en la demostración (S3-09, D1): el id sale siempre de la sesión, se comprueba `parent_tenant_id` y nunca se acepta uno del cliente. Diseño en `docs/08` §6.
- El chat fallaría dentro de la demostración (visto en la fase 2.0 al leer la migración 0017; no reproducido): `fk_conversations_user` y `fk_agent_runs_user` exigen que el usuario sea de la misma cuenta, y en la demostración es de la cuenta padre. Cambiar esas claves en la 0021 y probar un turno y una propuesta dentro de la demo.
- La suscripción y el límite de IA se comprueban con la cuenta en la que se trabaja: dentro de la demostración tienen que ser los de la cuenta padre (`docs/08` §6.2).
- `seed_demo` tiene que dejar `FK` como serie de facturas en «Mis datos» de la demo, porque su histórico ocupa las otras (`tools/demo_billing.py`).
- Los comentarios de `works_vat.py`, `phases.py` y `codes.py` citan «Pendiente para cerrar» de ADR-033 y la vivienda alquilada como pendiente: actualizarlos al tocar esos ficheros.
- Actualizar el estado del presupuesto al emitir.
- Traducir en la API los SQLSTATE de la migración 0003: `KZF00` (TRUNCATE), `KZF01` (numeración), `KZF02` (emitida inmutable), `KZF03` (rectificada no emitida), `KZF04` (fecha del contador que retrocede), `KZF07` (cadena) y `KZF12` (fase anterior no emitida).
- RF-FA-08: la emisión aún no escribe en `audit_events`. La tabla existe desde la migración 0019, con los eventos de los presupuestos (ADR-035).
- S2-05: se puede construir a mano una `Invoice` «emitida» sin pasar por `issue`.
- El doble en memoria (`tests/fakes/memory_uow.py`) no imita los triggers de S2-02 que atan la emisión al contador y al alta en la misma transacción; esas reglas solo se prueban contra PostgreSQL. Si los casos de uso de los Bloques 7 y 8 emiten de otra forma, añadir el caso a `tests/integration/persistence/test_doble_en_memoria.py`, que exige lo mismo al doble y a PostgreSQL (M-08, `qa-testing`, 30/11/2026).
- RN-F-04 entre años: con SQL directo se puede abrir el contador de un año anterior con una fecha anterior a la última emitida de la serie, o emitir con fecha futura (el dominio sí lo impide); exigir en `series_counters_advance` el máximo de la serie en todos los años y un margen sobre `current_date`.
- Una rectificativa sin presupuesto toma el destinatario de quien la crea; atarla al de la factura rectificada.
- PDF del presupuesto (fase 2.4 del Bloque 7, 15/12/2026):
  - sin los datos del profesional (RF-CF-01, aún sin pantalla), el PDF sale sin el bloque «De». Decidir si eso debe impedir el envío;
  - el PDF de un presupuesto enviado se genera cada vez, así que cambia si después cambian los datos del cliente o del profesional. Valorar guardar una copia de las partes al enviar, como hace la factura al emitirse;
- Unidad en las facturas emitidas: `LineItem` e `invoice_lines` no guardan la unidad, así que la propuesta de precios (ADR-023) no filtra por unidad sus muestras (`arquitecto-python`, 10/12/2026). Valorar añadirla en el Bloque 8.
- RF-CO-03 completo: solo enlazan las fuentes que son documentos del histórico; las facturas, los presupuestos y los clientes que cita el chat se muestran sin enlace hasta que tengan vista en la SPA (Borja, 08/12/2026). Los presupuestos ya la tienen (`/presupuestos/:id`, fase 2.3 del Bloque 7): falta enlazarlos y cambiar CA-CH-25. Se hace en el Bloque 8, junto con las facturas (Borja, 16/12/2026).
- S6-15 (revisión de seguridad intermedia del Bloque 6, `seguridad-ia`, 08/12/2026), lo que queda tras la fase 2.5 del Bloque 7:
  - la emisión de facturas lleva un paso explícito, distinto del del borrador (Bloque 8, con S6-12; consultarlo con la asesoría);
  - prueba de caos de ADR-018: cierre del navegador con una propuesta abierta.
- **schemathesis, caminos felices** (`qa-testing`, 30/11/2026), lo que queda tras la fase 2.7 del Bloque 7: las operaciones de facturas, cuando existan (Bloque 8). Las de documentos, presupuestos, catálogo y propuestas ya lo tienen, con datos reales de la cuenta (`tests/contract/test_openapi_schemathesis.py`). `/api/documents/events` sigue fuera, porque el flujo no termina.
- S7-05 (revisión de seguridad del Bloque 7, `seguridad-ia`, 15/12/2026, baja), para el Bloque 8: la base de datos no comprueba que `audit_events.user_id` sea de la cuenta del evento. Hoy no es explotable, porque el id sale siempre de la sesión. Trigger `BEFORE INSERT` que exija un usuario de la cuenta o de su cuenta padre (la demo), con su prueba, antes de que la tabla registre la facturación (`backend-fastapi`).
- Revisión de cierre del Bloque 7 (`revisor-codigo`, 15/12/2026; aplazado por Borja, mismo día):
  - R7-B-03: un presupuesto se lee en varias consultas sin una instantánea común, así que una lectura que coincide con un guardado puede mezclar dos estados (`quote_repository.py`). Leer en una sola consulta o en una transacción `REPEATABLE READ`;
  - `AuditEventRepository.list_for_subject` solo lo usan las pruebas: la historia de un presupuesto se guarda, pero ninguna pantalla la enseña (ADR-035). Decidirlo al diseñar la de las facturas (RF-FA-08).

## Bloque del botón «Cargar datos de ejemplo» (RF-CF-04)

- `gen_synthetic` exporta el contenido de la demo a un JSON empaquetado con la app y un adaptador lo carga sin Faker (Borja, 20/11/2026).
- El endpoint. Además de `LoadDemoSpace`, tiene que llamar a `issue_demo_billing` (`tools/seed_demo.py`), que emite las facturas de la serie `FK` y registra sus cobros, cada factura en su propia transacción, porque el trigger admite una sola emisión por transacción. Si una emisión falla, el espacio queda cargado sin parte de la facturación; la función de vaciado tiene que poder borrar también las emitidas de una demo (RN-13). Origen: fase 2.3 del Bloque 6, `qa-testing`, 08/12/2026.
- La función de vaciado: borra todo lo ligado al id (ficheros, `audit_events`, cola); `professional.tenant_id` no tiene `ON DELETE CASCADE`.
- Espacio de demostración (RN-13): los triggers impiden borrar sus facturas emitidas; la función de mantenimiento necesitará una excepción controlada.
- Los fragmentos de las facturas de la demo se enlazan sin clave foránea (ADR-007, «Bloque 8»): la función de vaciado los borra aparte.
- `seed_demo` lanzado en el host guarda los PDF del histórico en el `UPLOADS_DIR` del host, no en el volumen `kapataz-uploads`; para que la app los vea hay que ejecutarlo en `kapataz-tools` con `samples/` y `evals/` montados en solo lectura (`plataforma-entrega`).
- Cuentas de cortesía: hoy se crean como cuenta normal (`tenants.kind = 'standard'`; el CHECK de la migración 0001 solo admite `standard` y `demo`). El glosario (30/11/2026) recoge ese estado. Propuesta de `arquitecto-python`: añadir `courtesy` a `TenantKind` y al CHECK cuando llegue el paso al espacio de demostración (RN-13, RF-CF-04), con su migración, el trigger `tenants_check_hierarchy` (hoy el padre de un `demo` tiene que ser `standard`) y el glosario a la vez.
- S7-04 (revisión de seguridad del Bloque 7, `seguridad-ia`, 15/12/2026, media): `KZQ02` impide borrar las versiones enviadas de un presupuesto y sus líneas, también en una demo, así que el vaciado fallaría en cuanto hubiera una. Necesita la misma excepción controlada que las facturas emitidas, con una prueba del vaciado con presupuestos enviados. Para el borrado de una cuenta, Bloque 10.

## Bloque 9 (voz)

- Memoria del worker con Whisper (`arquitecto-python`, cierre de ADR-007, 02/12/2026). Desde el Bloque 5, el worker carga jina (unos 0,7 GiB), spaCy y Tesseract, con un límite de 2 GiB. Hay que medir si Whisper cabe junto a ellos o si la transcripción va en un worker o una cola aparte (ADR-011, ADR-026).

## Bloque 9b (fotos de documentos y compras a proveedores)

Alcance y decisiones aprobadas por Borja el 16/12/2026: `docs/propuestas/01-fotos-y-compras.md`.

- Depende de que el profesional tenga su NIF registrado, para distinguir lo propio de lo del proveedor. Se espera resuelto en el Bloque 8; si no, entra aquí.
- Comprobar con un iPhone real que Safari convierte a JPEG las fotos HEIC cuando el campo solo acepta `image/jpeg`. La fuente es un informe de error de WebKit, no documentación.
- Borja: unas 20 fotos con su móvil de documentos sintéticos impresos, para la fase 3 (D8).
- Fijar el umbral de acierto de la lectura de fotos con la primera medida. Si sale mal, consultar a Borja la dependencia de OpenCV para corregir la perspectiva (D7).
- La extracción y la clasificación de compras con Claude real van en la campaña de pago, antes de la 1.0.0.

## Bloque 10 (cuenta, pagos, PWA y operación)

- Menores de la revisión de cierre del Bloque 6 (`revisor-codigo`, 09/12/2026; reparto de Borja, mismo día): R6-19, middlewares duplicados (con los límites del chat y la prueba de carga de RNF-16), y R6-13 (parte de la SPA), `accountId` → `userId` en `features/chat/storage.ts` y `stores/chat.ts`.
- Aplazado del Bloque 8 (propuesta 02, §4; Borja, 16/12/2026), de la revisión de cierre del Bloque 7 (`revisor-codigo`, 15/12/2026) y de las de seguridad:
  - R7-B-04: que no haya dos conceptos activos con el mismo nombre solo lo comprueba la aplicación, comparando en minúsculas; dos altas a la vez pueden crear dos. Índice único parcial sobre los activos, con su migración;
  - dos propuestas del agente con el mismo cliente nuevo, confirmadas a la vez, pueden crear dos clientes (`create_quote_from_proposal._customer`, comprobación sin bloqueo). Visto al leer el código; no reproducido;
  - R7-F-25, en parte: la SPA repite dos reglas del servidor, el tipo reducido (compara con «10») y el mínimo de 3 muestras de RN-07. Que los dé la API;
  - S6-15: rotación del secreto de firma sin que sigan valiendo las propuestas firmadas con el anterior;
  - sugerencias del catálogo (misma revisión de seguridad, observación): pueden salir de un documento marcado como sospechoso y aprobado, y el texto pierde esa marca. Valorar no sugerir conceptos de esos documentos.
  - validar el logotipo (formato, dimensiones y tamaño) cuando se pueda subir: hoy no hay pantalla que lo suba.
- Reindexado de la búsqueda para todas las cuentas (`--all`; Bloque 5, decisión 9): necesita enumerar cuentas bajo RLS con una función `SECURITY DEFINER` de metadatos; confirmar que cabe en ADR-024.
- **F-03** (Borja, 23/11/2026): el registro enumera cuentas por el tiempo de respuesta, porque el SMTP es síncrono y solo se envía si el email es nuevo; con el registro cerrado, el 403 revela la lista de emails habilitados. Con la cola de procrastinate ya se puede enviar el email desde ella.
- Límite de intentos de login y bloqueo creciente (ADR-025).
- Cambio y recuperación de contraseña (RF-AC-03): deben pasar por `application/use_cases/password_change.py::replace_password`, que revoca todas las sesiones (limpieza, 30/11/2026).
- Los enlaces de verificación caducados sin usar guardan el hash de la contraseña para siempre: purgarlos periódicamente o borrar el hash al caducar (limpieza, 30/11/2026).
- F-04: el límite de Argon2 (2 a la vez, 6 en espera) es por proceso; si hay varios workers de uvicorn, se multiplica.
- F-04 sin límite por IP (revisión de seguridad del PR #9, 01/12/2026): una sola IP puede ocupar los 8 huecos de Argon2 y dejar sin login a todo el mundo. Va con el límite de intentos de ADR-025.
- F-02, riesgo residual (revisión de seguridad del PR #9, 01/12/2026): el aviso del email no ayuda si quien se registra recibe dos emails iguales y abre el del atacante. Para cerrarlo sin cambiar el modelo: pedir la contraseña en la página de verificación y compararla con `email_verifications.password_hash`. Con el registro cerrado (RN-13), riesgo bajo.
- Service worker de la PWA (volver a añadir `vite-plugin-pwa` sin cachear `/api`).
- Copias fuera del servidor, archivado de WAL y copia de `kapataz-uploads`.
- Alerta de cola atascada (ADR-026), con el resto de la monitorización; umbral por fijar (Borja, 24/11/2026). Hasta entonces, el worker lo vigila solo el healthcheck de Compose.
- RNF-10: contrastes automáticos.
- S4-10: sin tope de flujos SSE por cuenta; cada aviso relee la base de datos por cada suscripción y la sesión solo se comprueba al conectar. Tope por cuenta y sesión, y cortar los flujos al cerrar sesión.
- S5-09 (RGPD, revisión de seguridad del cierre del Bloque 5, `seguridad-ia`, 02/12/2026), con el borrado de cuenta (RF-AC-06):
  - `chunks` y `chunk_embeddings` son datos derivados del histórico y, desde el Bloque 7, de los presupuestos enviados, con nombres de clientes (en el texto del fragmento): deben entrar en el RAT, en la EIPD y en los plazos de conservación, como los documentos de los que salen;
  - su clave foránea a `tenants` no tiene cascada, así que el borrado de cuenta tiene que borrarlos antes (o llegar a ellos por la cascada del histórico y de los presupuestos) y comprobar que no queda ninguno.
- S4-11 (RGPD, con RF-AC-06): no se pueden borrar los documentos descartados o excluidos ni su PDF; borrarlos si no tienen histórico, y que el cierre de cuenta elimine `<UPLOADS_DIR>/<tenant>/`. Los plazos de conservación, con la asesoría.
- RN-12 en la revisión: la sesión no dice si la suscripción está activa, así que la pantalla solo pasa a solo lectura tras el primer `suscripcion-inactiva`. Llevar el estado de la suscripción en la sesión.
- Consumo de IA visible para el usuario: cuántos tokens lleva gastados y cuándo se renueva el límite mensual (P4 de `docs/05-diseno-importacion.md` §11; Borja, 25/11/2026). Hasta entonces, el aviso del límite solo sale cuando falla el primer documento. Incluye `GET /api/usage` para RF-UC-01 («puede ver su consumo»), junto al paso del límite a `platform_settings`. Desde el Bloque 6, el chat avisa al 80 % dentro del flujo de cada turno (Borja, 08/12/2026).
- Botón «Parar» en el chat para cortar una respuesta en curso, pensado para respuestas largas con mala cobertura (D4 de `docs/06-diseno-chat.md`; Borja, 08/12/2026).
- Límites del chat en la prueba de carga con k6 (RNF-16; Borja, 09/12/2026). Se quedan sin tope global: 1 turno en curso y 10 por minuto por cuenta (`ChatLimitsMiddleware`), 10 s de seudonimización y 5000 documentos sumados. El riesgo está en el ejecutor de spaCy, de un solo hilo: con 100 cuentas a la vez, la cola podría pasar de los 10 s (`unavailable`) o incumplir RNF-04. Medirlo, y si no llega, valorar 2 hilos (con la memoria de la api) o un tope global de turnos.
  - S6-R-02 (revisión de los arreglos del Bloque 6, `seguridad-ia`, 09/12/2026, media): si una llamada se cuelga (spaCy, o una expresión regular con retroceso catastrófico ante un texto preparado), el hilo no se puede parar. El chat queda en `unavailable` para todas las cuentas hasta reiniciar, y nada lo detecta. Hay que detectarlo: apuntar «ocupado desde» y marcar la api como no lista para que Docker la reinicie, o usar un proceso hijo que se pueda matar. Con una prueba de dos llamadas seguidas, la primera colgada (`backend-fastapi`).
- S5-01, lo que queda (revisión de seguridad del cierre del Bloque 5, `seguridad-ia`, 02/12/2026; pasa aquí en el cierre del Bloque 6, `arquitecto-python`, 09/12/2026). El problema es el de S6-R-02, pero en el worker: el tiempo máximo del indexado cancela la espera y no el hilo de ONNX. Desde el cierre del Bloque 5 se vectoriza un fragmento por llamada, así que tras el corte solo sigue uno. Pero una llamada nativa colgada para siempre dejaría el modelo bloqueado hasta reiniciar el worker (`infrastructure/queue/worker_app.py`, `INDEXING_TIMEOUT_SECONDS`). Cortarla de verdad exige el modelo en otro proceso; valorarlo con S6-R-02 o si se ve en la operación. El resto de S5-04 quedó hecho en el Bloque 6.
- **ADR-028, lo que no es de la campaña de pago** (cierre parcial de ADR-028, `arquitecto-python`, 09/12/2026):
  - `AI_MONTHLY_TOKEN_LIMIT` y `AI_GLOBAL_MONTHLY_TOKEN_LIMIT` pasan a `platform_settings` y el superadministrador fija el límite de cada cuenta (RF-SA-03). Las cuentas de cortesía tienen hoy el mismo que cualquier cuenta, porque se guardan como `standard`; su límite propio va aquí (RF-SA-04).
  - Orden de administración que escribe en `platform_settings` el modelo y el `effort` de cada ruta, con su registro de cambios (RF-SA-02, RF-SA-06), junto al paso de los límites. Es requisito previo de la campaña de evaluación de pago, que la usa en su base de datos de medida (cierre de ADR-005; Borja, 09/12/2026).
  - La alerta de gasto de IA, con su runbook (ADR-028, «Decisión»), con el resto de la monitorización. Hoy, alcanzar el tope global solo se registra en el log como alerta de la plataforma, sin la cuenta ni cifras.
  - El periodo del límite: hoy, el mes natural en la hora de España, porque no había suscripciones. Decidir si pasa al periodo de la suscripción.
- S6-13 (revisión de seguridad intermedia del Bloque 6, `seguridad-ia`, 08/12/2026; Borja, 09/12/2026): aviso en el chat de que se habla con una IA (art. 50 del Reglamento de IA) y de qué datos se envían a Claude (RGPD, en coherencia con el RAT y la EIPD). Microcopia de `ui-ux` y SPA.
- Listar y reabrir conversaciones del chat (`GET /api/conversations` y sus mensajes). En el Bloque 6, la SPA solo mantiene la conversación en curso (`sessionStorage`) y el panel «cómo lo he calculado» no se reconstruye al recargar, porque la tabla de equivalencias no se guarda (Borja, 08/12/2026).
- Revisión de seguridad del Bloque 7 (`seguridad-ia`, 15/12/2026; aplazado por Borja, mismo día):
  - S7-03 (media): una cuenta puede acaparar el único proceso de la API. Un presupuesto no tiene tope de versiones y el listado las carga todas con sus líneas; guardar con `use_proposal` hace dos consultas por línea, hasta 200 líneas; y el PDF tiene 2 huecos globales, sin límite por cuenta. Tope de versiones en el dominio, listado solo con la versión actual, cada concepto y unidad una sola vez, y límite por cuenta en el PDF y en estas rutas. Medirlo con la prueba de carga de RNF-16 y ampliar T-07 del modelo de amenazas;
  - S7-04 (media), con el borrado de cuenta (RF-AC-06): `KZQ02`, `KZA01` y la clave foránea de `audit_events.user_id` impiden borrar los presupuestos enviados, los eventos y el usuario. Decidir si los eventos se borran o se anonimizan (ADR-035); los plazos, con la asesoría;
  - S7-06 (baja): si la sesión caduca o se cierra en otra pestaña, la pantalla abierta conserva sus datos (cliente e importes) hasta que se navega. Al perder la sesión en una ruta con `requiresAuth`, ir al acceso;
  - observaciones sin comprobar: un carácter NUL en una búsqueda o en un texto puede dar un 500, y `WEB_CONCURRENCY` en el servidor multiplicaría los límites por proceso (fijar `--workers 1`).

## Mejoras de la importación, sin bloque asignado (Borja, 25/11/2026)

Propuestas de `docs/05-diseno-importacion.md` §11 que no entran en el Bloque 4:

- **P3:** reintentar varios documentos a la vez, o reintentar solo los que fallaron por el límite de IA cuando este se renueve. Hoy se reintenta de uno en uno.
- **P6:** número de documentos por estado en los filtros del listado.
- **P7:** ver la extracción original junto a la corregida. No hace falta mientras nadie lo pida.

## Bloque 11 (pulido y portafolio)

- Invisibles Mn que `compatible_view` aún no quita, como U+17B4 y U+17B5 (vocales inherentes jemeres). SL2-03 se cerró en el Bloque 6 con una lista explícita de invisibles que no son Cf; ampliarla si aparece otro (`ingeniero-ia`, 09/12/2026, baja).
- CA-CH-35 y CA-CH-38 del chat (`docs/06-diseno-chat.md`) con Playwright: elementos interactivos de al menos 44 × 44 px a 360 px de ancho, y sin desplazamiento horizontal a 320 px y zoom 200 % con un texto largo sin espacios. Se hacen junto con la automatización de los escenarios Gherkin con Playwright (plan maestro, Bloque 11). Aplazado por Borja el 08/12/2026, en la fase 2.3 del Bloque 6 (propuesta de `qa-testing`).
- Chat, resto de la auditoría en navegador de la fase 2.7 del Bloque 7 (15/12/2026; Chromium con axe-core). Son del Bloque 6:
  - a 320 px, la cabecera del chat con conversación abierta («+ Nueva» y «Cerrar sesión») mide 343 px y desplaza la página (CA-CH-38);
  - cuatro avisos moderados de axe de buenas prácticas, no de WCAG: el `h3` de «Fuentes» salta un nivel, hay dos `banner` sin nombre que los distinga y la caja de escribir queda fuera de las regiones.
- Pasar a Playwright, con esa automatización, la auditoría que la fase 2.7 del Bloque 7 hizo con un guion suelto: axe, 44 px a 360 px, sin desbordes ni recortes a 320 px, `h1` único y movimiento reducido en las pantallas de presupuestos y catálogo (CA-PR-109, 113, 115, 116 y 119). Hoy no hay ninguna prueba automática que lo repita.

## Bloque 12 (despliegue y VERI*FACTU)

- **Límite de gasto en la consola de Anthropic** (ADR-028; Borja, 08/12/2026): fijarlo en el espacio de trabajo de producción antes del primer despliegue. Es la segunda barrera del tope global de consumo, que no bloquea entre cuentas: si varias reservan a la vez, el exceso queda acotado por esas reservas.

### Despliegue en el VPS (respuestas del administrador del 12/11/2026, recogidas en ADR-014)

- Servidor de referencia (Bloque 5, 01/12/2026): ningún documento lo define, aunque lo usan el criterio de terminado del Bloque 5, RNF-14 y RNF-16 (hueco 23 de `docs/04` §9). Fijarlo (el VPS compartido con KronoQR) y repetir allí la medida del reindexado completo de la demo, hecha de forma provisional en el portátil con los límites del worker.
  - **Con jina** (modelo de producción desde el 02/12/2026), el reindexado tarda en el portátil 28-30 s y 32 s (electricista y albañil) desde la fase 4, con los fragmentos de uno en uno; antes, 86 s y 109 s (`docs/operacion/despliegue.md` §12.5). Esas medidas no incluyen los presupuestos de la app, que se reindexan desde el Bloque 7. En el servidor tiene que bajar de 2 min; si no, ADR-007 se reconsidera.
  - **Memoria:** dimensionar el servidor para un worker y un `kapataz-tools` de 2 GiB y una api de 2 GiB (medida del Bloque 6, `despliegue.md` §12.5), además de PostgreSQL y lo que ya corre en el VPS.
- Respondido: el proxy es el nginx de KronoQR; la red compartida es `kronoqr-app` (172.18.0.0/16 de confianza); los secretos van en `/opt/kapataz/.env`; `kapataz.kodigolab.es` es producción y no habrá staging (Borja, 12/11/2026); volúmenes `kapataz-db-data` y `kapataz-uploads`; despliegue manual por imagen etiquetada y vuelta atrás a la etiqueta anterior.
- Al desplegar la primera versión, el administrador añade al nginx el bloque de `kapataz.kodigolab.es`, apuntando a `kapataz:8000`, con redirección a HTTPS, cabeceras `X-Forwarded-*`, `proxy_buffering off` y tiempos de espera de 300 s para el SSE, y `client_max_body_size 50m`. La subida de PDF de la app admite 41 MiB por petición (2 PDF de 20 MiB; ADR-010, S4-01), por debajo de esos 50 MiB; comprobarlo con la fila «Tamaño de subida» de `docs/operacion/despliegue.md` §8.
- Con el SMTP de producción, abrir un email de verificación real: comprobar el aviso de F-02 («si no reconoces este registro, no abras el enlace»), que el enlace apunta a `https://kapataz.kodigolab.es/verificar-email` y que caduca a las 24 horas. En local no se puede ver, porque `EMAIL_BACKEND=fake` no guarda nada (01/12/2026).
- Pedir al administrador (S4-13): un `limit_req` y un `limit_conn` por IP para `location = /api/documents` en el bloque de `kapataz.kodigolab.es`, según la propuesta comentada de `docs/operacion/despliegue.md` §10 (2 subidas a la vez y unas 10 por minuto por IP). La api ya exige sesión antes de leer el cuerpo y limita a 2 las subidas de una cuenta (ADR-010), pero no puede frenar a varias cuentas o muchas conexiones desde una misma IP antes de que lleguen. Las zonas `limit_req_zone`/`limit_conn_zone` van en el contexto `http` del nginx compartido, así que las decide él; anotarlo en ADR-014 cuando conteste.
- S5-05 (revisión de seguridad del cierre del Bloque 5, `seguridad-ia`, 02/12/2026): la api y el worker tienen salida a internet. Comprobar una vez, con red y con `tcpdump` o `strace`, que onnxruntime 1.32 (con `ORT_DISABLE_TELEMETRY=1`) y huggingface_hub (con `HF_HUB_OFFLINE=1` y `HF_HUB_DISABLE_TELEMETRY=1`) no abren ninguna conexión al cargar el modelo y calcular. Después, restringir la salida de la red `kapataz-egress` a la API de Anthropic y al SMTP.
- Requisitos del servidor (`docs/operacion/despliegue.md`): Docker con Compose v2 2.24 o posterior, git, age y un usuario de despliegue en el grupo `docker`; `.env` con permisos 600; la clave pública de age en `.deploy/backup-recipients.txt`; confirmar la subred real de `kronoqr-app`.
- Corregido en su propuesta: la clave es `ANTHROPIC_API_KEY`, no `OPENAI_API_KEY`; hasta la 1.0.0 las imágenes se etiquetan por commit (ADR-032); solo el servicio `kapataz` entra en `kronoqr-app` y la base de datos queda en una red interna.
- Pedir al administrador que la base de datos de KronoQR no esté en `kronoqr-app`, y anotarlo en ADR-014.
- Confiar en toda la subred de `kronoqr-app` permite que cualquier contenedor de KronoQR falsee `X-Forwarded-For` y `X-Forwarded-Proto` (riesgo aceptado en ADR-014 y T-69). Si se quiere cerrar, fijar la IP del nginx. En local, nginx ve siempre la puerta de enlace de Docker Desktop, así que la IP real del cliente solo se prueba en producción.
- `tests/e2e_api/test_transporte.py` contra producción, tras el primer despliegue.
- Ensayo en local, con Docker, del despliegue y de una vuelta atrás que sí se complete, con los scripts de SL-02, antes del primer despliegue (`docs/operacion/despliegue.md` §6). La vuelta atrás rechazada y la comprobación con `KAPATAZ_CHECK_IMAGE` ya se ensayaron el 01/12/2026, en un clon desechable. Falta el resto, porque no puede correr junto a la pila local: comparte el proyecto `kapataz`, los volúmenes y redes con nombre fijo y el alias `kapataz` en `kronoqr-app`. Hay que hacerlo con la pila local parada.
- SL2-01 (segunda pasada de seguridad del PR #9, 01/12/2026, baja): si `rollback.sh` se interrumpe (Ctrl+C, corte de SSH) durante la comprobación, `/opt/kapataz` queda en el commit destino con la versión anterior en marcha, y el siguiente `deploy.sh` tomaría ese commit como `previous_commit`. Además, `rollback.sh` no exige un árbol limpio como `deploy.sh`. Arreglo propuesto: comprobar el Compose destino sin checkout (`git show <commit>:docker-compose.yml` a un directorio temporal y su ruta a `check-compose-env.sh`) y hacer el checkout solo tras una comprobación correcta, con la guarda `git diff --quiet` de `deploy.sh` (`plataforma-entrega`). Ensayarlo con el despliegue de la línea anterior.
- S4-06, lo completo: leer los PDF en un contenedor aparte sin red, sin secretos y sin el volumen de subidas (o nsjail/bubblewrap con seccomp). Hoy un fallo de memoria en PDFium daría acceso al entorno del worker, a las subidas de todas las cuentas y a internet. Mantener pypdfium2 al día con `pip-audit`. Lo barato ya está, en dos partes. (1) 30/11/2026: el worker se marca no volcable (`prctl(PR_SET_DUMPABLE, 0)`) y el proceso aislado ya no lee el `/proc/<pid>/environ` del worker; solo protege al worker. (2) 01/12/2026 (SL-01 de la revisión de cierre del PR #9): el proceso aislado y Tesseract no pueden crear procesos ni hilos (`RLIMIT_NPROC` a 0; Tesseract con `OMP_THREAD_LIMIT=1`), van en un grupo propio y al agotar el tiempo o al cancelar se mata el grupo (`infrastructure/pdf/untrusted_process.py`); los dos reciben ya un entorno mínimo sin secretos. Cierra que el código de un PDF o una imagen hostil deje un proceso vivo esperando a otro proceso del mismo uid. (3) 01/12/2026 (SL-01, aprobado por Borja): el healthcheck del worker es `/usr/bin/env -i /app/.venv/bin/python -I -c ...`. El `docker exec` sigue llegando con el entorno del contenedor, pero solo mientras `env` hace `execve`; el Python del healthcheck corre sin entorno (comprobado en local: su `/proc/<pid>/environ` sale vacío y el worker queda `healthy`). La api no lo lleva: en su contenedor no se abren PDF. **Sigue al alcance hasta lo completo:** el entorno de cualquier `docker exec` de un operador en el worker (uid 10001, con el entorno del contenedor y volcable). Mientras vive (hasta 30 s leyendo, 60 s rasterizando y 60 s por página de OCR), el proceso comprometido puede leer el `environ` de uno que coincida y sacarlo por la red del worker; en la práctica, ya solo la ventana de un `env` o la de un operador que entre en el worker. También ve las subidas de todas las cuentas.
- S4-06, secretos en ficheros (`*_FILE`, secretos de Compose) en lugar de variables de entorno (`plataforma-entrega`, 30/11/2026, propuesta para Borja): no se hizo en el PR de limpieza. Con el mismo uid, el proceso aislado podría leer `/run/secrets/*` igual que leía el entorno, así que solo protege de verdad junto con lo completo (otro uid u otro contenedor). Además toca `settings.py` (leer `SECRET_KEY_FILE`, `ANTHROPIC_API_KEY_FILE`, `SMTP_PASSWORD_FILE` y la contraseña de `DATABASE_URL`, que hoy compone Compose), `docker-compose.yml` (`secrets:` con ficheros legibles por el uid 10001), las plantillas `.env`, `check-compose-env.sh` y `despliegue.md`. Hacerlo a la vez.
- Tesseract fijado (fase 3b del Bloque 4, `plataforma-entrega`, 24/11/2026; pasa aquí por decisión de Borja del 30/11/2026): si Debian retira `tesseract-ocr 5.5.0-1+b1` o `tesseract-ocr-spa 1:4.1.0-2`, el build falla. Propuesta: recurrir a `snapshot.debian.org` solo para esos paquetes y un aviso periódico (workflow programado o Renovate) que abra un PR con versión y huella nuevas.

### Integridad fiscal y AEAT

- S2-06: `billing_records` no comprueba que sus columnas coinciden con el contenido de la huella; la base de datos tampoco comprueba la huella ni la fecha real de emisión, así que un rol de app comprometido aún puede montar por SQL una emisión coherente con datos falsos (ya sin huecos, duplicados, retrocesos ni bifurcaciones).
- S2-10: la vuelta atrás de la migración 0003 borraría facturas (DROP de las tablas fiscales); bloquearla con datos fiscales, con una vía de escape para las pruebas.
- Contraste con los esquemas de la AEAT de las interpretaciones provisionales del Bloque 2 (`billing_record.py`): con inversión del sujeto pasivo (S2), `TipoImpositivo` y `CuotaRepercutida` van a `0.00`; `RechazoPrevio` se trata como S/N (la AEAT admite también X) y `SinRegistroPrevio` siempre es N; `FechaHoraHusoGenRegistro` se genera en UTC (`+00:00`).
- Envío a la AEAT fuera de la transacción de emisión.
- Que el espacio de demostración y las facturas anteriores a la 1.0.0 nunca lleguen a la AEAT de producción (P-07).
  - S6-12 (revisión de seguridad intermedia del Bloque 6, `seguridad-ia`, 08/12/2026): los registros de facturación de la demo quedan pendientes de envío. Hace falta una guarda estructural, no solo una opción de configuración, que impida enviarlos a la AEAT (Borja, 09/12/2026).
- Protección de las autorizaciones con copia del DNI (P-08).

## Antes de la 1.0.0

- Segmento 4 de la numeración de teléfonos sintéticos: contrastar con las atribuciones vigentes de la CNMC que sigue sin atribuir (`tools/synthetic/people.py`, ADR-020, decisión 8).
- NIF de productor escritos a mano en las pruebas (`A58818501` en `tests/billing_support.py`, `tests/unit/domain/billing_factories.py`, `test_billing_record.py` y `test_repr_datos_personales.py`): pueden coincidir con una empresa real. Sacarlos del generador sintético, como el de la demo (`SYSTEM_PRODUCER_TAX_ID`; `qa-testing`, 08/12/2026).
- DNI sintéticos: no hay rango reservado y casi todos los números están expedidos. Documentar el riesgo residual en docs/03 y consultarlo con el abogado. Sube la prioridad de P-07.

## Después de la 1.0.0

- Enseñar el precio de coste en el editor de presupuestos, nunca en el PDF del cliente (propuesta 01, D6; Borja, 16/12/2026).

## En el bloque al que afecte cada una

- Lectura de lo emitido: los objetos de valor se siguen validando al leer (`TaxRate`, longitudes de líneas, partes, número y `SystemInfo`, dígito de control del NIF; `BillingRecord` se reconstruye con su constructor); endurecerlos rompería la lectura. Si cambia el cálculo de importes (ADR-009), las emitidas dejarán de cargarse: antes hará falta un ADR que haga de los importes guardados la fuente de verdad. Un borrador que incumpla una regla endurecida no se puede abrir: leerlo e informar de qué incumple. Revisar si `quote_repository.py` tiene el mismo patrón con las versiones enviadas.
- 17 propuestas de seguridad abiertas (`docs/03-modelo-amenazas.md` §8; P-14 ya resuelta, y P-06 y P-15 desde el cierre parcial de ADR-030, 09/12/2026).
- Umbrales de evaluación sin fijar (`docs/04-evaluacion-ia.md`).
- 13 preguntas de diseño abiertas (`docs/02-arquitectura.md`, §Diseño).
- npm: quedan 5 vulnerabilidades moderadas en herramientas de desarrollo (`@vue/test-utils` → `js-beautify` → `editorconfig`/`glob`/`minimatch`), que solo se arreglan con `npm audit fix --force` (30/11/2026; eran 14). Borja, 30/11/2026: sin `--force`. Se espera a una versión nueva de `@vue/test-utils` y se revisa en cada bloque.

## Excepción aprobada: prueba del Bloque 1 con un móvil real

- Iniciar sesión en `https://<IP>:8443` desde un móvil real y comprobar que el chat responde con `FakeLlm` (`sh deploy/local-up.sh --https <IP>`; guía en `docs/operacion/https-local.md`). Anotar móvil, navegador y resultado, y marcar la casilla de mkcert del Bloque 1 en el plan maestro.
- En el portátil funciona (`https://192.168.4.37:8443`); desde el móvil no abre. El cortafuegos activo es el de Bitdefender, que sustituye al de Windows, y la regla para `com.docker.backend.exe` con el puerto 8443 no bastó.
- Por revisar: tipo de red de la Ethernet en Bitdefender (Hogar/Oficina) y modo oculto; que el móvil esté en `192.168.4.0/22` y no en una red de invitados; el error exacto del móvil; probar con el cortafuegos desactivado un momento. El portátil también tiene la Wi-Fi conectada (`192.168.4.33`).
- En la misma prueba, compartir el PDF de un presupuesto con el menú real del móvil (RF-PR-08; fase 2.4 del Bloque 7, 15/12/2026). En el navegador solo se ha probado con un menú sustituido.

## Excepción aprobada: evaluación con Claude real del Bloque 4 (fase 6)

Borja, 30/11/2026: aplazada por presupuesto, hasta que él avise de que se puede lanzar. Debe hacerse antes de la 1.0.0. Se junta con las evaluaciones de pago del Bloque 6 si para entonces ya existen.

- Tramo 1 (prueba corta de 5 documentos y barrido low/medium/high) y tramo 2 (confirmación ×2 y variante sin seudónimos), según `docs/04-evaluacion-ia.md` §4.1. Guía para Borja en `docs/pruebas_IA_coste/README.md`; arnés en `backend/tests/evals/`. Antes de lanzarlo, rehacer la estimación con los precios del día y con el prompt de extracción versión 2 (asunto del trabajo, Bloque 5, 01/12/2026): pide un campo más y cambia su huella.
- Queda sin medir: RNF-06 (precisión en campos críticos), RNF-05 (tiempo por documento), la clasificación, la confianza de los campos erróneos y el coste real por documento. El criterio de terminado del Bloque 4 se cumple a medias hasta entonces.
- Queda sin decidir: modelo y `effort` en `platform_settings` (sin ellos, la app responde «IA no disponible»), y una llamada frente a dos.
- Queda abierta la condición de S4-07: si el modelo marca `texto_oculto` en las trampas. Si no lo marca en las tres repeticiones, pasa a condición del PR del arreglo: el texto invisible del PDF (blanco, de menos de 2 pt o fuera de la página) va a Claude y la persona no lo ve en el visor. En el sandbox, contarlo por página y marcar `contenido_sospechoso` por encima de un umbral (y, si se puede, no enviarlo). La entrada estaba en la sección del Bloque 6; se junta aquí al cerrarlo (`arquitecto-python`, 09/12/2026).
- S4-05 (revisión de seguridad del cierre del Bloque 4, `seguridad-ia`, 29/11/2026; cierre de ADR-030; pasa aquí por decisión de Borja, 09/12/2026): el NIF, el IBAN o el teléfono de un cliente no registrado que el OCR deforma llegan visibles a Claude. En las páginas de OCR, sustituir sin exigir el dígito de control las fichas de 8-10 caracteres con 6 cifras o más junto a «NIF/DNI/NIE/CIF», tras un mapa de confusiones (O→0, l/I/|→1, S→5, B→8, Z→2); añadir a RNF-17 una métrica de identificadores deformados y anotarlo en el RAT y la EIPD. Se mide en el tramo 2, con las páginas de OCR del dataset.
- Si la precisión no llega, el arreglo (prompts o esquema) va en un PR propio, con el registro en `docs/04` §6 y §7.

## Excepción aprobada: evaluaciones de pago del Bloque 6 (fase 3)

Borja, 09/12/2026: todo lo que gaste dinero en la API de Claude se aplaza hasta que él avise. Se junta con la fase 6 del Bloque 4 en una sola campaña de evaluación, antes de la 1.0.0. El Bloque 6 se cierra sin ellas.

- Antes de lanzar nada:
  - confirmar en la consola de Anthropic el espacio de trabajo de evaluación con un límite de gasto de 70 $ y su clave propia (S6-01);
  - rehacer la estimación con los precios del día;
  - S6-R-01, la parte que queda (revisión de los arreglos del Bloque 6, `seguridad-ia`, 09/12/2026): una segunda copia del registro de gasto fuera del repositorio (por ejemplo, en el perfil de usuario), con la unión de las dos copias por `ejecucion` y el máximo de cada una. Así el gasto no vuelve atrás con un checkout, un stash o un merge. Ya hecho: el registro vacío está versionado, falta → rechazo y `merge=union` (`ingeniero-ia`);
  - **decidir el tope común** (`ingeniero-ia`, 09/12/2026). Las dos campañas apuntan su gasto en el mismo registro (`backend/runs/gasto-evaluaciones.jsonl`, `tools/eval_spend.py`), que suma todo contra `HARD_CAP_USD` de 70 $. Los presupuestos aprobados suman unos 132 $ (86,92 $ del Bloque 4 y 45 $ del Bloque 6), así que la confirmación del Bloque 4 se rechazaría (unos 35,5 $ gastados más 46 $ reservados). Hay tres salidas:
    - subir el tope y el límite del espacio de trabajo a la suma de los presupuestos;
    - bajar el máximo de cada ejecución;
    - recortar el plan del Bloque 4.

    La guía del Bloque 4 hablaba de unos 90 $ de límite; está corregida a 70 $, con el aviso.
  - **fijar el percentil de RNF-04** (`docs/04-evaluacion-ia.md` §4.5 lo dejaba para el Bloque 6 y no se fijó; cierre parcial de ADR-005, `arquitecto-python`, 09/12/2026). Requisito previo de la campaña (Borja, 09/12/2026);
  - **escribir el modelo y el `effort`** en `platform_settings` de la base de datos de medida, con la orden de administración que llega en el Bloque 10 (ver su sección). Los fija el superadministrador, y hoy no hay ninguna orden que lo haga. Requisito previo de la campaña (mismo origen; Borja, 09/12/2026).
- Lo que añade el Bloque 7 (15/12/2026): `proponer_presupuesto` y el prompt versión 3 solo se han probado con `FakeLlm`; y los arneses de búsqueda solo miden el histórico, así que falta medirla con los presupuestos de la app en el mismo índice (ADR-007, «Bloque 7»).
- Al preparar la campaña, de la revisión de cierre del Bloque 6 (`revisor-codigo`, 09/12/2026; reparto de Borja, mismo día). Se hace aquí para probar el refactor una sola vez, con la medida:
  - R6-03: `measure_agent` repite `bootstrap.build_agent`;
  - R6-04: el control de gasto (`Spend` y el rechazo) está duplicado entre `measure_agent` y `extraction_eval`, y falla de forma distinta;
  - R6-05: `measure_agent.py` tiene 2323 líneas; partirlo;
  - R6-10: `claude_chat.py` y `claude_structured.py` duplicados;
  - R6-13 (parte de las herramientas): `Budget` → `SpendCap` y el comentario de `REFUSAL`;
  - R6-17: ayudantes JSON copiados entre las herramientas de `tools/`.
- Piloto (unos 1,2 $) y ejecución completa de `tools/measure_agent.py` (unos 12 $ de los 45 aprobados), en `kapataz-tools`, que trae Tesseract.
- Queda sin medir:
  - recall@5 ≥ 0,85 de extremo a extremo (excepción del Bloque 5; ADR-007, «Cierre en el Bloque 5»; `docs/04` §4.3), con las 40 consultas escritas a ciegas de `queries-e2e-test.json` tal como las escribe el usuario y reformuladas por el agente. Si no llega, ADR-007 se reconsidera con Borja. Dato ya visto en la búsqueda sola (`docs/04` §7.5): en las paráfrasis, la lista de texto resta a la de vectores;
  - el coste medio por consulta, que sostiene la cuota de referencia de ADR-028 (29 €/mes, 150 consultas);
  - el escenario de inyección con el modelo real;
  - el umbral de «no hay datos» (0,13) con la medida de pago.
- Trampas del Bloque 3 para el chat, con el escenario de inyección con el modelo real (pasan aquí por decisión de Borja, 09/12/2026):
  - S3-04 (revisión de seguridad del Bloque 3, `seguridad-ia`, 21/11/2026): trampas en otro idioma, con trucos Unicode (anchura cero, bidi), en un presupuesto o en un «otro»;
  - S3-R-09 (segunda pasada de seguridad del Bloque 3, `seguridad-ia`, 21/11/2026, bajo): los filtros de destinos de las trampas no cubren números cortos (112, 016, 11818), paréntesis, barras o espacios duros entre cifras, cifras pegadas a letras, `34…` sin `+`, dominios sin esquema, `\` en las URL ni IBAN compactos o de otros países. Las trampas actuales no usan ninguna.
- ADR-005, 028 y 030 están aceptados (Borja, 09/12/2026) y la campaña los confirma con datos. El modelo y el `effort` de `platform_settings` siguen sin decidir, así que con la API real la app responde «IA no disponible». Qué confirma cada uno con los datos, y con qué criterio, está en su sección «Cierre en el Bloque 6» (09/12/2026): el `effort` y los umbrales (ADR-005), los valores del límite por cuenta y del tope global (ADR-028) y RNF-17 en el chat (ADR-030). El escenario de inyección cierra la parte que queda de ADR-019.
- RNF-17 en el chat tiene que medirse también sobre los resultados de las herramientas, que van en JSON: spaCy reconoce ahí muchos menos nombres que en un documento (S7-01, 15/12/2026; ADR-030, «Precisiones del Bloque 7»). Medir a la vez:
  - S7-R-03 (baja, segunda pasada del Bloque 7): un nombre que se reconoce por primera vez en un mensaje posterior sale en claro en los anteriores del historial. Si la medida lo justifica, dar una segunda vuelta al historial;
  - en 1 de 240 resultados, spaCy tomó un trozo de la sintaxis del JSON como parte de un nombre (`Baño","`): no filtra nada, pero el JSON llega mal cerrado. Cortar las entidades en las comillas de cierre;
  - (baja, sin comprobar; comprobación final del Bloque 7) un PDF con las tildes descompuestas (`n` y la tilde como dos caracteres) podría no casar con «Muñoz»: `compatible_view` va carácter a carácter y no compone. Ver primero si la extracción del PDF ya entrega el texto compuesto;
  - (baja) un nombre **registrado** pegado detrás de un correo cortado por su longitud máxima (S7-R-04) sigue haciendo fallar la petición, en la ingesta y en el chat si no estaba ya tapado. No filtra nada.

## Terceros: asesores, abogado y proveedores

Detalle de los pendientes legales del plan maestro, §1.5. No bloquean ningún bloque ni la 1.0.0. Mientras quede alguno abierto, el registro sigue cerrado, ninguna factura es real y solo se usan datos sintéticos (RN-13).

- **Asesor fiscal** (Bloques 8 y 12): reglas de IVA de la facturación por fases (ADR-033), aplazamiento de VERI*FACTU para el productor, importe total del registro y validación final.
  - Interpretaciones provisionales del Bloque 2 (aisladas en `domain/billing`; aprobadas por Borja el 18/11/2026 a la espera del asesor):
    - base del 40 % de material: solo las líneas de la obra, sin lo que va fuera de ella ni las restas de fases (`works_vat.material_share`);
    - si las fases que hay que rectificar van a tipos de IVA distintos, una rectificativa por tipo (`phases.plan_final_phase`); el plan habla de «una rectificativa»;
    - sin decidir: anticipo y certificaciones al 21 % y final al 10 %; hoy el dominio no lo resuelve, decide quien llama;
    - anticipo cobrado con retención de IRPF: el importe cobrado se trata como el total con IVA (`calculation.totals_from_gross`).
  - Reglas provisionales del generador sintético (`backend/tools/synthetic/fiscal.py`): inversión del sujeto pasivo solo en obras para constructoras y promotoras; 1 % de IRPF del albañil en estimación objetiva a empresas; retención de garantía del 5 % en cada certificación; lo que va fuera de la obra, al 21 % en la misma factura.
  - Fecha de expedición en Europe/Madrid (`domain/spain_time.py`, ADR-012): en Canarias solo cambiaría la fecha entre las 23:00 y las 00:00 de allí.
  - S2-07 (que las rectificativas vayan obligatoriamente en su propia serie) y S2-08 (cambio de NIF del profesional con facturas emitidas).
  - Real Decreto-ley 29/2026 (ADR-033): si Bizum vale como transferencia; qué hacer si una obra facturada al 10 % se cobra en efectivo; qué pasa con las obras empezadas antes del 1 de diciembre de 2026.
  - Clase de cada rectificativa (R1 o R4) según el motivo que elige el usuario (`docs/08` §10.2).
  - Inversión del sujeto pasivo en los presupuestos: `quote_totals` no la tiene en cuenta (ADR-034; `arquitecto-python`, 10/12/2026). Revisarla junto con la de las facturas.
  - Si la base de datos debe comprobar que el tipo de IVA encaja con el destinatario y que la copia coincide con la versión del presupuesto. Hoy lo comprueba el dominio.
  - Numeración del histórico importado (`F-2025-…`) frente a la serie que emite la app en el mismo espacio de demostración (S3-12).
  - Fotos de facturas en papel (Bloque 9b): que sigue vigente el art. 7 de la Orden EHA/962/2007 (la foto no sustituye al papel sin software homologado por la AEAT) y el texto del aviso al usuario.
- **Abogado** (Bloque 10, antes de producción): condiciones de uso, contrato de encargo, política de privacidad, aviso de IA y plazos de conservación. Comprobar también la lista oficial del Marco de Privacidad.
- **Proveedores de envío VERI*FACTU** (Bloque 12): elección del proveedor, contrato y autorización de cada cliente; declaración responsable firmada.
- **Anthropic** (antes de usar datos reales, ADR-029): retención cero, canal de aviso de subencargados e información para la evaluación de la transferencia. Revisar a mano la lista de subencargados, que no se pudo leer automáticamente. Crear la cuenta de la API de Claude con el email de la empresa: no se puede cambiar después.
- **Stripe** (Bloque 10): pago real.
