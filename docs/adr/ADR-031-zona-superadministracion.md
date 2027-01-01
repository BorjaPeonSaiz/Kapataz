# ADR-031 — Zona de superadministración

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-28. El servidor, construido en la fase 5 del Bloque 10. Ver «Cómo queda en la fase 5».
- **Modificado:** 2026-12-27. Página y sesión propias de la zona (D7 de la propuesta 04, aprobada por Borja). Ver «Precisiones del Bloque 10».
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-SA-01, RF-SA-02, RF-SA-03, RF-SA-04, RF-SA-05, RF-SA-06, RF-SA-07, RF-SA-08, RN-13, RF-UC-01, RN-10

## Contexto

El dueño de la plataforma necesita gestionar lo que afecta a todas las cuentas: el modelo de Claude y su `effort` por ruta (ADR-005), los límites de consumo y el tope global (ADR-028), los plazos de gracia y de solo lectura (ADR-016), las suscripciones, las cuentas de cortesía y la apertura del registro (RN-13).

Esa capacidad es peligrosa. Si un cliente la obtiene, cambia el modelo para todos o se regala acceso. Si el superadministrador puede leer facturas y clientes de las cuentas, KodigoLab trata más datos de los necesarios como encargado (RF-SA-05). Y cada cambio afecta a todos, así que debe quedar registrado (RF-SA-06).

## Opciones consideradas

1. **Indicador `is_admin` en `User`, con pantallas de administración dentro de la app.**
   - Ventajas: sencillo de construir.
   - Inconvenientes: un fallo de autorización o una asignación masiva convierte a un cliente en administrador; mezcla el rol con las cuentas de negocio.
2. **Sin zona: cambios directos en la base de datos o por línea de comandos.**
   - Ventajas: no hay superficie de ataque web.
   - Inconvenientes: sin registro de cambios ni vista de costes; errores manuales; no hay TOTP.
3. **Zona propia con rol `PlatformAdmin` aparte, TOTP obligatorio, sin acceso a datos de negocio y con todos los cambios registrados.**
   - Ventajas: el rol no se obtiene desde la app; la zona no existe para un cliente; mínimo acceso a datos.
   - Inconvenientes: más código y una forma específica de leer agregados sin leer datos de negocio.
4. **Aplicación de administración separada, en otro dominio o solo por red privada.**
   - Ventajas: aislamiento máximo.
   - Inconvenientes: otro despliegue y otro frontend que mantener para un único usuario.

## Decisión

Se elige la opción 3.

- **Rol aparte:** `PlatformAdmin` no se obtiene por registro ni por la API. Solo se crea con acceso al servidor. Los superadministradores viven en su propia tabla, `platform_admins` (§4.5 del plan).
- **TOTP obligatorio** para entrar (ADR-025).
- **La zona no existe para un cliente:** cualquier ruta de la zona responde 404 a un cliente, con sesión o sin ella. Un cliente no tiene ningún ajuste de modelo.
- **Qué gestiona:**
  - modelo de Claude y `effort` por ruta para toda la plataforma (RF-SA-02), con aviso de cada Opus nuevo (ADR-005, 28/12/2026); un modelo no permitido se rechaza;
  - coste por cuenta, límite mensual por cuenta, tope global, plazos de gracia y de solo lectura (RF-SA-03);
  - suscripciones y cuentas de cortesía sin pago (RF-SA-04);
  - apertura y cierre del registro, y emails habilitados con el registro cerrado (RF-SA-07, RN-13);
  - dirección de correo de soporte que ven los clientes (RF-SA-08; Borja, 28/12/2026).
- **Sin datos de negocio:** la zona solo ve metadatos y agregados (RF-SA-05). Ninguna ruta devuelve facturas, clientes ni documentos de una cuenta. Los agregados, como el coste por cuenta, salen de funciones `SECURITY DEFINER` que solo devuelven metadatos y agregados. El rol de la aplicación sigue sin `BYPASSRLS` (ADR-024).
- **Todo cambio registrado** con fecha, autor, valor anterior y valor nuevo (RF-SA-06), en `platform_audit_events`.
- **`platform_settings`** solo la escribe el superadministrador. El modelo se lee siempre de ahí, nunca del código.
- Antes de cambiar de modelo en producción, se repite la Fase 4 del plan de verificación con el modelo nuevo.
- **Sin doble uso:** ni el superadministrador puede alterar, ocultar o borrar registros de facturación.

## Precisiones del Bloque 10 (fase 1, 27/12/2026)

