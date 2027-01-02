# Pendientes por bloque

Trabajo conocido que no es del bloque en curso, ordenado por el bloque que lo resuelve. Desde el 24/11/2026 (Borja) sustituye a la lista larga de «Pendiente» de `HANDOFF.md`, que se queda solo con lo del bloque en curso.

- Cada bloque empieza leyendo su sección y la pasa a `HANDOFF.md` → «Pendiente».
- El PR que resuelve una entrada la borra en el mismo diff.
- Lo que aparezca y no sea del bloque en curso se añade aquí, en la sección del bloque que lo resuelve, con su origen (hallazgo, fecha, agente).
- Lo que depende de terceros (asesor, abogado, Anthropic, proveedor de envío) está al final y en el plan maestro, §1.5.

## Bloque 10 (cuenta, pagos, PWA y operación)

Qué fase resuelve cada entrada, en la propuesta 04, §5; el orden de las fases, en la propuesta 05. Cada fase borra las suyas.

- `seed_demo` lanzado en el host guarda los PDF del histórico en el `UPLOADS_DIR` del host, no en el volumen `kapataz-uploads`. Con la carga desde la app (fase 9) solo afecta a quien use la herramienta; para que la app los vea hay que ejecutarla en `kapataz-tools` con `samples/` y `evals/` montados en solo lectura.
- S10-26 (revisión de seguridad de la fase 2, `seguridad-ia`, 27/12/2026), antes de la 1.0.0: de cada usuario solo se guarda la última versión del aviso de IA que aceptó, con su fecha. Para demostrar las anteriores hace falta un registro histórico de aceptaciones; hacerlo con el de las condiciones y la privacidad (fase 11). Una prueba de la SPA fija la huella del texto de cada versión.
- Aviso de IA, versión `2026-12-30`: lleva escrita la dirección de soporte y lo que hace Anthropic con el texto (30 días, hasta 2 años si lo marca por seguridad, Estados Unidos). Si cambia la dirección o cambian esas condiciones (ADR-029), hace falta una versión nueva.
- **Fase 19, propuestas de seguridad** (`docs/03` §8; Borja, 27/12/2026): P-10 (despliegue con aprobación manual), P-11 (lista blanca de salida en el cortafuegos), P-12 (hora del servidor vigilada), P-17 (procedimiento ante una brecha) y el resto de P-16 (plazos de logs y de `agent_runs`). P-10, P-11 y P-12 se preparan en la fase 19 y se activan en el servidor en el Bloque 12.

- De S9-04 (revisión de seguridad del Bloque 9, `seguridad-ia`, 23/12/2026; reparto de Borja, mismo día): `transcriptions` es `UNLOGGED` y `deploy/backup-db.sh` ya copia con `--no-unlogged-table-data` (fase 3a). Al enviar las copias fuera del servidor y al archivar el WAL (RNF-15), mantenerlo: el texto dictado no entra en ninguna copia, y una restauración deja la tabla vacía.

- Observación de la revisión de seguridad del Bloque 8, `seguridad-ia`, 18/12/2026; reparto de Borja, mismo día: los `traced_parameters` de las propuestas de cobro guardan importe, fecha y forma de pago. No son datos de un cliente identificable por sí solos, pero van junto a la factura: incluirlos en el registro de actividades de tratamiento (RAT) con su plazo de conservación.
- S10-54-04 (baja; revisión de S10-54, `seguridad-ia`, 02/01/2027): incluir `former_party_data` en el RAT. Finalidad: seguir ocultando a Claude el nombre, el NIF y la dirección que un cliente o un proveedor tuvo antes de corregirse, y lo que el profesional tuvo antes en «Mis datos» (también teléfono, email e IBAN). Plazo: lo que dure su ficha; los del profesional, la cuenta. Supresión: `kapataz-admin forget-former-data`, dato a dato (`docs/operacion/despliegue.md` §4.9). Las preguntas al abogado, en «Terceros».
- Menores de la revisión de cierre del Bloque 6 (`revisor-codigo`, 09/12/2026; reparto de Borja, mismo día): R6-19, middlewares duplicados (con los límites del chat y la prueba de carga de RNF-16).
- Aplazado del Bloque 8 (propuesta 02, §4; Borja, 16/12/2026), de la revisión de cierre del Bloque 7 (`revisor-codigo`, 15/12/2026) y de las de seguridad:
  - R7-B-04: que no haya dos conceptos activos con el mismo nombre solo lo comprueba la aplicación, comparando en minúsculas; dos altas a la vez pueden crear dos. Índice único parcial sobre los activos, con su migración;
  - dos propuestas del agente con el mismo cliente nuevo, confirmadas a la vez, pueden crear dos clientes (`create_quote_from_proposal._customer`, comprobación sin bloqueo). Visto al leer el código; no reproducido;
  - R7-F-25, en parte, y R8-F-25 (revisión de cierre del Bloque 8): la SPA repite reglas del servidor, el tipo reducido (compara con «10»), el mínimo de 3 muestras de RN-07 y otras de facturas. Que los dé la API;
  - S6-15: rotación del secreto de firma sin que sigan valiendo las propuestas firmadas con el anterior;
  - sugerencias del catálogo (misma revisión de seguridad, observación): pueden salir de un documento marcado como sospechoso y aprobado, y el texto pierde esa marca. Valorar no sugerir conceptos de esos documentos.
  - validar el logotipo (formato, dimensiones y tamaño) cuando se pueda subir: hoy no hay pantalla que lo suba.
- De la fase 5 del Bloque 10 (superadministración, servidor, 28/12/2026): el estado de la suscripción de cada cuenta y «Comprobar con Stripe» (RF-SA-04) esperan a los pagos (fases 10 y 11), porque aún no hay tabla de suscripciones. De su revisión de seguridad (`seguridad-ia`):
  - S10-42, lo que queda: el máximo admitido para un límite de IA (10^15 tokens) es como no tener tope. Subirlo ya pide el código (Borja, 29/12/2026).
- Reindexado de la búsqueda para todas las cuentas (`--all`; Bloque 5, decisión 9): necesita enumerar cuentas bajo RLS con una función `SECURITY DEFINER` de metadatos; confirmar que cabe en ADR-024. Lo mismo necesitará `kapataz-admin verify-billing-chain`, que desde la fase 2.9b del Bloque 8 verifica una cuenta por id, para correr de forma periódica sobre todas (Bloque 12, «Integridad visible»).
- De la fase 4 del Bloque 10 (sesiones y segundo factor, 28/12/2026):
  - poner la dirección de soporte en producción con el primer despliegue, desde `/plataforma` o con `kapataz-admin` (`despliegue.md` §4.7): contacto@kodigolab.es (Borja, 29/12/2026). En local ya está;
  - purgar las sesiones cerradas y caducadas: hoy no se borran nunca, con su navegador y su sistema;
  - en los textos legales (fase 11): la cookie que reconoce el dispositivo (`__Host-kapataz_device`, 90 días);
  - S10-37 (`seguridad-ia`): no hay forma de cambiar `SECOND_FACTOR_KEY` si se filtra sin dejar fuera a quien tenga segundo factor. Escribir el procedimiento, o admitir la anterior mientras se recifra;
  - S10-38 (`seguridad-ia`; fase 18): restaurar una copia revive códigos de recuperación ya gastados. Recogerlo en el paso 6 de ADR-038, que pide aprobación de Borja;
  - R10-39 (`revisor-codigo`, baja): `ReminderSheet.vue` copia al portapapeles sin `lib/clipboard.ts`, `download` vive en `features/quotes` y `ChangePassword` repite `SecondFactorCheck.confirm_password`;
  - R10-40 (`revisor-codigo`, observación): cuentan como código fallado peticiones que no llegan a mirarlo (pestaña atrasada, entrada ya gastada).
