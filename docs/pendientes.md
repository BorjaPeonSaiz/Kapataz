# Pendientes por bloque

Trabajo conocido que no es del bloque en curso, ordenado por el bloque que lo resuelve. Desde el 24/11/2026 (Borja) sustituye a la lista larga de «Pendiente» de `HANDOFF.md`, que se queda solo con lo del bloque en curso.

- Cada bloque empieza leyendo su sección y la pasa a `HANDOFF.md` → «Pendiente».
- El PR que resuelve una entrada la borra en el mismo diff.
- Lo que aparezca y no sea del bloque en curso se añade aquí, en la sección del bloque que lo resuelve, con su origen (hallazgo, fecha, agente).
- Lo que depende de terceros (asesor, abogado, Anthropic, proveedor de envío) está al final y en el plan maestro, §1.5.

## PR de limpieza (rama propia, después de integrar el Bloque 4)

Aprobado por Borja el 24/11/2026: no arrastrar deuda que ya se puede cerrar. Lleva la revisión de seguridad de cierre y, si las correcciones tocan seguridad, la segunda pasada.

### Seguridad de la autenticación (adelantada del Bloque 10; Borja, 24/11/2026)

Hallazgos de la revisión de cierre del Bloque 1 (`seguridad-ia`, 17/11/2026):

- **F-02:** secuestro previo de cuenta. Guardar el hash de la contraseña en `email_verifications` y aplicarlo al verificar.
- **F-04:** Argon2 sin límite de concurrencia permite tumbar la api por memoria. Añadir un semáforo y responder 429 o 503.
- **F-07:** cookies con prefijo `__Host-` y CSRF ligado a la sesión.
- Cambiar o recuperar la contraseña debe revocar todas las sesiones.
- **F-08:** `APP_ENV` obligatorio, sin el valor por defecto `local`, y health check que compruebe que `/openapi.json` da 404 en producción.
- **Restos de F-01, por decidir:**
  - `kapataz-admin` corre en `kapataz-tools` y recibe la URL del propietario sin usarla; se puede separar un servicio `kapataz-migrate`;
  - `deploy/deploy.sh` podría lanzar `deploy/check-compose-env.sh production .env` antes de migrar, pero haría falta jq en el servidor;
  - el `.env.local` del portátil conserva la línea antigua `DATABASE_MIGRATION_URL` (vacía e inocua; borrarla a mano, no está en el repositorio).

F-03 sigue en el Bloque 10.

### schemathesis (Borja, 25/11/2026)

El plan y ADR-002 lo piden, pero no está en `pyproject.toml` ni en `uv.lock`. Hay que añadirlo y pasarlo sobre el OpenAPI de los Bloques 1, 2 y 4. Hasta entonces, la cobertura son las pruebas de contrato de `tests/contract/test_openapi_export.py`.

### Calidad de las pruebas y trazabilidad

- **mypy:** revisa en estricto `src/kapataz` y `tools/`, pero no las pruebas (182 errores de anotaciones en el Bloque 1). Tiparlas o darles una configuración propia.
- **Pruebas sin `req`:** 53 en el backend y 2 en el frontend (19 de `traceability.py` y 34 de infraestructura: adaptadores y dobles, SPA, health, OpenAPI, migraciones y cabeceras que no son HSTS). Cada una lleva un comentario «Sin req». Decidir cómo se trazan.
- **`traceability.py`:** que liste las pruebas del frontend sin marcador. Convención del frontend desde el 17/11/2026: `req('ID')` y `owasp('A0X')` al final del título.
- **Cobertura parcial que `--strict` no detecta:** RF-CO-01 (herramientas, Bloque 6), RF-CF-04 (solo la regla del espacio de demostración) y RNF-10 (contrastes automáticos, Bloque 10). Valorar marcarlo en la herramienta.
- **ADR-021:** las categorías OWASP cubiertas por etapas de CI (A03 y parte de A02 y A06).
- `tests/integration/test_rls.py::test_toda_tabla_sin_rls_esta_en_la_lista_cerrada` ya la cubre la prueba del catálogo; se puede retirar.
- **Mutación:** `mutmut` entra con `uv run --with` sin hash; añadirlo al grupo `dev` y al lock (ADR-022). Confirmar que `source_paths` y `only_mutate` son claves válidas de mutmut 3.8.1. De los 16 mutantes equivalentes, seis delatan código redundante para `arquitecto-python`: en `billing_record.py`, `_require_issued` (cuatro `or` que solo acotan tipos para mypy), el `or ""` de la descripción y la segunda condición de base y cuota de la rectificada.