Se programan en las fases 5 y 6. Lo que lleva una **K** no venía en la propuesta 04; Borja lo confirmó el 27/12/2026: `docs/11-diseno-cuenta-y-plataforma.md` §14.

- **Página aparte (D7):** `/plataforma` es otra entrada del build, con su propio JavaScript. El de los clientes no la nombra. La página de acceso carga para cualquiera que escriba la dirección, y eso precisa lo de «la zona no existe para un cliente»: lo que no existe para él es la API.
- **404 en toda la API de la zona** (`/api/platform/…`) sin una sesión de superadministración, también al fallar el acceso: la respuesta es la misma que la de una ruta que no existe. Una sesión de cliente no cuenta, aunque sea de la misma persona. Esas rutas van en un contrato OpenAPI aparte, para que no aparezcan en los tipos de la app (K8).
- **Sesión propia:** tabla y cookie distintas de las de los clientes, `SameSite=Strict`, 30 minutos sin uso y 8 horas como mucho (K8). Email, contraseña y código van juntos, y el fallo no dice cuál estaba mal. Con el límite de intentos de ADR-025.
- **Alta y recuperación solo en el servidor**, con `kapataz-admin`: crear un superadministrador, que no queda activo hasta comprobar un código, y darle otro segundo factor si lo pierde.
- **Un ajuste no se puede cambiar sin dejar rastro:** el rol de la aplicación no tiene permiso de escritura sobre `platform_settings`. Solo puede llamar a una función de la base de datos que valida el valor, lo cambia y escribe `platform_audit_events` a la vez (K8). La misma vía vale para el límite de IA de una cuenta, las cuentas de cortesía y los emails habilitados. `platform_audit_events` es solo de inserción, como `audit_events`, y no guarda emails (ADR-039).
- **El autor tampoco se puede inventar:** la función no lo recibe. Recibe el resumen del token de la sesión de plataforma y lo resuelve ella, si esa sesión sigue vigente. El rol de la aplicación no puede insertar en `platform_admins`. **Residuo:** es la aplicación quien crea las sesiones de plataforma, así que un atacante con control completo de ella podría fabricar una.
- **Los mismos cambios desde el servidor:** `kapataz-admin` fija el modelo, el `effort` y los límites con el mismo caso de uso. Queda registrado con autor «servidor» (K9), por una variante de la función que solo puede llamar el rol `kapataz_operator` (K28, ADR-039), no el de la aplicación. La campaña de evaluación de pago lo usa en su base de datos de medida.
- **Confirmación reforzada:** abrir el registro, cambiar el modelo, cambiar la dirección de soporte (Borja, 28/12/2026), subir un límite de IA, el de una cuenta o el de la plataforma (Borja, 29/12/2026), y crear una cuenta de cortesía (S10-53; Borja, 01/01/2027) piden otra vez el código (K22). Bajar un límite y habilitar un correo no lo piden. Si el cambio sube o no lo decide la función de la base de datos (migración 0037), no la app. **Residuo:** a una cuenta sin límite propio se le puede poner sin código uno igual o algo menor que el de la plataforma, y entonces no le afecta una bajada posterior de ese; la frena bajar el tope global, que vale para todas. **Residuo aceptado** (Borja, 01/01/2027): con una sesión robada se puede habilitar un correo sin código y registrar con él una cuenta que gaste IA. La frenan el límite de esa cuenta y el tope global, y el correo habilitado queda en «Cambios».
- **«Gestionar suscripciones» (RF-SA-04)** es ver su estado, volver a comprobarlo con Stripe y dar cuentas de cortesía. Cobros, devoluciones y cancelaciones a mano se hacen en el panel de Stripe (K20).
- **Qué metadatos ve:** email del suscriptor, tipo de cuenta, estado y fechas de la suscripción, porcentaje y coste de IA. No ve el nombre fiscal del profesional ni recuentos de facturas o de clientes.

### Cómo queda en la fase 5 (28/12/2026)

El servidor, sin pantallas; las tablas y las funciones, en `docs/02` §5.3 (migración 0036). No cambia nada de lo decidido; lo concreta:

- **La hora la pone la base de datos.** Cada función comprueba la vigencia de la sesión con su propio reloj. Aunque la app se equivocara, una sesión caducada no cambia ni lee nada.
- **Las consultas de la zona también piden la sesión**, no solo los cambios.
- **El código que confirma un cambio se gasta:** no sirve para otro ni para entrar. Un valor mal escrito se rechaza antes, para no gastarlo.
- **Cerrar el registro no pide el código.** Es lo que se hace con prisa si algo va mal. Abrirlo sí, y exige marcar que los pendientes legales están cerrados.
- **`kapataz-admin` corre en dos servicios:** `kapataz-tools`, con el rol de la app, para el mantenimiento y para ver los ajustes; y `kapataz-operator`, con `kapataz_operator`, para todo lo que cambia algo. El segundo no recibe el `.env`: solo su URL y `SECOND_FACTOR_KEY`.
- **Sin suscripciones todavía:** su estado y «Comprobar con Stripe» (RF-SA-04) llegan con los pagos (fases 10 y 11). La fase 5 da las cuentas de cortesía.
- **La sesión no puede durar más de 8 horas ni aunque la fabrique un atacante:** el inicio y la caducidad los pone la base de datos, y la app no tiene permiso para escribirlos. **Residuo:** fabricarla está al alcance de quien ejecute SQL con el rol `kapataz_app`, que también usan `kapataz-worker` y `kapataz-tools`, no solo la api.
- **Un código malo con la contraseña buena queda en el log** (`codigo_de_la_plataforma_rechazado`), al entrar y al confirmar un cambio. Hacia fuera es el mismo 404. El aviso por email llega en la fase 6.
- **Residuo:** el tiempo de respuesta distingue la ruta de acceso de una que no existe, porque calcula la contraseña. No dice nada que no diga ya la página de acceso, que carga para cualquiera (D7).
- **Residuo:** el límite de intentos por email de la zona permite a quien conozca el del superadministrador dejarle fuera un rato. Entrar por el servidor (`kapataz-admin`) no depende de él.

### Cómo queda en la fase 6 (01/01/2027)

Las pantallas. No cambia nada de lo decidido; lo concreta:

- **Otro build, no otra entrada del mismo** (`vite.plataforma.config.ts`): con uno solo, los trozos comunes y el service worker de los clientes habrían llevado la zona dentro. La única mención que queda es la de `sw.js`, que la nombra para dejarla fuera (`docs/11` §13.3). Una regla de eslint impide que la app importe nada de ella. Sus ficheros van en `assets/plataforma/`, sin manifiesto ni service worker, y la página se sirve con `X-Robots-Tag: noindex, nofollow`. Comparte con la app los componentes, no el cliente de la API ni los textos.
- **Aviso por email al superadministrador** cada cinco códigos fallados con la contraseña buena, al entrar o al confirmar un cambio (S10-39). Lleva un contador propio (migración 0040) y va por la cola.
- **La dirección de soporte es pública:** `GET /api/auth/support` la da sin sesión, porque quien no puede entrar la necesita (K6, RF-SA-08).
- **Residuo:** el quinto código fallado añade encolar el aviso, y esa respuesta tarda algo más. Solo lo puede medir quien ya tiene la contraseña buena.

## Consecuencias

- **Positivas:**
  - Un cliente no puede llegar a la zona ni saber que existe.
  - KodigoLab no ve datos de negocio de sus clientes.
  - Cada cambio de plataforma tiene autor, fecha y valores.
- **Negativas y mitigación:**
  - Si se pierde el segundo factor, no hay entrada desde la web. Se documenta un procedimiento de recuperación en el servidor en `docs/operacion/`.
  - Los agregados sin datos de negocio exigen funciones `SECURITY DEFINER` específicas. Se prueban para que no devuelvan columnas de negocio.
  - Un solo superadministrador es un punto único. Es aceptable para un proyecto de una persona.
- **Qué haría reconsiderarla:** varios administradores con permisos distintos, o soporte que necesite ver datos de un cliente con su consentimiento.

## Verificación

- Escenario «Zona de superadministración»: un cliente recibe 404 y no tiene ningún ajuste de modelo (`@pytest.mark.req("RF-SA-01")`).
- `test_a01_admin_404_para_clientes` (`owasp("A01")`) y prueba de que sin TOTP no se entra.
- Prueba de que ninguna ruta de la zona devuelve facturas, clientes ni documentos (`req("RF-SA-05")`).
- Prueba de que el cambio de modelo afecta a toda la plataforma, queda registrado y rechaza un modelo no permitido (`req("RF-SA-02")`, `req("RF-SA-06")`); `test_llm03_cambio_de_modelo_registrado`.
- Escenario «Registro cerrado con pendientes legales» (`req("RN-13")`, `req("RF-SA-07")`).
- Prueba de que el registro y la API no permiten obtener el rol `PlatformAdmin`.
- Prueba de que el JavaScript de la app no contiene ninguna ruta de la zona, y de que el rol de la aplicación no puede escribir `platform_settings` directamente (`req("RF-SA-01")`, `req("RF-SA-06")`).
- Revisión de arquitectura: ningún nombre de modelo fijado en el código.