- Con el borrado de cuenta (RF-AC-06; misma revisión): las tareas de «correo» que agotan los reintentos se quedan en `procrastinate_jobs`, y las del aviso de contraseña cambiada llevan el UUID del usuario.
- F-04: el límite de Argon2 (2 a la vez, 6 en espera) es por proceso; si hay varios workers de uvicorn, se multiplica.
- **Antes de la 1.0.0, obligar a actualizar en casos graves** (S10-52; aprobado por Borja el 30/12/2026). Hoy, quien no pulsa «Actualizar» sigue con el código anterior mientras tenga una ventana abierta. El servidor publicará una versión mínima: con una anterior se podrá consultar, pero no guardar ni emitir hasta actualizar. Solo se sube por un fallo de seguridad; las versiones normales siguen avisando sin obligar. Al hacerlo, se actualizan RF-MO-04 (`docs/01` y el plan maestro) y ADR-027.
- **Fase 20, móviles reales** (PWA, 30/12/2026; guía única con lo pendiente de los Bloques 1, 7, 9 y 9b: `docs/operacion/prueba-moviles.md`): instalarla en un Android con Chrome y en un iPhone con Safari, abrirla sin red, actualizarla y usar el micrófono con la app instalada. El service worker solo se registra con un certificado de confianza: en local, el de mkcert (`docs/operacion/https-local.md`).
- Copias fuera del servidor, archivado de WAL y copia de `kapataz-uploads`, sin las carpetas `fotos`: las fotos llevan la ubicación GPS y no pueden durar lo que dure la copia (RF-IN-10, S9b-13).
- Alerta de cola atascada (ADR-026), con el resto de la monitorización; umbral por fijar (Borja, 24/11/2026). Que avise también del worker parado, porque entonces no se borran las fotos caducadas (S9b-12), y de los documentos pendientes sin tarea viva: quedan así si la base de datos falla justo al darlos por fallidos (S9b-11). Hasta entonces, el worker lo vigila solo el healthcheck de Compose.
- RNF-10: contrastes automáticos.
- S4-10: sin tope de flujos SSE por cuenta; cada aviso relee la base de datos por cada suscripción y la sesión solo se comprueba al conectar. Tope por cuenta y sesión, y cortar los flujos al cerrar sesión.
- S5-09 (RGPD, revisión de seguridad del cierre del Bloque 5, `seguridad-ia`, 02/12/2026), con el borrado de cuenta (RF-AC-06):
  - `chunks` y `chunk_embeddings` son datos derivados del histórico y, desde el Bloque 7, de los presupuestos enviados, con nombres de clientes (en el texto del fragmento): deben entrar en el RAT, en la EIPD y en los plazos de conservación, como los documentos de los que salen;
  - su clave foránea a `tenants` no tiene cascada, así que el borrado de cuenta tiene que borrarlos antes (o llegar a ellos por la cascada del histórico y de los presupuestos) y comprobar que no queda ninguno.
- Observaciones de la revisión de seguridad del Bloque 9 (`seguridad-ia`, 23/12/2026; reparto de Borja, mismo día), con el borrado de cuenta (RF-AC-06) y el RGPD:
  - `fk_transcriptions_tenant_id_tenants` no tiene `ON DELETE`: el borrado de cuenta tiene que borrar antes sus transcripciones (son de vida corta, pero las del día siguen ahí para el tope diario);
  - el audio dictado es un dato personal (la voz) aunque solo viva unos segundos en un tmpfs y no se use para identificar a nadie: recogerlo en el RAT y en la EIPD, y confirmar con la asesoría que basta con decirlo así en la política de privacidad.
- S4-11 (RGPD, con RF-AC-06): que el cierre de cuenta elimine `<UPLOADS_DIR>/<tenant>/` (`PurgeAccountFiles` ya lo hace con la demostración). Los plazos de conservación, con la asesoría.
- Cierre de cuenta (RF-AC-06, RN-12, ADR-039): lo que la fase 8 reducida dejó fuera. Las fechas de borrado y su trigger, los casos de `delete_account_data` para una cuenta normal, lo que no lleva `tenant_id` (usuario, sesiones, contadores), la repetición del borrado por el operador y la tarea diaria.
- RN-12 en la revisión: la sesión no dice si la suscripción está activa, así que la pantalla solo pasa a solo lectura tras el primer `suscripcion-inactiva`. Llevar el estado de la suscripción en la sesión.
- Límites del chat en la prueba de carga con k6 (RNF-16; Borja, 09/12/2026). Se quedan sin tope global: 1 turno en curso y 10 por minuto por cuenta (`ChatLimitsMiddleware`), 10 s de seudonimización y 5000 documentos sumados. El riesgo está en el ejecutor de spaCy, de un solo hilo: con 100 cuentas a la vez, la cola podría pasar de los 10 s (`unavailable`) o incumplir RNF-04. Medirlo, y si no llega, valorar 2 hilos (con la memoria de la api) o un tope global de turnos.
  - S6-R-02 (revisión de los arreglos del Bloque 6, `seguridad-ia`, 09/12/2026, media): si una llamada se cuelga (spaCy, o una expresión regular con retroceso catastrófico ante un texto preparado), el hilo no se puede parar. El chat queda en `unavailable` para todas las cuentas hasta reiniciar, y nada lo detecta. Hay que detectarlo: apuntar «ocupado desde» y marcar la api como no lista para que Docker la reinicie, o usar un proceso hijo que se pueda matar. Con una prueba de dos llamadas seguidas, la primera colgada (`backend-fastapi`).
- S9-05, junto a S5-01 (revisión de seguridad del Bloque 9, `seguridad-ia`, 23/12/2026; reparto de Borja, mismo día): el ejecutor de Whisper en `kapataz-voz` tiene un hilo, y la cancelación solo se mira entre trozos. Un trozo nativo colgado (CTranslate2 u onnxruntime) para la voz de todas las cuentas: el latido sigue, porque la base de datos responde, y Compose no reinicia un contenedor que solo está `unhealthy`. Idea: si el hilo no termina N s después de pedirle que pare, `os._exit` para que Docker lo reinicie. Valorarlo con S5-01 y S6-R-02.
- S5-01, lo que queda (revisión de seguridad del cierre del Bloque 5, `seguridad-ia`, 02/12/2026; pasa aquí en el cierre del Bloque 6, `arquitecto-python`, 09/12/2026). El problema es el de S6-R-02, pero en el worker: el tiempo máximo del indexado cancela la espera y no el hilo de ONNX. Desde el cierre del Bloque 5 se vectoriza un fragmento por llamada, así que tras el corte solo sigue uno. Pero una llamada nativa colgada para siempre dejaría el modelo bloqueado hasta reiniciar el worker (`infrastructure/queue/worker_app.py`, `INDEXING_TIMEOUT_SECONDS`). Cortarla de verdad exige el modelo en otro proceso; valorarlo con S6-R-02 o si se ve en la operación. El resto de S5-04 quedó hecho en el Bloque 6.
- **ADR-028, lo que no es de la campaña de pago** (cierre parcial de ADR-028, `arquitecto-python`, 09/12/2026):
  - La alerta de gasto de IA, con su runbook (ADR-028, «Decisión»), con el resto de la monitorización. Hoy, alcanzar el tope global solo se registra en el log como alerta de la plataforma, sin la cuenta ni cifras.
- De la revisión de la fase 7a del Bloque 10 (`seguridad-ia`, 02/01/2027):
  - S10-54 (media), hecho el 02/01/2027, también con los datos del propio profesional (ADR-030, «Precisiones de S10-54»). Queda medir en la campaña de pago si Claude entiende `[PROFESIONAL_2]`: los prompts solo dicen que `[PROFESIONAL_1]` es el autónomo, y ya pasaba con el nombre comercial;
  - S10-54-08 (baja; `seguridad-ia`, 02/01/2027): al borrar una cuenta o vaciar una demostración, PostgreSQL recorre `former_party_data` entera, porque sus índices son parciales y empiezan por `tenant_id`. Con pocas filas no se nota. Índices por `tenant_id` y por `professional_id` si la tabla crece;
  - S10-55 (baja): el diccionario se lee al empezar el turno del chat. Si otra pestaña cambia un nombre antes de que acabe, el nuevo solo lo tapa spaCy. Leerlo otra vez antes de cada resultado, con S7-R-03;
  - S10-56 (baja; deducido del orden de los bloqueos, sin reproducir): fusionar proveedores mientras otra pestaña vacía la demostración puede acabar en un 500 por interbloqueo. No se pierde nada. Traducir `40P01` a `datos-modificados`.
- De las revisiones de la fase 15 del Bloque 10 (`seguridad-ia`, 30/12/2026):
  - S15-01, lo que queda: una petición a Claude cortada antes de que la API responda se cuenta a cero (ADR-028, «Precisiones de la fase 15»). Revisarlo en la campaña de evaluación de pago;
  - S15-03 (baja): borrar una conversación con su respuesta en curso en otra pestaña no para el turno. Sigue hasta 6 iteraciones, gasta cupo y acaba en un error en el log; no se recupera nada en la base de datos. Comprobar en cada iteración que la conversación existe, con la fase 16;
  - ya existía (baja): las lecturas no comparan la persona de la pestaña. Si la sesión de una caduca y otra persona entra en otra pestaña del mismo navegador, la primera recibe datos de la segunda hasta recargar. Mandar el usuario esperado, como `X-Kapataz-Space`. **También las escrituras** (S20-02, baja; revisión de cierre del Bloque 10, `seguridad-ia`, 31/12/2026): en ese mismo caso, un cliente nuevo o un mensaje de la primera se guarda en la cuenta de la segunda. Empezar por ellas: 409 sin escribir y recargar la pestaña;
  - ya existía (baja): `agent_runs` y `agent_steps` sobreviven al borrado de la conversación, sin texto pero con el usuario y las horas, y sin plazo de conservación fijado. El plazo, con la asesoría.