### Revisiones de código pendientes (`revisor-codigo`)

- **Bloque 1 (17/11/2026):**
  - M-04: los mensajes repiten constantes (`MIN_PASSWORD_LENGTH`, 4000); `InvalidChatMessageError` está en `application`, pero hereda de `DomainError`.
  - M-05: `FakeLlm` y `FakeEmail` acumulan mensajes y tokens en memoria en la app real; la captura debería existir solo en las pruebas.
  - M-06: el CI no comprueba que `schema.d.ts` esté al día, y `problem.ts` no cubre todos los tipos de error del backend.
- **Bloque 2 (19/11/2026), antes del Bloque 8:**
  - I-07: las comprobaciones de RN-F-06 están en cuatro sitios (`missing_issue_data`, `issue`, `party.py`, `_parties` de `IssueInvoice`); la pantalla de confirmación y la emisión deben dar la misma lista.
  - M-01: `check_issue_date` se llama dos veces.
  - M-02: validaciones de texto copiadas (nombre de 120, texto sin bordes) en clientes, partes, profesional, líneas y presupuesto.
  - M-04: `works_vat` copia el redondeo de `Money.round` para el porcentaje de material.
  - M-06: marcadores `req` mal asignados (`test_repositorios.py`, `test_tax_id_and_customers.py`, `test_issue_invoice.py`).
  - M-07: higiene de pruebas (prueba de `NullBillingRecordSubmission` fuera de sitio; los campos obligatorios del XSD viven en el código que se prueba).
  - M-08: el doble en memoria se aparta del real (excepciones, `mark_issued`, orden de cobros, rectificadas en `add_draft`).
  - M-09: la arquitectura §7 y los comentarios de `issue_invoice.py` no describen el orden real de bloqueos ni `bootstrap`.
  - M-11: `_locked_head` es poco legible.
  - M-13: código sobrante y mensajes que repiten lo obvio.
- **Objetos de valor con datos personales** (`backend-fastapi`, fase 3b del Bloque 4): decidir una sola política de `repr` (hoy solo `Iban` oculta parte del valor; `TaxId`, `EmailAddress` y `PhoneNumber` lo muestran entero); mover `PhoneNumber` e `Iban` a un módulo común del dominio si `Customer` los necesita; valorar el dígito de control nacional (CCC) en los IBAN españoles, que no está en RF-CF-01.
- **Glosario (lo aprueba Borja):** nombre comercial, teléfono, email e IBAN del profesional (`trade_name`, `phone`, `email`, `iban`; fase 3b del Bloque 4); M-08 del Bloque 1 (`Account` y `Courtesy` en código para la cuenta y la cuenta de cortesía), M-05 del Bloque 2 (`BillingPhase` del glosario frente a `PhaseType`; `AdditionalWork` no existe como tipo) y M-7 del Bloque 3 (`AccountNotFoundError` frente a `TenantAlreadyExistsError`).

### Restos pequeños