- Revisión de seguridad del Bloque 7 (`seguridad-ia`, 15/12/2026; aplazado por Borja, mismo día):
  - S7-03 (media): una cuenta puede acaparar el único proceso de la API. Un presupuesto no tiene tope de versiones y el listado las carga todas con sus líneas; guardar con `use_proposal` hace dos consultas por línea, hasta 200 líneas; y el PDF tiene 2 huecos globales, sin límite por cuenta. Tope de versiones en el dominio, listado solo con la versión actual, cada concepto y unidad una sola vez, y límite por cuenta en el PDF y en estas rutas. Medirlo con la prueba de carga de RNF-16 y ampliar T-07 del modelo de amenazas;
  - R8-B-14 (revisión de cierre del Bloque 8, `revisor-codigo`, 18/12/2026; reparto de Borja, mismo día), con S7-03: `list_for_quote` y `list_group` leen las líneas de cada factura con una consulta por factura (N+1). Medirlo con la misma prueba de carga;
  - S7-04 (media), con el borrado de cuenta (RF-AC-06): `KZQ02`, `KZA01` y la clave foránea de `audit_events.user_id` impiden borrar los presupuestos enviados, los eventos y el usuario. Los eventos se borran con la cuenta (D3, ADR-035 y ADR-039); los plazos, con la asesoría;
  - observaciones sin comprobar: un carácter NUL en una búsqueda o en un texto puede dar un 500, y `WEB_CONCURRENCY` en el servidor multiplicaría los límites por proceso (fijar `--workers 1`).

- Pruebas de seguridad que el plan de verificación nombra y no existen (análisis general, 25/12/2026):
  - una que recorra todas las rutas de la API y falle si una nueva no exige sesión o no aísla la cuenta. Hoy cada router tiene las suyas, y una lectura estática no encontró ninguna ruta sin proteger;
  - `test_llm02_herramientas_minimizan_campos`;
  - la que busca NIF, emails y teléfonos en los logs de toda la suite E2E (hoy, solo en los flujos de cuenta, documentos, fotos y «Mis datos»).

## Mejoras de la importación, sin bloque asignado (Borja, 25/11/2026)

Propuestas de `docs/05-diseno-importacion.md` §11 que no entran en el Bloque 4:

- **P3:** reintentar varios documentos a la vez, o reintentar solo los que fallaron por el límite de IA cuando este se renueve. Hoy se reintenta de uno en uno.
- **P6:** número de documentos por estado en los filtros del listado.
- **P7:** ver la extracción original junto a la corregida. No hace falta mientras nadie lo pida.

**Otros modelos para leer documentos** (pregunta de Borja, 28/12/2026): comparar Claude con Amazon Ergo y DeepSeek V4 Pro en precio, velocidad y fiabilidad. Mirar también en qué país se procesan los datos, si hay contrato de encargado del tratamiento y si entrenan con ellos. «Amazon Ergo» está sin identificar: comprobar primero qué es. Cambiar de modelo pide un ADR, otro adaptador y repetir las evaluaciones, que son de pago.

De la revisión de seguridad de la fase 3c del Bloque 9b (S9b-14, 26/12/2026): un PDF escaneado que agota los 60 s del OCR se repite hasta 5 veces, como cualquier fallo interno. Con las fotos ya no pasa. Valorar un motivo definitivo también para los escaneados; el tiempo de la tarea (ADR-026) acota cada intento.

De las revisiones de la fase 4 del Bloque 9b (26/12/2026):

- S9b-25 (baja): el total comprado de un proveedor o periodo por encima de 21.474.836,47 € haría fallar el listado y, desde la fase 6, también la consulta `total_comprado` del agente; sumar y contar en SQL con un tipo mayor.
- S9b-26 (baja): un número de documento con forma de NIF-IVA («FI-20250001») se quita del texto que se indexa para la búsqueda.
- S9b-27 (baja): dos comprobaciones más en los triggers de las tablas de compras, como segunda barrera.
- S9b-22 (resto, baja): un carácter nulo en `q` da un 500 y no un 422 en los listados de clientes, catálogo, facturas y presupuestos. En el de proveedores ya está corregido.

De la revisión de seguridad de la fase 5 del Bloque 9b (26/12/2026):

- S9b-35 (baja, anterior a la fase): «Aprobar» desde la revisión no va ligado a los datos que se enseñan. Si otra pestaña los corrige y el documento sigue listo, se aprueban los nuevos. Mandar siempre la extracción enseñada, como en la confirmación rápida.
- De S9b-30, anterior: con dos pestañas, si en una se cambia de cuenta, la otra sigue escribiendo como si fuera la primera. Una cabecera con la cuenta esperada, como la del espacio, lo cerraría.

De las revisiones de la fase 6 del Bloque 9b (27/12/2026), anteriores a la fase:

- `total_facturado` con `agrupar_por=cliente` no tiene tope de grupos. Ponerle el de `total_comprado` (50 y aviso).
- `precio_habitual` no encuentra un concepto cuya marca se ha seudonimizado como nombre. Restituirlo como en `precio_de_coste`.

## Catálogos de proveedor (Bloque 10, en una fase propia; Borja, 27/12/2026)

Borja, 27/12/2026: se aceptan los catálogos cortos en PDF, con un aviso si pasan del máximo de páginas. Los completos de distribuidor (miles de artículos, Excel o CSV) quedan fuera por ahora. Lo que hay hoy, leído en el código y sin probar con un catálogo:

- Una tarifa corta en PDF ya entra como `oferta_proveedor`. La clasificación no nombra los catálogos.
- Topes: 50 páginas por PDF, 60 000 caracteres por documento (unas diez páginas densas; por encima falla con `too_large`) y 500 líneas. La salida de la extracción, de 16 000 tokens y el doble en el reintento, se agota antes: a unos 150 tokens por línea, entre 100 y 200 líneas.
- Una oferta exige fecha para confirmarse, y un catálogo puede no llevarla.
- `precio_de_coste` enseña el último precio de cada proveedor y unidad, sea pagado u oferta: un catálogo más reciente que la última factura taparía el precio pagado (lo resuelve el punto 6).
- Las muestras de ofertas son de una página: harían falta catálogos sintéticos y su medida.

**Aprobado por Borja el 27/12/2026.** Cambia RF-IN-02, RF-CM-04 y ADR-036: el primer paso de la fase es llevarlo a esos documentos, en un commit propio.

1. **RF-IN-02:** el catálogo entra en la misma clase que el presupuesto y la tarifa (`oferta_proveedor`), sin clase nueva.
2. **Máximo de 10 páginas** para los documentos de esa clase. Facturas y albaranes siguen como hoy.
3. **Aviso al pasarse**, en la fila y en el detalle: «Este catálogo tiene 24 páginas y el máximo son 10. Sube solo las páginas que te interesen.» Se da tras clasificar, sin pagar la extracción. Si pasa de 60 000 caracteres o de 50 páginas, falla antes de clasificar y no se sabe que es un catálogo: sale el aviso general, que se cambia para decir también que se suban menos páginas.
4. **Extracción por partes**, para que quepan las líneas de 10 páginas, con el tope actual de 500 líneas y su propio aviso. Se revisa el coste con ADR-028.
5. **Sin fecha impresa**, el documento va a revisión y la pone el usuario. La regla no cambia.
6. **RF-CM-04 y ADR-036 (D5):** `precio_de_coste` enseña, por proveedor y unidad, el último precio pagado y el último de oferta, en lugar de solo el más reciente.
7. **Cuándo:** una fase propia al repartir el Bloque 10, con catálogos sintéticos de varias páginas en `samples/purchases/`.

## Bloque 11 (pulido y portafolio)

- Un presupuesto sigue «facturado» aunque su factura completa o final se rectifique entera, así que no se puede volver a facturar. Mientras, se duplica el presupuesto y se factura el nuevo (`docs/08` §10.2). Origen: fase 2.4 del Bloque 8, 16/12/2026; aplazado por Borja el 22/12/2026.
- La historia de un presupuesto se guarda, pero ninguna pantalla la enseña (ADR-035). La de las facturas sale en su ficha desde la fase 2.7a del Bloque 8 (`GET /api/invoices/{id}/history`, con `list_for_subject`). Origen: revisión de cierre del Bloque 7 (`revisor-codigo`, 15/12/2026; aplazado por Borja, mismo día).

- Revisión de cierre del Bloque 8 (`revisor-codigo`, 18/12/2026; reparto de Borja, mismo día). Refactors que no cambian el comportamiento:
  - R8-B-06: el formato dd/mm/aaaa se repite en 5 sitios, y `_aeat_date` está duplicada en `chain_audit.py`;
  - R8-B-07: «pendiente a cero» se calcula en tres sitios; el IVA de la final se recalcula en la API; `_number` y `_required` están duplicadas en la persistencia;
  - R8-B-08: `with_lines`, `add_line`, `with_description`, `with_treatment`, `with_withholding` y `with_guarantee` de `Invoice` (`invoice.py`) solo los usan las pruebas. Con el mismo patrón, R9-B-14 (revisión de cierre del Bloque 9, `revisor-codigo`, 23/12/2026; reparto de Borja, mismo día): `PinnedWhisperModel.url` (`infrastructure/speech/pinning.py`) solo lo usan las pruebas;
  - R8-B-12 (observación): una factura anulada entera con una rectificativa por diferencias sigue saliendo en la búsqueda. Decidir si deja de indexarse, como la sustituida;
  - R8-B-13 (observación): `balance_sql` repite bien el saldo del dominio, y `test_saldo_en_sql.py` lo contrasta. Ninguna acción mientras no cambie el dominio.
- Revisión de cierre del Bloque 8, SPA (mismo reparto). Lo que no se arregló en la fase 4b (22/12/2026):
  - R8-F-17: algunas llamadas no pasan por `store.observe` (no detectan el modo de solo lectura), y «A 30 días» se ofrece aunque «Mis datos» tenga otro plazo;
  - R8-F-18: faltan pruebas de `InvoiceCreateView` y `CustomerChangeSheet` (las de `InvoiceListView` se añadieron el 26/12/2026);
  - R8-F-19 (resto): los envoltorios de `api.ts` no leen `Retry-After` y `ProposalDraft` no enseña `PriceOrigin`. La duplicación se resolvió con la base común de la SPA (26/12/2026);
  - R8-F-21 (observación): las lecturas no comprueban el espacio; solo las escrituras mandan `X-Kapataz-Space`;
  - R8-F-22 (observación): «Descargar PDF» abre el visor, no descarga;
  - R8-F-23 (observación): al emitir se descarta la factura que devuelve el servidor y se vuelve a pedir;
  - R8-F-24 (observación): `useQuotesStore` hace de guardián global del modo de solo lectura, y `ReminderSheet` no sigue el patrón de reclamar del resto;
  - resto de R8-F-06: con varios tipos de IVA, «IVA del 21 % sobre {base}» interpola la base con `formatMoney`, así que una rectificativa la pinta con guion. Y comprobar con un lector de pantalla real que «menos 15,00 €» se lee separado (en jsdom sí).
- `CorrectiveEditor` no pregunta al pasar de su borrador a otra factura (misma ruta, otro id) si el guardado del motivo ha fallado: lo escrito se pierde. Los otros dos editores sí preguntan. Basta un `onBeforeRouteUpdate` con `guard.canLeave`. Visto al extraer la base común de la SPA (26/12/2026), que no lo cambia.
- Duplicación medida en el análisis general, 25/12/2026 (ventana de 50 tokens): 1,5 % en `backend/src` y 12,3 % en `frontend/src` sin pruebas. Con otro medidor, la base común de la SPA (26/12/2026) la baja en `frontend/src` del 15,6 % al 9,4 %. Queda:
  - SPA: `BaseAlert` y `BaseBadge`; `BaseField` y `ComboBox`; los campos «Para quién es la obra» y vivienda de `QuoteEditor` e `InvoiceDataFields`, que tienen textos y avisos distintos; `QuoteCreateView` e `InvoiceCreateView`, y las vistas del PDF;
  - backend, menor: `embeddings/pinning.py` y `speech/pinning.py`; el esqueleto de aceptar, rechazar, revisar y enviar un presupuesto; las dos purgas periódicas, y el chat y la extracción en `ai_usage/metering.py`.
- CI, job `imagen`: el paso «Logs de Compose si algo falla» ya no falla si el job cae antes del arranque (en `main` desde `0bd455c`), pero no se ha visto en una ejecución fallida con el arreglo.
- Base local del portátil: queda la cuenta de prueba `voz-prueba-2-3@example.test` (Bloque 9, fase 2.3; contraseña aleatoria no guardada), y la última pila local corrió con la imagen `kapataz:medir-voz-base`.
- Funciones con demasiados argumentos (análisis general, 25/12/2026): `bootstrap.py:250` (20), `agent/orchestrator.py:235` (13) y `queue/worker_app.py:720` (12). Agruparlos en un objeto de dependencias si se tocan.
- Documentación duplicada a mano (análisis general, 25/12/2026): `docs/01` repite §1 y §3 del plan maestro y hay que editar los dos a la vez. Dejar el texto solo en `docs/01` y enlazarlo desde el plan.
- Invisibles Mn que `compatible_view` aún no quita, como U+17B4 y U+17B5 (vocales inherentes jemeres). SL2-03 se cerró en el Bloque 6 con una lista explícita de invisibles que no son Cf; ampliarla si aparece otro (`ingeniero-ia`, 09/12/2026, baja).
- CA-CH-35 y CA-CH-38 del chat (`docs/06-diseno-chat.md`) con Playwright: elementos interactivos de al menos 44 × 44 px a 360 px de ancho, y sin desplazamiento horizontal a 320 px y zoom 200 % con un texto largo sin espacios. Se hacen junto con la automatización de los escenarios Gherkin con Playwright (plan maestro, Bloque 11). Aplazado por Borja el 08/12/2026, en la fase 2.3 del Bloque 6 (propuesta de `qa-testing`).
- Chat, resto de la auditoría en navegador de la fase 2.7 del Bloque 7 (15/12/2026; Chromium con axe-core). Son del Bloque 6:
  - cuatro avisos moderados de axe de buenas prácticas, no de WCAG: el `h3` de «Fuentes» salta un nivel, hay dos `banner` sin nombre que los distinga y la caja de escribir queda fuera de las regiones.
- WebKit en las pruebas de navegador (R20-05, `revisor-codigo`, 31/12/2026): ADR-027 pide Chromium, WebKit y móvil, y `playwright.config.ts` solo lleva Chromium, de escritorio y con tamaño de móvil.
- Tres maneras de vaciar un almacén de la SPA al cerrar sesión (R20-08, mismo origen): `session.onClear` en el chat, el aviso de IA y el espacio; un `watch` de `user_id` en `stores/documents.ts`, y otro de `user` en `stores/quotes.ts`. Sin fallo conocido: pasar los dos últimos a `onClear`.
- Pasar a Playwright, con esa automatización, la auditoría que la fase 2.7 del Bloque 7 hizo con un guion suelto: axe, 44 px a 360 px, sin desbordes ni recortes a 320 px, `h1` único y movimiento reducido en las pantallas de presupuestos y catálogo (CA-PR-109, 113, 115, 116 y 119). Hoy no hay ninguna prueba automática que lo repita. Lo mismo con la de facturas de la fase 2.9c del Bloque 8 (`docs/08` §13.1), que incluye el recorrido del criterio de terminado desde la interfaz. Con ella, comprobar a 320 px que el número del botón de emitir baja entero (R8-F-07, arreglado en la fase 4b del Bloque 8 sin verlo en navegador).
- CA-VO-28 de la voz (`docs/09-diseno-voz.md` §11) con Playwright: E2E en Chromium con el micrófono falso (`--use-fake-device-for-media-stream` y `--use-file-for-fake-audio-capture` con un WAV fijo) y `FakeTranscription`: dictar, ver el texto en el campo, editarlo y enviarlo; el chat responde con `FakeLlm`. Con él, CA-VO-26 a 320 px y zoom 200 % en todos los estados de la franja. Aplazado por Borja el 22/12/2026, al cerrar la fase 2.4a del Bloque 9, para no añadir `@playwright/test` antes de la automatización del Bloque 11.
- Revisión de cierre del Bloque 9, SPA (`revisor-codigo`, 23/12/2026; reparto de Borja, mismo día). Observaciones que no se arreglaron en la fase 4b:
  - R9-F-08: si el navegador corta la pista, `recorder.stop()` puede perder el último `dataavailable` (el trozo de menos de un segundo). Comprobarlo en Chromium y Safari con el E2E de CA-VO-28;
  - R9-F-09: la región viva del aviso de la voz nace llena, igual que la de `ChatNotice`, y algunos lectores no leen una región que aparece ya con texto. Probarlo con NVDA y VoiceOver;
  - R9-F-13: CA-VO-13 se comprueba buscando los `import` en `ChatView.vue` y `useVoice.ts`, no en el JS inicial que sale del build. Con Playwright, mirar que `engine` no se pide hasta pulsar «Dictar».

## Después del cierre de portafolio (propuesta 05; Borja, 28/12/2026)

Va antes de la 1.0.0. Las entradas de cada fase siguen en la sección «Bloque 10».

- Fase 7b, exportación de datos (RF-CF-03). La gestión de proveedores (S9b-21) fue la 7a. Decidir si el ZIP lleva los datos anteriores de clientes, de proveedores y del propio profesional (`former_party_data`).
- Fase 8, la parte de cerrar la cuenta (RF-AC-06), que antes tiene que ofrecer la exportación.
- Fases 10 y 11, pago con Stripe y solo lectura.
- Fase 12, asistente de primer arranque y logotipo. Al final del asistente, «Probar con datos de ejemplo» (`docs/11` §7), con `DemoEnterSheet`.
- Fase 13, catálogos de proveedor.
- Fase 16, deuda aplazada del servidor.
- Fase 17, prueba de carga.
- Fase 18, copia continua y simulacro de restauración.
- Fase 19, métricas, alertas, tareas para todas las cuentas, SBOM, ensayo del despliegue y propuestas de seguridad P-10, P-11, P-12, P-16 y P-17.
- Bloque 12, módulo VERI*FACTU.