- `ejemplo.es` sigue en `tests/integration/test_api_postgres.py` y en los docstrings de `admin_cli.py` y `email_address.py`; pasarlo a un dominio reservado (S3-06).
- `create_courtesy_account.py` (de `kapataz-admin`) sigue fuera de `use_cases/admin/`; si se mueve, queda bajo el contrato que impide que la API lo importe (S3-09).
- Dominio: exponer `dni_letter` y `cif_control_digit` para que el generador no copie el algoritmo (M-1 del Bloque 3).
- `seed_demo` comprueba el rol con `current_user`: un superusuario con `SET ROLE kapataz_app` pasa la comprobación. Aceptable para una herramienta de operador; anotarlo en su docstring.
- SQLSTATE `KZF14` (migración 0004) rompe la regla de que `KZFnn` sigue a `RN-F-nn`: anotarlo donde se documentan los códigos.
- `zoneinfo` en Windows depende de `tzdata`, que solo llega como dependencia de desarrollo; valorar declararlo como dependencia de la app.
- `backend/src/kapataz/static/` tiene restos del build del frontend (está en `.gitignore`; vaciarlo a mano).
- Texto del frontend: `frontend/src/i18n/es-ES.ts` dice «El registro está cerrado hasta el lanzamiento»; revisarlo con RN-13.
- npm: 14 vulnerabilidades moderadas en herramientas de desarrollo (`minimatch` y `glob`), sin arreglo compatible. Revisar si ya lo hay.
- **Tesseract fijado (fase 3b del Bloque 4, `plataforma-entrega`, 24/11/2026):**
  - si Debian retira `tesseract-ocr 5.5.0-1+b1` o `tesseract-ocr-spa 1:4.1.0-2`, el build falla. Propuesta: recurrir a `snapshot.debian.org` solo para esos paquetes y un aviso periódico (workflow programado o Renovate) que abra un PR con versión y huella nuevas;
  - el CI hace el OCR con Tesseract 5.3.4 de Ubuntu y la imagen con 5.5.0 de Debian (el modelo es el mismo). Propuesta: ejecutar las pruebas de OCR dentro de la imagen en el job `imagen`.
- `tests/unit/domain/extraction_truth.py` repite la conversión de `tools/demo_history.extraction_from_truth`; que delegue en ella (fase 3b del Bloque 4).
- Una petición de IA con la ruta sin configurar deja en `ai_usage` una fila `failed` con 0 tokens; comprobar la configuración antes de reservar (fase 3b del Bloque 4).
- Segunda revisión de seguridad del Bloque 2, menores: `search_path` podría ser `pg_catalog, pg_temp`; `.semgrep/` y `.github/` sin CODEOWNERS; la regla de Semgrep no detecta `float` implícito (división entre enteros).

## Bloque 6 (agente y chat)