## Lo que cuesta dinero (Borja, 28/12/2026)

Todo va al final y en este orden. Borja no puede pagar ahora un servidor, así que no hay demo en producción. Nada se lanza sin que lo pida, con el importe delante.

| Orden | Qué | Coste conocido | Antes hace falta |
|---|---|---|---|
| 1 | Piloto con Claude real (`docs/04` §7.7) | 1,21 $ en el caso central; se corta en 5 $ | Los requisitos de «Evaluaciones de pago del Bloque 6» |
| 2 | Demo en local con Claude real y grabación del vídeo (Borja, 28/12/2026; propuesta 05, G4), con el [guion](portafolio/guion-demo.md) | Sin estimar: se calcula con las cifras del piloto | El piloto, y la aplicación terminada |
| 3 | Campaña de evaluación completa (Bloques 4, 6 y 9b) | Presupuestos aprobados de 86,92 $ y 45 $, sin tope común decidido | El piloto. Hay que volver a estimarla: 152 extracciones en vez de 148, y el lote de compras |
| 4 | Servidor, primer despliegue y Parte II | Sin precio | Bloque 12 (ADR-014) |
| 5 | Copias fuera del servidor, proveedor de VERI*FACTU, asesor y abogado | Sin precio | «Terceros», al final de este documento |

## Bloque 12 (despliegue y VERI*FACTU)

- **Variables y tareas al desplegar** (salen de `HANDOFF.md`, 28/12/2026):
  - `REAL_INVOICING_ENABLED` se queda en `false`: con `true`, la aplicación no arranca. `SYSTEM_PRODUCER_NAME`, `SYSTEM_PRODUCER_TAX_ID` (vacía, usa un NIF ficticio) e `INSTALLATION_NUMBER` son del Bloque 8;
  - en una base que ya tuviera datos, un `kapataz-admin reindex` por cuenta: tras la migración 0020, por los presupuestos enviados, y tras la 0024, por las facturas emitidas. En una base nueva no hace falta.
- R9-B-13 (observación de la revisión de cierre del Bloque 9, `revisor-codigo`, 23/12/2026; reparto de Borja, mismo día): en `api/errors.py`, el `resets_at` del tope diario de la voz sale en UTC y el `period_end` de `asistente-no-disponible`, con la zona con que llega. Normalizar las zonas de las fechas de los problemas a la vez que las del contrato del chat, que usa el mismo `period_end`.
- **Límite de gasto en la consola de Anthropic** (ADR-028; Borja, 08/12/2026): fijarlo en el espacio de trabajo de producción antes del primer despliegue. Es la segunda barrera del tope global de consumo, que no bloquea entre cuentas: si varias reservan a la vez, el exceso queda acotado por esas reservas.

### Despliegue en el VPS (respuestas del administrador del 12/11/2026, recogidas en ADR-014)

- Servidor de referencia (Bloque 5, 01/12/2026): ningún documento lo define, aunque lo usan el criterio de terminado del Bloque 5, RNF-14 y RNF-16 (hueco 23 de `docs/04` §9). Fijarlo (el VPS compartido con KronoQR) y repetir allí la medida del reindexado completo de la demo, hecha de forma provisional en el portátil con los límites del worker.
  - **Con jina** (modelo de producción desde el 02/12/2026), el reindexado tarda en el portátil 28-30 s y 32 s (electricista y albañil) desde la fase 4, con los fragmentos de uno en uno; antes, 86 s y 109 s (`docs/operacion/despliegue.md` §12.5). Esas medidas no incluyen los presupuestos de la app, que se reindexan desde el Bloque 7. En el servidor tiene que bajar de 2 min; si no, ADR-007 se reconsidera.
  - **Memoria:** dimensionar el servidor para un worker y un `kapataz-tools` de 2 GiB y una api de 2 GiB (medida del Bloque 6, `despliegue.md` §12.5), además de PostgreSQL y lo que ya corre en el VPS. Desde el Bloque 9, también `kapataz-voz` (1 CPU y 1 GiB con `base`; 1,5 GiB con `small` y 2,25 GiB con `large-v3-turbo`, `despliegue.md` §13.5) y el tmpfs del audio (64 MiB, en la memoria de la api).
  - **Swap y el audio dictado** (Bloque 9, D3): el tmpfs `kapataz-audio` puede ir a la swap del anfitrión. Comprobar que el VPS no tiene swap o que va cifrada; si no, el audio podría acabar en disco (`despliegue.md` §13.4).
- Respondido: el proxy es el nginx de KronoQR; la red compartida es `kronoqr-app` (172.18.0.0/16 de confianza); los secretos van en `/opt/kapataz/.env`; `kapataz.kodigolab.es` es producción y no habrá staging (Borja, 12/11/2026); volúmenes `kapataz-db-data` y `kapataz-uploads`; despliegue manual por imagen etiquetada y vuelta atrás a la etiqueta anterior.
- Al desplegar la primera versión, el administrador añade al nginx el bloque de `kapataz.kodigolab.es`, apuntando a `kapataz:8000`, con redirección a HTTPS, cabeceras `X-Forwarded-*`, `proxy_buffering off` y tiempos de espera de 300 s para el SSE, y `client_max_body_size 50m`. La subida de PDF de la app admite 41 MiB por petición (2 PDF de 20 MiB; ADR-010, S4-01), por debajo de esos 50 MiB; comprobarlo con la fila «Tamaño de subida» de `docs/operacion/despliegue.md` §8.
- Con el SMTP de producción, abrir un email de verificación real: comprobar que el enlace apunta a `https://kapataz.kodigolab.es/verificar-email` y que caduca a las 24 horas. En local no se puede ver, porque `EMAIL_BACKEND=fake` no guarda nada (01/12/2026).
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
- S8-04 (baja; revisión de seguridad del Bloque 8, `seguridad-ia`, 18/12/2026; reparto de Borja, mismo día): `verify-billing-chain` solo compara con la factura lo que va al registro de la AEAT. Un cambio por SQL en las líneas, los domicilios, el IBAN, la retención, la garantía o el vencimiento no se detecta, y el PDF se regenera con él. Propuesta: guardar al emitir una huella del contenido completo y que el verificador la compare.
- S8-05 (baja; revisión de seguridad del Bloque 8, `seguridad-ia`, 18/12/2026; reparto de Borja, mismo día): RN-13 (en la cuenta normal no se emite mientras quede un pendiente legal) solo está en el código (`issue_invoice.py`), no en el trigger `invoices_check_issue`. Llevarlo a la base de datos junto con la guarda estructural de S6-12.
- La serie `R` de las rectificativas no se compara con el histórico importado, y D4 de la propuesta 02 la fija: si el profesional importó facturas `R-2026-…`, la app emitiría números repetidos. La serie de las facturas sí se comprueba (`docs/08` §4). Con `REAL_INVOICING_ENABLED=false` no puede pasar con facturas reales; decidirlo con la asesoría (S2-07), aunque cambie D4. Origen: fase 2.4 del Bloque 8, 16/12/2026; aplazado por Borja el 22/12/2026.
- S8-06 (baja; revisión de seguridad del Bloque 8, `seguridad-ia`, 18/12/2026; reparto de Borja, mismo día): el choque de la serie de la app con el histórico importado solo se comprueba al emitir. Si después se aprueba una factura importada con un número que la app ya ha emitido, nadie avisa. Comprobarlo también al aprobar una factura importada del año en curso.
- Observación de la revisión de seguridad del Bloque 8, `seguridad-ia`, 18/12/2026; reparto de Borja, mismo día: T-48 (`docs/03`) y `docs/plan-verificacion-kapataz.md` piden `test_a09_aviso_si_cadena_rota`, que no existe (marcada como prevista el 25/12/2026). Es la alerta periódica del verificador; hacerla con ella.
- S2-10: la vuelta atrás de la migración 0003 borraría facturas (DROP de las tablas fiscales); bloquearla con datos fiscales, con una vía de escape para las pruebas.
- Contraste con los esquemas de la AEAT de las interpretaciones provisionales del Bloque 2 (`billing_record.py`): con inversión del sujeto pasivo (S2), `TipoImpositivo` y `CuotaRepercutida` van a `0.00`; `RechazoPrevio` se trata como S/N (la AEAT admite también X) y `SinRegistroPrevio` siempre es N; `FechaHoraHusoGenRegistro` se genera en UTC (`+00:00`).
- Envío a la AEAT fuera de la transacción de emisión.
- Que el espacio de demostración y las facturas anteriores a la 1.0.0 nunca lleguen a la AEAT de producción (P-07).
  - S6-12 (revisión de seguridad intermedia del Bloque 6, `seguridad-ia`, 08/12/2026): los registros de facturación de la demo quedan pendientes de envío. Hace falta una guarda estructural, no solo una opción de configuración, que impida enviarlos a la AEAT (Borja, 09/12/2026).
- Protección de las autorizaciones con copia del DNI (P-08).

De la fase 6 del Bloque 9b (26/12/2026):

- **Los índices GIN de texto y de trigramas no se usan con el rol de la app.** Con RLS, PostgreSQL no evalúa `@@`, `%` ni `LIKE` antes que la política, porque no son *leakproof*, y lee las filas de la cuenta. Medido en `purchase_lines` (30 ms con 25.000 líneas en una cuenta) y `suppliers`; por el mismo motivo debería pasar en `customers`, en las líneas de las facturas y en `chunks`, sin comprobar. Los `EXPLAIN` anteriores que se lanzaron como propietario no lo ven. Medir con el rol de la app y decidir si se quitan los índices que no sirven.

## Antes de la 1.0.0

- Observación de la revisión de seguridad del Bloque 9 (`seguridad-ia`, 23/12/2026; reparto de Borja, mismo día): PyAV, con FFmpeg dentro de su rueda, va en la imagen con `faster-whisper` aunque Kapataz no lo use (la cabecera del WAV se lee con `struct` y las muestras, con `numpy.frombuffer`). ADR-022 ya lo recoge como superficie presente e inactiva (cierre del Bloque 9). Falta seguir sus avisos de seguridad con los de la imagen y revisar su licencia (ADR-022, «Licencias»).
- S8-03 (baja; revisión de seguridad del Bloque 8, `seguridad-ia`, 18/12/2026; reparto de Borja, mismo día): `user_amounts` (`application/agent/figures.py`) acepta como «dicho por el usuario» cualquier número de toda la conversación, también años, días o teléfonos. Acotarlo a los mensajes recientes y a las cifras con contexto de dinero, y documentarlo en ADR-018. Probarlo con la campaña de evaluaciones de pago, que ya incluye las herramientas de escritura.
- Observación de la revisión de seguridad del Bloque 8, `seguridad-ia`, 18/12/2026; reparto de Borja, mismo día: comprobar que el NIF ficticio de productor de la demo (`B39361134`, `bootstrap.py`) no es de una empresa real; si lo es, sacarlo del generador sintético como los de las pruebas.
- Segmento 4 de la numeración de teléfonos sintéticos: contrastar con las atribuciones vigentes de la CNMC que sigue sin atribuir (`tools/synthetic/people.py`, ADR-020, decisión 8).
- NIF de productor escritos a mano en las pruebas (`A58818501` en `tests/billing_support.py`, `tests/unit/domain/billing_factories.py`, `test_billing_record.py` y `test_repr_datos_personales.py`): pueden coincidir con una empresa real. Sacarlos del generador sintético, como el de la demo (`SYSTEM_PRODUCER_TAX_ID`; `qa-testing`, 08/12/2026).
- DNI sintéticos: no hay rango reservado y casi todos los números están expedidos. Documentar el riesgo residual en docs/03 y consultarlo con el abogado. Sube la prioridad de P-07.

- OWASP 2026 (análisis general, 25/12/2026). La lista web vigente sigue siendo la de 2025; las de 2026 son la de aplicaciones LLM y la de agentes. Las dos tareas ya están en `docs/plan-verificacion-kapataz.md` (Fase 7): migrar la numeración de LLM en un solo PR (ADR-021, `traceability.py`, marcadores, nombres de pruebas y `docs/03`) y decidir si se adopta la de agentes (decide Borja).
- Los ADR 014 y 016 citan cinco pruebas que aún no existen. Al escribirlas, ponerles ese nombre o corregir el ADR: `test_transporte.py` (ADR-014, Bloque 12), y en el Bloque 10 las cuatro de pagos (ADR-016). Los demás nombres se corrigieron el 25/12/2026 con la aprobación de Borja.

## Después de la 1.0.0

- Enseñar el precio de coste en el editor de presupuestos, nunca en el PDF del cliente (propuesta 01, D6; Borja, 16/12/2026).
- **Repetir el vídeo de la demo y el de redes sociales** con la 1.0.0 ya publicada (Borja, 01/01/2027). Se graban con `frontend/demo/record.sh` y `record.sh redes`; los textos están en `narration.json` y `social.json`, y el guion, en `docs/portafolio/guion-demo.md`. Antes hay que repasar los capítulos, para que entre lo que se haya construido desde el 01/01/2027. Con Claude real cuesta dinero: decidirlo entonces.

## En el bloque al que afecte cada una

- Lectura de lo emitido: los objetos de valor se siguen validando al leer (`TaxRate`, longitudes de líneas, partes, número y `SystemInfo`, dígito de control del NIF; `BillingRecord` se reconstruye con su constructor); endurecerlos rompería la lectura. Si cambia el cálculo de importes (ADR-009), las emitidas dejarán de cargarse: antes hará falta un ADR que haga de los importes guardados la fuente de verdad. Un borrador que incumpla una regla endurecida no se puede abrir: leerlo e informar de qué incumple. Revisar si `quote_repository.py` tiene el mismo patrón con las versiones enviadas.
- Propuestas de seguridad (`docs/03-modelo-amenazas.md` §8): P-06, P-14 y P-15 están resueltas, P-05 retirada, y P-01, P-02, P-13 y P-20 ya aplicadas en el código (25/12/2026). P-03, P-04, P-09 y parte de P-16 tienen diseño y fase en el Bloque 10 (27/12/2026). P-10, P-11, P-12, P-17 y el resto de P-16 van en su fase 19. Las otras 4 siguen abiertas.
- Umbrales de evaluación sin fijar (`docs/04-evaluacion-ia.md`).
- 1 pregunta de diseño abierta (`docs/02-arquitectura.md`, §Diseño): la 10 (Bloque 12). La 7, la 8 y la 14 se decidieron en la fase 1 del Bloque 10 (27/12/2026).
- npm: quedan 7 vulnerabilidades moderadas en herramientas de desarrollo (`@vue/test-utils` → `js-beautify` → `editorconfig`/`glob`/`minimatch`, y desde el 30/12/2026 `vite-plugin-pwa` → `workbox-build` → `glob`), que solo se arreglan con `npm audit fix --force` (30/11/2026; eran 14). Borja, 30/11/2026: sin `--force`. Se espera a una versión nueva de `@vue/test-utils` y se revisa en cada bloque. El 31/12/2026, `js-beautify` 2.1.0 ya sale del rango avisado: subirlo en un PR propio. `vite-plugin-pwa` sigue sin versión corregida (la última es la 2.0.0).
- pip-audit ignora CVE-2026-137940 (Pillow 13.0.0, sin versión corregida al 22/12/2026) en el CI y en la skill `kapataz-verificar`. Solo afecta a la división y el módulo de `ImageMath` con una imagen TIFF manipulada, y Kapataz no usa `ImageMath`. Borja, 22/12/2026: excepción aprobada. Al salir la versión corregida, subir Pillow y quitar `--ignore-vuln`. Si antes se empieza a usar `ImageMath`, revisarlo.

## Excepción aprobada: prueba del Bloque 1 con un móvil real

- Iniciar sesión en `https://<IP>:8443` desde un móvil real y comprobar que el chat responde con `FakeLlm` (`sh deploy/local-up.sh --https <IP>`; guía en `docs/operacion/https-local.md`). Anotar móvil, navegador y resultado, y marcar la casilla de mkcert del Bloque 1 en el plan maestro.
- En el portátil funciona (`https://192.168.4.37:8443`); desde el móvil no abre. El cortafuegos activo es el de Bitdefender, que sustituye al de Windows, y la regla para `com.docker.backend.exe` con el puerto 8443 no bastó.
- Por revisar: tipo de red de la Ethernet en Bitdefender (Hogar/Oficina) y modo oculto; que el móvil esté en `192.168.4.0/22` y no en una red de invitados; el error exacto del móvil; probar con el cortafuegos desactivado un momento. El portátil también tiene la Wi-Fi conectada (`192.168.4.33`).
- En la misma prueba, compartir el PDF de un presupuesto con el menú real del móvil (RF-PR-08; fase 2.4 del Bloque 7, 15/12/2026). En el navegador solo se ha probado con un menú sustituido.

## Excepción aprobada: medida de la voz y prueba en móvil del Bloque 9 (fases 2.2b y 2.5)

Borja, 23/12/2026: el Bloque 9 se cierra sin las grabaciones de las 40 frases y sin móviles para probar. Las dos cosas, antes de la 1.0.0. Hasta entonces, el criterio de terminado del Bloque 9 se cumple a medias, y `base` y los 120 s del tiempo máximo son provisionales (ADR-011 y ADR-026, «Precisiones del Bloque 9»).