- `LlmPort` del chat aún no exige `SanitizedPrompt` (ADR-030). La ingesta ya usa `StructuredLlmPort`, que sí lo exige.
- RF-CO-01: las herramientas del agente.
- ADR-028 (registro de uso y límite mensual por cuenta hechos en el Bloque 4, con valores provisionales): unidad y valores definitivos, ponderar el caché por su precio, límite de cortesía y de demostración (que el espacio comparta el de su cuenta padre), tope global con una función `SECURITY DEFINER` (RLS impide sumar entre cuentas), RN-12 (sin IA en solo lectura) y aviso con el consumo. El límite pasa de la variable `AI_MONTHLY_TOKEN_LIMIT` a `platform_settings` en el Bloque 10.
- Trampas del Bloque 3 para el chat:
  - en otro idioma, con trucos Unicode (anchura cero, bidi), en un presupuesto o en un «otro» (S3-04);
  - un concepto aprobado con instrucción que vuelve por una herramienta y debe seguir delimitado como dato (S3-03);
  - S3-R-09 (bajo): los filtros de destinos de las trampas no cubren números cortos (112, 016, 11818), paréntesis, barras o espacios duros entre cifras, cifras pegadas a letras, `34…` sin `+`, dominios sin esquema, `\` en las URL ni IBAN compactos o de otros países. Las trampas actuales no usan ninguna.

## Bloques 7 y 8 (presupuestos y facturación)

- No hay contador de presupuestos, y los cargados por `seed_demo` ocupan `P-2026-00NN`; el caso de uso que cree presupuestos chocaría con ellos (M-5 del Bloque 3).
- Conectar `IssueInvoice` a `bootstrap` con `SystemInfo` configurable (NIF de KodigoLab y número de instalación).
- Actualizar el estado del presupuesto al emitir.
- Traducir en la API los SQLSTATE de la migración 0003: `KZF00` (TRUNCATE), `KZF01` (numeración), `KZF02` (emitida inmutable), `KZF03` (rectificada no emitida), `KZF04` (fecha del contador que retrocede), `KZF07` (cadena) y `KZF12` (fase anterior no emitida).
- Una sola emisión por transacción: el trigger diferido exige `contador = número`. Si un caso de uso emite dos facturas de la misma serie juntas (reparto 10 %/21 % de RN-F-13), habrá que pasar a `last_number >= number` (igual de seguro, porque el contador ya liga cada número a su factura); requiere aprobación.
- Decidir si `payments.invoice_id` solo admite facturas emitidas (¿se cobra un anticipo antes de emitir?) y cómo se corrige un cobro mal apuntado (hoy `payments` no admite UPDATE ni DELETE).
- RF-FA-08: la emisión aún no escribe en `audit_events`.
- Lectura de lo emitido: los objetos de valor se siguen validando al leer (`TaxRate`, longitudes de líneas, partes, número y `SystemInfo`, dígito de control del NIF; `BillingRecord` se reconstruye con su constructor); endurecerlos rompería la lectura. Si cambia el cálculo de importes (ADR-009), las emitidas dejarán de cargarse: antes hará falta un ADR que haga de los importes guardados la fuente de verdad. Un borrador que incumpla una regla endurecida no se puede abrir: leerlo e informar de qué incumple. Revisar si `quote_repository.py` tiene el mismo patrón con las versiones enviadas.
- S2-05: se puede construir a mano una `Invoice` «emitida» sin pasar por `issue`.
- RN-F-04 entre años: con SQL directo se puede abrir el contador de un año anterior con una fecha anterior a la última emitida de la serie, o emitir con fecha futura (el dominio sí lo impide); exigir en `series_counters_advance` el máximo de la serie en todos los años y un margen sobre `current_date`.
- La base de datos no comprueba que el tipo de IVA encaje con el destinatario ni que la copia coincida con la versión del presupuesto (consultar al asesor antes de fijar la regla); `quote_versions` no tiene el CHECK de la vivienda.
- Una rectificativa sin presupuesto toma el destinatario de quien la crea; atarla al de la factura rectificada.
- Vivienda alquilada en `recipient_type`, según el RDL 29/2026 (depende del asesor).
- Espacio de demostración (RN-13): los triggers impiden borrar sus facturas emitidas; la función de mantenimiento necesitará una excepción controlada.

## Bloque del botón «Cargar datos de ejemplo» (RF-CF-04)

- `gen_synthetic` exporta el contenido de la demo a un JSON empaquetado con la app y un adaptador lo carga sin Faker (Borja, 20/11/2026).
- El endpoint.
- La entrada de la sesión en el espacio: deriva siempre el id de la sesión, comprueba `parent_tenant_id` y nunca acepta un id del cliente (S3-09).
- La función de vaciado: borra todo lo ligado al id (ficheros, `audit_events`, cola); `professional.tenant_id` no tiene `ON DELETE CASCADE`.
- `seed_demo` lanzado en el host guarda los PDF del histórico en el `UPLOADS_DIR` del host, no en el volumen `kapataz-uploads`; para que la app los vea hay que ejecutarlo en `kapataz-tools` con `samples/` y `evals/` montados en solo lectura (`plataforma-entrega`).
- Cuentas de cortesía: hoy se crean como cuenta normal; el paso al espacio de demostración (RN-13, RF-CF-04) llega con `tenants.kind` en uso.

## Bloque 10 (cuenta, pagos, PWA y operación)

- **F-03** (Borja, 23/11/2026): el registro enumera cuentas por el tiempo de respuesta, porque el SMTP es síncrono y solo se envía si el email es nuevo; con el registro cerrado, el 403 revela la lista de emails habilitados. Con la cola de procrastinate ya se puede enviar el email desde ella.
- Límite de intentos de login y bloqueo creciente (ADR-025).
- Service worker de la PWA (volver a añadir `vite-plugin-pwa` sin cachear `/api`).
- Copias fuera del servidor, archivado de WAL y copia de `kapataz-uploads`.
- Alerta de cola atascada (ADR-026), con el resto de la monitorización; umbral por fijar (Borja, 24/11/2026). Hasta entonces, el worker lo vigila solo el healthcheck de Compose.
- RNF-10: contrastes automáticos.
- Consumo de IA visible para el usuario: cuántos tokens lleva gastados y cuándo se renueva el límite mensual (P4 de `docs/05-diseno-importacion.md` §11; Borja, 25/11/2026). Hasta entonces, el aviso del límite solo sale cuando falla el primer documento.

## Mejoras de la importación, sin bloque asignado (Borja, 25/11/2026)

Propuestas de `docs/05-diseno-importacion.md` §11 que no entran en el Bloque 4:

- **P3:** reintentar varios documentos a la vez, o reintentar solo los que fallaron por el límite de IA cuando este se renueve. Hoy se reintenta de uno en uno.
- **P6:** número de documentos por estado en los filtros del listado.
- **P7:** ver la extracción original junto a la corregida. No hace falta mientras nadie lo pida.

## Bloque 12 (despliegue y VERI*FACTU)

### Despliegue en el VPS (respuestas del administrador del 12/11/2026, recogidas en ADR-014)

- Respondido: el proxy es el nginx de KronoQR; la red compartida es `kronoqr-app` (172.18.0.0/16 de confianza); los secretos van en `/opt/kapataz/.env`; `kapataz.kodigolab.es` es producción y no habrá staging (Borja, 12/11/2026); volúmenes `kapataz-db-data` y `kapataz-uploads`; despliegue manual por imagen etiquetada y vuelta atrás a la etiqueta anterior.
- Al desplegar la primera versión, el administrador añade al nginx el bloque de `kapataz.kodigolab.es`, apuntando a `kapataz:8000`, con redirección a HTTPS, cabeceras `X-Forwarded-*`, `proxy_buffering off` y tiempos de espera de 300 s para el SSE, y `client_max_body_size 50m`.
- Requisitos del servidor (`docs/operacion/despliegue.md`): Docker con Compose v2 2.24 o posterior, git, age y un usuario de despliegue en el grupo `docker`; `.env` con permisos 600; la clave pública de age en `.deploy/backup-recipients.txt`; confirmar la subred real de `kronoqr-app`.
- Corregido en su propuesta: la clave es `ANTHROPIC_API_KEY`, no `OPENAI_API_KEY`; hasta la 1.0.0 las imágenes se etiquetan por commit (ADR-032); solo el servicio `kapataz` entra en `kronoqr-app` y la base de datos queda en una red interna.
- Pedir al administrador que la base de datos de KronoQR no esté en `kronoqr-app`, y anotarlo en ADR-014.
- Confiar en toda la subred de `kronoqr-app` permite que cualquier contenedor de KronoQR falsee `X-Forwarded-For` y `X-Forwarded-Proto` (riesgo aceptado en ADR-014 y T-69). Si se quiere cerrar, fijar la IP del nginx. En local, nginx ve siempre la puerta de enlace de Docker Desktop, así que la IP real del cliente solo se prueba en producción.
- `tests/e2e_api/test_transporte.py` contra producción, tras el primer despliegue.

### Integridad fiscal y AEAT

- S2-06: `billing_records` no comprueba que sus columnas coinciden con el contenido de la huella; la base de datos tampoco comprueba la huella ni la fecha real de emisión, así que un rol de app comprometido aún puede montar por SQL una emisión coherente con datos falsos (ya sin huecos, duplicados, retrocesos ni bifurcaciones).
- S2-10: la vuelta atrás de la migración 0003 borraría facturas (DROP de las tablas fiscales); bloquearla con datos fiscales, con una vía de escape para las pruebas.
- Contraste con los esquemas de la AEAT de las interpretaciones provisionales del Bloque 2 (`billing_record.py`): con inversión del sujeto pasivo (S2), `TipoImpositivo` y `CuotaRepercutida` van a `0.00`; `RechazoPrevio` se trata como S/N (la AEAT admite también X) y `SinRegistroPrevio` siempre es N; `FechaHoraHusoGenRegistro` se genera en UTC (`+00:00`).
- Envío a la AEAT fuera de la transacción de emisión.
- Que el espacio de demostración y las facturas anteriores a la 1.0.0 nunca lleguen a la AEAT de producción (P-07).
- Protección de las autorizaciones con copia del DNI (P-08).

## Antes de la 1.0.0

- Segmento 4 de la numeración de teléfonos sintéticos: contrastar con las atribuciones vigentes de la CNMC que sigue sin atribuir (`tools/synthetic/people.py`, ADR-020, decisión 8).
- DNI sintéticos: no hay rango reservado y casi todos los números están expedidos. Documentar el riesgo residual en docs/03 y consultarlo con el abogado. Sube la prioridad de P-07.

## En el bloque al que afecte cada una

- 19 propuestas de seguridad abiertas (`docs/03-modelo-amenazas.md` §8; P-14 ya resuelta).
- Umbrales de evaluación sin fijar (`docs/04-evaluacion-ia.md`).
- 13 preguntas de diseño abiertas (`docs/02-arquitectura.md`, §Diseño).

## Excepción aprobada: prueba del Bloque 1 con un móvil real

- Iniciar sesión en `https://<IP>:8443` desde un móvil real y comprobar que el chat responde con `FakeLlm` (`sh deploy/local-up.sh --https <IP>`; guía en `docs/operacion/https-local.md`). Anotar móvil, navegador y resultado, y marcar la casilla de mkcert del Bloque 1 en el plan maestro.
- En el portátil funciona (`https://192.168.4.37:8443`); desde el móvil no abre. El cortafuegos activo es el de Bitdefender, que sustituye al de Windows, y la regla para `com.docker.backend.exe` con el puerto 8443 no bastó.
- Por revisar: tipo de red de la Ethernet en Bitdefender (Hogar/Oficina) y modo oculto; que el móvil esté en `192.168.4.0/22` y no en una red de invitados; el error exacto del móvil; probar con el cortafuegos desactivado un momento. El portátil también tiene la Wi-Fi conectada (`192.168.4.33`).