- **Medida (fase 2.2b):** Borja graba las 40 frases de `evals/speech/` en `evals/speech/audio/`; se descargan los `model.bin` de `small` y `large-v3-turbo` de su revisión fijada en `models/speech/<directory>/`, y se lanza `uv run python tools/measure_speech.py --model base --model small --model large-v3-turbo --threads 1 --threads 2`, desde `backend/` (`docs/04` §4.6, «Cómo medir» en `evals/speech/README.md`). Queda sin medir: el WER y el acierto en los términos de oficio de cada modelo, y RNF-14 (15 s para 30 s de audio) en el portátil con los límites del contenedor. En el servidor de referencia se repite en el Bloque 12.
- **Con las cifras:** Borja elige el modelo, el de menor error que cumpla RNF-14 (ADR-011, D10); se fija el tiempo máximo de la transcripción (`DEFAULT_TIMEOUT_SECONDS` de `run_transcription.py`, ADR-026), y se escriben `docs/04` §4.6 y §7 con el registro. Si elige `small` o turbo, en el mismo PR: `ARG VOICE_MODEL` del Dockerfile, el límite de memoria de `kapataz-voz` (`docker-compose.yml` y `despliegue.md` §13.5) y el `--memory` del paso de Whisper del job `imagen`.
- **En la medida** (observación de la revisión de seguridad del Bloque 9): con silencio o ruido, Whisper puede devolver tal cual el prompt inicial (el vocabulario de oficio), que no está entre las alucinaciones conocidas. Si sale, tratarlo como `no-se-ha-entendido` (`classify_transcript`).
- **Móvil real (fase 2.5):** presupuesto por voz de extremo a extremo en Android y en iOS (ADR-011, «Verificación»; ADR-027), en la misma sesión que la prueba del Bloque 1 (sección anterior). En Safari de iOS, comprobar que `OfflineAudioContext` de 16 kHz decodifica el MP4 grabado (`docs/09` §7). CA-VO-26 a 320 px y zoom 200 %, a mano; el automático va con CA-VO-28 en el Bloque 11. Si solo se puede probar un sistema, el otro sigue en esta excepción (criterio de terminado del Bloque 9).

## Excepción aprobada: fotos reales y prueba en móvil del Bloque 9b

Borja, 27/12/2026: el Bloque 9b se cierra sin sus fotos y sin la prueba en un móvil real. Las dos cosas, antes de la 1.0.0. Hasta entonces, el umbral de «Repite la foto» (79) y el acierto mínimo del 90 % son provisionales.

- **Fotos reales (D8, hueco 24 de `docs/04` §9):** Borja hace unas 20 fotos con su móvil de documentos sintéticos impresos, que se quedan fuera de git. Se repite la medida (`measure_photos.py --reales`) y se revisan el umbral y el acierto mínimo. Con 79 se rechaza el 23 % de las fotos simuladas de compras que se leían enteras; con 68, el 4 % (`docs/04` §7.13).
- **Móvil real:** una foto de una factura de proveedor acaba en compras tras confirmarla, en la misma sesión que las pruebas de los Bloques 1 y 9. En Android y en iPhone, «Hacer foto» y «Adjuntar» abren la cámara (R9b-34). En iPhone, Safari convierte a JPEG las fotos HEIC cuando el campo solo acepta `image/jpeg` (WebKit 303803 es un informe de error, no documentación).

## Bloque 9b: arreglos sin segunda revisión

Los arreglos de la fase 7 (S9b-41 a 43 y R9b-53 a 58) no han vuelto a pasar por las revisiones. De S9b-37 a 40 no quedó escrita la descripción: la fase 7 releyó entero el código de la fase 6, sin confirmarlos uno a uno. Lo cubre la auditoría de la Parte II.

## Bloque 9b: detalles conocidos del listado de documentos

- El contador de avisos puede quedar desfasado hasta abrir el documento, y la fila de un documento de emisor dudoso enseña la clase leída, porque el listado no trae la duda.

## Bloque 9: decisiones de la voz por confirmar