## Terceros: asesores, abogado y proveedores

Detalle de los pendientes legales del plan maestro, §1.5. No bloquean ningún bloque ni la 1.0.0. Mientras quede alguno abierto, el registro sigue cerrado, ninguna factura es real y solo se usan datos sintéticos (RN-13).

- **Asesor fiscal** (Bloques 8 y 12): reglas de IVA de la facturación por fases (ADR-033), aplazamiento de VERI*FACTU para el productor, importe total del registro y validación final.
  - Interpretaciones provisionales del Bloque 2 (aisladas en `domain/billing`; aprobadas por Borja el 18/11/2026 a la espera del asesor):
    - base del 40 % de material: solo las líneas de la obra, sin lo que va fuera de ella ni las restas de fases (`works_vat.material_share`);
    - si las fases que hay que rectificar van a tipos de IVA distintos, una rectificativa por tipo (`phases.plan_final_phase`); el plan habla de «una rectificativa»;
    - sin decidir: anticipo y certificaciones al 21 % y final al 10 %; hoy el dominio no lo resuelve, decide quien llama;
    - anticipo cobrado con retención de IRPF: el importe cobrado se trata como el total con IVA (`calculation.totals_from_gross`).
  - Reglas provisionales del generador sintético (`backend/tools/synthetic/fiscal.py`): inversión del sujeto pasivo solo en obras para constructoras y promotoras; 1 % de IRPF del albañil en estimación objetiva a empresas; retención de garantía del 5 % en cada certificación; lo que va fuera de la obra, al 21 % en la misma factura.
  - Fecha de expedición en Europe/Madrid (`issue_invoice.FISCAL_TIMEZONE`, ADR-012): en Canarias solo cambiaría la fecha entre las 23:00 y las 00:00 de allí.
  - S2-07 (que las rectificativas vayan obligatoriamente en su propia serie) y S2-08 (cambio de NIF del profesional con facturas emitidas).
  - Numeración del histórico importado (`F-2025-…`) frente a la serie que emite la app en el mismo espacio de demostración (S3-12).
- **Abogado** (Bloque 10, antes de producción): condiciones de uso, contrato de encargo, política de privacidad, aviso de IA y plazos de conservación. Comprobar también la lista oficial del Marco de Privacidad.
- **Proveedores de envío VERI*FACTU** (Bloque 12): elección del proveedor, contrato y autorización de cada cliente; declaración responsable firmada.
- **Anthropic** (antes de usar datos reales, ADR-029): retención cero, canal de aviso de subencargados e información para la evaluación de la transferencia. Revisar a mano la lista de subencargados, que no se pudo leer automáticamente. Crear la cuenta de la API de Claude con el email de la empresa: no se puede cambiar después.
- **Stripe** (Bloque 10): pago real.