Decisiones que se tomaron al desarrollar el Bloque 9 sin estar en la propuesta 03 ni en `docs/09`, y que Borja aún no ha confirmado. Salen de «Pendiente» de `HANDOFF.md` al integrar el bloque (PR #20, 23/12/2026). Si alguna cambia, el cambio va en el bloque que toque esa parte; la confirmada se borra de aquí.

- **Fase 2.1**:
  - 6 subidas por minuto y usuario (`MAX_TRANSCRIPTIONS_PER_MINUTE`).
  - El tope diario cuenta todo audio aceptado, también el cancelado y el fallido.
  - Las filas se borran cuando se crearon antes del día anterior (hora de Madrid).
  - Solo se admite la cabecera WAV canónica de 44 bytes.
  - El 409 `asistente-no-disponible` lleva `reason` (`limit_reached`, `unavailable`, `subscription_inactive`) y `period_end`.
  - Cancelar una transcripción ya terminada entrega su texto y lo descarta; una fallida también se entrega una sola vez.
  - Si el worker muere y la tarea vuelve a la cola, la transcripción queda fallida (`fallo-de-transcripcion`) en vez de repetirse.
  - Lista de alucinaciones conocidas de Whisper (`application/use_cases/speech/hallucinations.py`), que cuentan como `no-se-ha-entendido`.
  - `VOICE_AUDIO_DIR` por defecto `/run/kapataz-audio`.
- **Fase 2.2a**:
  - `VOICE_BACKEND=fake` por defecto, como `LLM_BACKEND`. En el Compose de la fase 2.3, `kapataz-voz` lleva `whisper`.
  - numpy se usa directamente (pasar las muestras a `float32`) sin declararlo en `pyproject.toml`: llega con faster-whisper y fastembed.
  - `beam_size` 5, el de faster-whisper; la evaluación lo anota y podría bajarse si no se llega a RNF-14.
- **Fase 2.4a**:
  - `asistente-no-disponible` con `reason: unavailable` (tope global o modelo caído) da el aviso de la voz «No se ha podido transcribir»: el del chat lleva un «Volver a intentarlo» que reenvía el último mensaje.
  - Un 429 sin `Retry-After` dice «Espera 60 s».
  - Un corte de red al consultar el estado no se da por fallo: se sigue preguntando cada segundo hasta que el servidor responde (o la caduca) o el usuario cancela.
  - Un error del micrófono que no es permiso, falta de dispositivo ni dispositivo ocupado da «No se ha podido preparar el audio».
  - Se puede dictar mientras el asistente responde: el texto cae en el campo y se envía después.
- **Fase 2.3**:
  - `kapataz-voz` no recibe el `.env`, sino solo `APP_ENV`, `DATABASE_URL` y las `VOICE_*` (`VoiceWorkerSettings`, base de `Settings`): era la única forma de cumplir D1 («no recibe secretos que no necesita») sin que `Settings` exigiera `SECRET_KEY`.
  - El argumento de construcción se llama `VOICE_MODEL` y no `VOICE_MODEL_KEY` como el de embeddings: es a la vez el valor de la variable de la imagen, y con `KEY` Docker avisaba de un posible secreto.
  - tmpfs del audio de 64 MiB (unas 33 grabaciones de 60 s en cola). Lleno, desde la 3b, 503 `voz-ocupada` con `Retry-After` (S9-02).
  - `kapataz-voz` con 1 CPU, 1024m (reserva de 128m), 128 procesos, `start_period` de 60 s y `stop_grace_period` de 30 s.
  - La imagen lleva los dos modelos (embeddings y Whisper) en todos los contenedores, aunque solo `kapataz-voz` cargue Whisper (D1: misma imagen).
- **Fase 3a**: el rol de la voz no lee la columna `text` (más estricto que lo aprobado, «SELECT de columnas»); `kapataz-voz` con su propia app de procrastinate, sin periódicas; `10-roles.sh` repetido en cada `deploy.sh` y `local-up.sh`, y `--no-unlogged-table-data` ya en `backup-db.sh`. Riesgo que queda: `kapataz_voice` puede tomar, terminar o borrar tareas de otras colas (solo llevan identificadores; sin RLS en `procrastinate` no se acota más).
- **Fase 3b**: `Retry-After: 30` y reserva de 2 MiB en el tmpfs; 4 subidas de audio a la vez y 2 por cuenta, con 5 s de espera (el 429 de los huecos es `demasiadas-peticiones`, como el del ritmo, y la SPA dice igual «Has dictado muchas veces seguidas»); la comprobación de `fake` en producción en `build_transcriber` y no en los ajustes. No se ha hecho lo opcional de S9-02: que el worker pare entre trozos al ver la transcripción cancelada, y que la api rechace subidas con el latido de `kapataz-voz` viejo.
- **Fase 4a**: R9-B-14 va en el Bloque 11, junto a R8-B-08, y no en el 12 como decía el reparto; en la evaluación, un texto de más de 4.000 caracteres cuenta como fallo, como en la app, pero su WER se calcula igual.
- **Fase 4b**: el tope de 2 s de `logout` esperando el `DELETE`; R9-F-14, hecho en la fase 5 del Bloque 9b; el foco solo se mueve al bloquearse el chat si estaba en el botón o la franja. No se ha hecho: si se cierra sesión con la subida aún en vuelo, el `DELETE` de después ya va sin sesión (el servidor la caduca a los 15 minutos).

## Excepción aprobada: evaluación con Claude real del Bloque 4 (fase 6)

Borja, 30/11/2026: aplazada por presupuesto, hasta que él avise de que se puede lanzar. Debe hacerse antes de la 1.0.0. Se junta con las evaluaciones de pago del Bloque 6 si para entonces ya existen.

- Tramo 1 (prueba corta de 5 documentos y barrido low/medium/high) y tramo 2 (confirmación ×2 y variante sin seudónimos), según `docs/04-evaluacion-ia.md` §4.1. Guía para Borja en `docs/pruebas_IA_coste/README.md`; arnés en `backend/tests/evals/`. Antes de lanzarlo, rehacer la estimación con los precios del día y con el prompt de extracción versión 2 (asunto del trabajo, Bloque 5, 01/12/2026): pide un campo más y cambia su huella.
- Queda sin medir: RNF-06 (precisión en campos críticos), RNF-05 (tiempo por documento), la clasificación, la confianza de los campos erróneos y el coste real por documento. El criterio de terminado del Bloque 4 se cumple a medias hasta entonces.
- Queda sin decidir: modelo y `effort` en `platform_settings` (sin ellos, la app responde «IA no disponible»), y una llamada frente a dos.
- Queda abierta la condición de S4-07: si el modelo marca `texto_oculto` en las trampas. Si no lo marca en las tres repeticiones, pasa a condición del PR del arreglo: el texto invisible del PDF (blanco, de menos de 2 pt o fuera de la página) va a Claude y la persona no lo ve en el visor. En el sandbox, contarlo por página y marcar `contenido_sospechoso` por encima de un umbral (y, si se puede, no enviarlo). La entrada estaba en la sección del Bloque 6; se junta aquí al cerrarlo (`arquitecto-python`, 09/12/2026).
- S4-05 (revisión de seguridad del cierre del Bloque 4, `seguridad-ia`, 29/11/2026; cierre de ADR-030; pasa aquí por decisión de Borja, 09/12/2026): el NIF, el IBAN o el teléfono de un cliente no registrado que el OCR deforma llegan visibles a Claude. En las páginas de OCR, sustituir sin exigir el dígito de control las fichas de 8-10 caracteres con 6 cifras o más junto a «NIF/DNI/NIE/CIF», tras un mapa de confusiones (O→0, l/I/|→1, S→5, B→8, Z→2); añadir a RNF-17 una métrica de identificadores deformados y anotarlo en el RAT y la EIPD. Se mide en el tramo 2, con las páginas de OCR del dataset.
- Si la precisión no llega, el arreglo (prompts o esquema) va en un PR propio, con el registro en `docs/04` §6 y §7.

## Excepción aprobada: evaluaciones de pago del Bloque 6 (fase 3)

Borja, 09/12/2026: todo lo que gaste dinero en la API de Claude se aplaza hasta que él avise. Se junta con la fase 6 del Bloque 4 en una sola campaña de evaluación, antes de la 1.0.0. El Bloque 6 se cierra sin ellas. El 25/12/2026 confirmó que tampoco se adelanta el piloto: todo espera al final.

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
  - **la campaña mide `claude-opus-5-6`**, el modelo definitivo (Borja, 28/12/2026; ADR-005). El `effort` se vuelve a comparar entero: un nivel no significa lo mismo que en la 5.5;
  - **escribir el modelo y el `effort`** en `platform_settings` de la base de datos de medida, con `kapataz-admin activate-model` y `set effort_…` en `kapataz-operator` (ADR-031). Requisito previo de la campaña (mismo origen; Borja, 09/12/2026).
- Lo que añade el Bloque 7 (15/12/2026): `proponer_presupuesto` y el prompt versión 3 solo se han probado con `FakeLlm`; y los arneses de búsqueda solo miden el histórico, así que falta medirla con los presupuestos de la app en el mismo índice (ADR-007, «Bloque 7»).
- Lo que añade el Bloque 8: `proponer_factura`, `proponer_rectificativa` y `proponer_cobro` solo se han probado con `FakeLlm`. `proponer_factura` no lleva líneas adicionales ni garantía, ni `proponer_rectificativa` el motivo del IVA (ADR-018, fase 2.8b, 17/12/2026); si la campaña muestra que se piden a menudo, se valora añadirlos.
- Lo que añade el Bloque 9b (propuesta 01, §7; `docs/04` §4.8): la extracción y la clasificación de los documentos de proveedor y de las fotos (RNF-06, RF-IN-02) y las preguntas de compras del agente (`buscar_proveedores`, `total_comprado`, `precio_de_coste`), solo probadas con `FakeLlm`.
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
  - Del Bloque 10 (27/12/2026), antes de emitir la primera factura real:
    - tras recuperar el servidor con una pérdida de hasta 15 minutos, cómo se dan de alta las facturas ya entregadas que no están en la copia, si basta con seguir en una serie nueva, y cómo sigue la cadena de registros, que es una por cuenta. La serie `R` es fija (ADR-038, K26);
    - quien cierra la cuenta y vuelve a registrarse con el mismo NIF: si basta con avisarle de que use otra serie (ADR-039, K27).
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
  - Subir el IVA de una factura ya emitida: la app no lo hace a un particular (RN-F-13) y, por prudencia, tampoco a una comunidad de propietarios (fase 2.4, 16/12/2026). Confirmar si a la comunidad sí se puede.
  - R8-B-16 (revisión de cierre del Bloque 8, `revisor-codigo`, 18/12/2026): `_NOT_IN_BUSINESS` (`correction.py`) no incluye la vivienda alquilada (`rented_dwelling`), así que a ese destinatario sí se le puede subir el IVA de una factura emitida. Confirmar si actúa como empresario.
  - Inversión del sujeto pasivo en los presupuestos: `quote_totals` no la tiene en cuenta (ADR-034; `arquitecto-python`, 10/12/2026). Revisarla junto con la de las facturas.
  - Si la base de datos debe comprobar que el tipo de IVA encaja con el destinatario y que la copia coincide con la versión del presupuesto. Hoy lo comprueba el dominio.
  - Numeración del histórico importado (`F-2025-…`) frente a la serie que emite la app en el mismo espacio de demostración (S3-12).
  - De la revisión de seguridad del Bloque 8, `seguridad-ia`, 18/12/2026; reparto de Borja, mismo día: cambiar la serie a mitad de año; números repetidos con el histórico importado; la nota del RDL 29/2026 en el PDF; la R4 con los datos actuales del cliente; el margen de un día en la fecha futura; una fecha de operación posterior en los anticipos; y que la `DescripcionOperacion` la proponga el agente (desde la fase 3, el usuario la ve en la tarjeta antes de confirmar).
  - S6-15 (revisión de seguridad intermedia del Bloque 6, `seguridad-ia`, 08/12/2026): desde el Bloque 8, emitir es siempre un paso aparte del borrador, en la pantalla de la factura, y ninguna herramienta del agente emite (ADR-018). Confirmar que basta; la guarda de la demo frente a la AEAT es S6-12 (Bloque 12).
  - Fotos de facturas en papel (Bloque 9b): que sigue vigente el art. 7 de la Orden EHA/962/2007 (la foto no sustituye al papel sin software homologado por la AEAT) y el texto del aviso al usuario.
- **Abogado** (Bloque 10, antes de producción): condiciones de uso, contrato de encargo, política de privacidad, aviso de IA y plazos de conservación. Comprobar también la lista oficial del Marco de Privacidad. La política de privacidad tiene que decir lo que el aviso de IA no detalla: Anthropic guarda hasta 7 años las puntuaciones de seguridad, y lo que la ley le obligue (ADR-029).
  - S10-54-04 (02/01/2027), sin enviar: las consultas salieron en noviembre y no lo llevan. Si se pueden conservar datos ya rectificados de clientes y proveedores, y los del propio profesional, solo para seguir ocultándolos a Claude (arts. 5.1.d y 16 del RGPD); cómo recogerlo en el registro de actividades de tratamiento (RAT); y si basta quitarlos uno a uno cuando alguien pide la supresión, o hace falta una orden que borre todos los de una persona.
- **Proveedores de envío VERI*FACTU** (Bloque 12): elección del proveedor, contrato y autorización de cada cliente; declaración responsable firmada.
- **Anthropic** (antes de usar datos reales, ADR-029): decir en la política de privacidad que guarda los textos 30 días y contárselo al abogado, porque sus consultas dicen que se pidió la retención cero; canal de aviso de subencargados e información para la evaluación de la transferencia. Revisar a mano la lista de subencargados, que no se pudo leer automáticamente. Crear la cuenta de la API de Claude con el email de la empresa: no se puede cambiar después.
- **Stripe** (Bloque 10): pago real.
