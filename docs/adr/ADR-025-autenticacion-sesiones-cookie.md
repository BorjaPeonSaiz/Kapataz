# ADR-025 — Autenticación propia con sesiones en cookie

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-16. La sesión guarda si trabaja en la demostración (`docs/08` §6, migración 0021). Sigue aceptado.
- **Modificado:** 2026-12-25. Los nombres de las pruebas citadas pasan a ser los reales. La decisión no cambia.
- **Modificado:** 2026-12-27. Límite de intentos, recuperación y segundo factor, en concreto (propuesta 04, aprobada por Borja). Ver «Precisiones del Bloque 10».
- **Modificado:** 2026-12-28. Límite de intentos, recuperación y verificación, construidos (fase 3 del Bloque 10). Ver «Precisiones de la fase 3». La decisión no cambia.
- **Modificado:** 2026-12-28. Aprobado por Borja: las pruebas del límite de intentos llevan RF-AC-01 y no RF-AC-02 (R10-28), y en la fase 4 el límite por email no contará en un dispositivo que ya entró bien (S10-32).
- **Modificado:** 2026-12-28. Sesiones abiertas, segundo factor y dispositivo conocido, construidos (fase 4 del Bloque 10). Ver «Precisiones de la fase 4». La decisión no cambia.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-AC-01, RF-AC-02, RF-AC-03, RF-AC-04, RF-SA-01, RN-13, RNF-12

## Contexto

Kapataz tiene registro abierto con email y contraseña (RF-AC-01), con la excepción del registro cerrado mientras queden pendientes legales (RN-13). El usuario abre sesión en el portátil y en el móvil, quiere ver esas sesiones y cerrarlas (RF-AC-02), recuperar la contraseña (RF-AC-03) y activar TOTP (RF-AC-04). El superadministrador tiene TOTP obligatorio (RF-SA-01).

La app y la API se sirven desde el mismo origen detrás del proxy del proveedor (ADR-013, ADR-014), así que no hace falta CORS. Lo que hay detrás de la sesión son datos fiscales y la capacidad de emitir facturas: una sesión robada es grave. La PWA corre en navegadores móviles, donde un token guardado en JavaScript queda expuesto a cualquier XSS.

## Opciones consideradas

1. **JWT en el navegador** (en `localStorage` o en memoria, enviado en cabecera).
   - Ventajas: sin estado en el servidor; habitual en SPA.
   - Inconvenientes: legible desde JavaScript, así que un XSS lo roba; revocar sesiones exige listas negras; RF-AC-02 pide verlas y cerrarlas.
2. **Proveedor de identidad externo** (servicio gestionado).
   - Ventajas: TOTP, recuperación y protección contra fuerza bruta resueltos.
   - Inconvenientes: otro proveedor que trata datos personales, con su transferencia y su contrato; coste por usuario; dependencia para algo que el stack resuelve bien.
3. **Autenticación propia con sesiones en servidor y cookie `HttpOnly`.**
   - Ventajas: el token no es accesible desde JavaScript; sesiones revocables y listables en `sessions`; encaja con el mismo origen.
   - Inconvenientes: hay que implementar bien la protección CSRF, la limitación de intentos, la recuperación y el TOTP.

## Decisión

Se elige la opción 3.

- Contraseñas con **Argon2id**.
- Sesión en el servidor (tabla `sessions`) con un identificador en una cookie `HttpOnly`, `Secure` y `SameSite`. Ningún token en el navegador.
- Las sesiones caducan, se pueden listar y cerrar desde cualquier dispositivo (RF-AC-02), y la sesión se renueva al iniciar sesión.
- Protección CSRF en todas las mutaciones.
- Límite de intentos con bloqueo creciente y mensajes que no revelan si un email existe.
- Verificación de email y recuperación de contraseña con enlaces de un solo uso y con caducidad, enviados por `EmailPort`.
- TOTP opcional para los clientes y obligatorio para el superadministrador (ADR-031).
- El Bloque 1 implementa registro con verificación, inicio y cierre de sesión. El Bloque 10 completa recuperación, sesiones abiertas, TOTP y cierre de cuenta.

### Cómo se concreta (PR de limpieza, 30/11/2026; decisiones de Borja de ese día)

- **Límite de Argon2 (F-04).** Cada cálculo reserva 64 MiB mientras dura. `Argon2PasswordHasher` hace como mucho 2 a la vez y deja 6 más esperando turno; del noveno en adelante responde 429 con `Retry-After` al momento, sin calcular nada y sin revelar si el email tiene cuenta. El límite es por proceso: con varios workers de uvicorn se multiplica (pendiente del Bloque 10).
- **CSRF ligado a la sesión (F-07).** Doble envío: la cookie CSRF y la cabecera `X-CSRF-Token` tienen que coincidir, y el token es `nonce.firma`, con la firma HMAC de la clave del servidor sobre el nonce y el resumen de la cookie de sesión que había al emitirlo. Quien consiga fijar cookies en el navegador no puede fabricar uno válido, y uno obtenido con su propia sesión no sirve con la de la víctima. Al iniciar o cerrar sesión se entrega otro token ligado a la nueva.
- **Cookies `__Host-` (F-08), solo con `COOKIE_SECURE=true`.** En producción la sesión y el CSRF van en `__Host-kapataz_session` y `__Host-kapataz_csrf`: el navegador solo las acepta con `Secure`, `Path=/` y sin `Domain`, así que un subdominio no puede sobrescribirlas. Con `COOKIE_SECURE=false` (la app por HTTP en la red local) el navegador rechazaría ese prefijo, y se usan `kapataz_session` y `kapataz_csrf`. Con `COOKIE_SECURE=true` no se leen las cookies sin prefijo.
- **Contraseña guardada en el enlace de verificación (F-02).** El registro guarda el hash de la contraseña en el propio enlace, y la cuenta se activa con la del enlace que se abre. Si alguien registró antes el email de otra persona, el dueño del email se registra de nuevo, recibe otro enlace y la cuenta se queda con su contraseña. Riesgo residual aceptado: quien se registre después con el mismo email recibe un enlace que activaría la cuenta con su contraseña; el email avisa de que, si no se reconoce el registro, no se abra el enlace. Los enlaces caducados conservan el hash hasta que se purguen (pendiente del Bloque 10).
- **Espacio de la sesión (Bloque 8, 16/12/2026).** `sessions.in_demo` dice si la sesión trabaja en la cuenta del usuario o en su demostración. Empieza siempre en la cuenta, es de cada sesión (otro dispositivo no cambia) y `PUT /api/auth/space` lo cambia con sesión y CSRF. Cómo sale de ahí la cuenta, en ADR-024, «Entrar en la demostración».

### Precisiones del Bloque 10 (fase 1, 27/12/2026)

Se programan en las fases 3 y 4. Lo que lleva una **K** no venía en la propuesta 04; Borja lo confirmó el 27/12/2026: `docs/11-diseno-cuenta-y-plataforma.md` §14.

**Límite de intentos** (K1, K2). Cuentan los fallos de contraseña, de segundo factor y de código de recuperación.

| Se cuenta por | Límite | Espera |
|---|---|---|
| Email e IP juntos | 5 fallos seguidos | 1, 2, 4, 8 y 15 minutos, que es el máximo |
| Email, desde cualquier IP | 20 fallos en una hora | 15 minutos |
| IP, con cualquier email | 30 fallos en 15 minutos | 15 minutos |
| Peticiones de recuperación o de registro, por IP | 10 por hora | Hasta que pase la hora |
| Peticiones de recuperación o de registro, por email | 3 por hora | No hay espera: responde lo de siempre y no envía otro email |

- Bloqueado, responde 429 `demasiados-intentos` con `Retry-After`, antes de calcular Argon2 (F-04). Igual exista o no el email.
- **Nadie puede dejar fuera a otro para siempre:** el bloqueo más fácil de provocar va ligado a la IP de quien falla, el máximo son 15 minutos y las sesiones ya abiertas siguen. Recuperar la contraseña pone a cero los contadores de ese email.
- Una entrada correcta pone a cero el contador de email e IP. No toca los otros dos. Con segundo factor, solo cuenta como correcta al acertar también el código: si no, quien sabe la contraseña tendría intentos sin fin.
- Los contadores van en la base de datos, con el email y la IP resumidos con HMAC, y se borran a las 24 horas. Así sobreviven a un reinicio y no guardan los emails de quien no tiene cuenta.

**Emails por la cola** (F-03). Verificación, recuperación y avisos los envía el worker. La tarea solo lleva el identificador de la petición (P-13): el token lo genera el worker al enviar, y la base de datos guarda su resumen. Si el envío de una petición se repite, vale el último enlace de esa petición. La petición se guarda y se encola exista o no el email, para que el tiempo tampoco lo diga; cuando no hay nada que enviar, se guarda sin el email ni la contraseña. Las usadas y las caducadas se borran a las 24 horas.

**Recuperar la contraseña** (RF-AC-03). Enlace de un solo uso, de una hora. Pedir otro **no** anula el anterior, para que nadie pueda invalidar el que otra persona acaba de recibir; usar uno anula todos. Al usarlo, `replace_password` cambia la contraseña y cierra todas las sesiones. No abre sesión ni desactiva el segundo factor (P-03). Cambiarla con la sesión abierta pide la actual, cierra las demás sesiones y renueva la de ese dispositivo. En los dos casos sale un email de aviso.

**Verificación** (F-02, F-03; K3, K4). La página pide la contraseña y la compara con la del registro que envió ese enlace, así que abrir por error el enlace de otro no activa la cuenta con su contraseña. Con el registro cerrado, la respuesta es la misma para cualquier email. Una tarea diaria borra los enlaces caducados con su resumen de contraseña.

**Segundo factor** (RF-AC-04, P-03), con `pyotp`:

- Códigos de 6 cifras cada 30 segundos, con un paso de margen a cada lado. Se guarda el último paso usado: un código no vale dos veces.
- El secreto se guarda cifrado, con una clave propia del servidor que no está en la base de datos ni en sus copias (K5). Se activa solo tras escribir la contraseña y un código correcto.
- 10 códigos de recuperación de un solo uso, que se enseñan una vez y se guardan resumidos.
- La contraseña correcta abre una sesión a medias, de 5 minutos, que no da acceso a ninguna ruta salvo la del código. Va en su propia tabla, `login_challenges`, y no en la de sesiones: ningún código que lea sesiones puede confundirla con una completa. Se anula a los 5 fallos y al cambiar la contraseña. Al acertar se crea la sesión de verdad, con otro identificador.
- Si se anula por fallos, sale un email: alguien conoce la contraseña y no tiene el código.
- Desactivarlo y pedir códigos nuevos exige la contraseña y un código. Sin móvil ni códigos, lo quita el operador con `kapataz-admin` tras comprobar quién es, y queda en `platform_audit_events` (K6).

**Sesiones abiertas** (RF-AC-02). Se guarda el nombre del navegador y del sistema, no la cabecera entera, ni la IP ni el lugar (K7).

### Precisiones de la fase 3 (28/12/2026)

- **La cuenta nace al verificar.** El registro solo guarda la petición, en `email_verifications`, con el email y el resumen de la contraseña. La cuenta y el usuario se crean al verificar, así que un registro ajeno no deja un usuario a medias (migración 0034).
- **El fallo se apunta antes de calcular Argon2** y se quita si la contraseña era buena o si no había sitio para calcularla. Así, varias peticiones a la vez no prueban más contraseñas de las que tocan.
- **También cuentan como fallo** la contraseña actual, al cambiarla, y la del registro, al verificar.
- **Las 3 peticiones por email se cuentan aparte** para el registro y para la recuperación. Si no, registrar tres veces un email ajeno, que no envía nada si ya tiene cuenta, dejaría a su dueño sin enlace de recuperación. Las 10 por IP son de las dos juntas.
- **Sin sitio para calcular Argon2, la petición de registro se devuelve**, como los fallos.
- **IPv6 se cuenta por red /64**, que es lo que suele tener una sola persona. La IP es la que da uvicorn según `FORWARDED_ALLOW_IPS`: el código no lee `X-Forwarded-For`.
- **Cambiar la contraseña anula los enlaces de recuperación pendientes.**
- **El bloqueo por email se puede mantener casi seguido** (S10-32). Los 20 fallos siguen en la ventana de una hora cuando acaban los 15 minutos, así que uno más vuelve a bloquear. Con unas pocas IP, alguien puede impedir entrar, y cambiar la contraseña, mientras dure su ataque. Las sesiones abiertas siguen. Se acepta hasta la fase 4: allí, el límite por email dejará de contar en un dispositivo que ya entró bien en esa cuenta, reconocido por una cookie firmada (aprobado por Borja, 28/12/2026). Los límites por email e IP y por IP siguen contando en él.
- **La limpieza pasa cada hora**, no cada día, para que las 24 horas lo sean de verdad.
- **El plazo de un enlace cuenta desde que se envía**, no desde que se pide.

### Precisiones de la fase 4 (28/12/2026)

- **El segundo factor va en columnas de `users`**, no en una tabla: el secreto cifrado, cuándo se activó, el último paso usado y los resúmenes de los códigos de recuperación (migración 0035). Las tablas globales nuevas siguen siendo las de K16.
- **El secreto se cifra con AES-GCM**, ligado al identificador del usuario: copiarlo a la fila de otro no sirve. La clave es `SECOND_FACTOR_KEY`, de 32 bytes o más y distinta de las demás. Es obligatoria en producción y se guarda también fuera del servidor (ADR-038). Los códigos de recuperación se resumen con HMAC y esa misma clave.
- **Los códigos llevan sus propios contadores**, con los límites de la tabla: 5 fallos seguidos por cuenta e IP y 20 en una hora por cuenta, además del de la IP. Acertar la contraseña, recuperarla o usar un dispositivo conocido no los ponen a cero ni los saltan. Por eso una entrada con la contraseña buena sí pone a cero el contador de contraseñas, aunque falte el código: con los contadores aparte, quien sabe la contraseña no gana intentos de código. Precisa la frase «con segundo factor, solo cuenta como correcta al acertar también el código».
- **Dispositivo conocido** (S10-32). Al completar una entrada, la cookie `__Host-kapataz_device` (90 días, `HttpOnly`) lo apunta. Va firmada con HMAC y ligada al email y a la contraseña, y no lleva ningún dato en claro. Al cambiar la contraseña dejan de valer todas, y el navegador desde el que se cambia recibe otra: así, quien supo la anterior no puede guardarse varias. En él, el límite por email no cuenta; en su lugar cuenta uno de ese dispositivo, con la misma regla. Los de IP, y de email e IP, siguen. Con la cookie robada solo se consiguen 20 intentos más por hora.
- **El aviso de códigos fallados sale cada 5 en un día**, sumando los de la entrada y los de Ajustes. Empezar otra entrada, acertar o ir despacio no lo evitan.
- **La sesión que había en ese navegador se cierra al completar la entrada**, no al acertar la contraseña.
- **Activarlo y pedir códigos nuevos.** Activarlo exige un código de la app, porque demuestra que está bien puesta. Quitarlo y pedir códigos nuevos admiten también uno de recuperación. Activarlo no cierra las demás sesiones. Los tres salen en un email: quien sepa la contraseña de una cuenta sin segundo factor podría activarlo con su móvil y dejar fuera a su dueña.
- **Un código que no vale responde 422**, no 401: la SPA trata el 401 como una sesión perdida.
- **Quitarlo desde el servidor** (K6): `kapataz-admin remove-second-factor` pide el email por la entrada estándar, para que no quede en el historial. Llama a la función `remove_second_factor`, que lo quita y escribe `platform_audit_events` a la vez, y sale un email. Esa tabla nace aquí, mínima y solo de inserción; la fase 5 le añade el autor. Desde esa fase la función es `operator_remove_second_factor` y solo la ejecuta `kapataz_operator`, en `kapataz-operator`.
- **`SECOND_FACTOR_KEY`** (S10-36): solo la reciben la api, que en producción no arranca sin ella, y `kapataz-operator`.
- **Las sesiones guardan el navegador y el sistema** de una lista cerrada. Lo que no está en ella sale como «Dispositivo desconocido».

## Consecuencias

- **Positivas:**
  - Un XSS no puede robar la sesión.
  - Cerrar una sesión robada es inmediato.
  - Ningún proveedor más que trate datos personales.
- **Negativas y mitigación:**
  - Implementar autenticación es delicado. Se mitiga usando librerías probadas para Argon2id y TOTP, sin criptografía casera, y con las pruebas A07 y A04.
  - Las cookies exigen CSRF. Se mitiga con protección en cada mutación y `SameSite`.
  - Una consulta a `sessions` por petición. Es una búsqueda por clave primaria.
- **Qué haría reconsiderarla:** una app nativa o clientes de terceros que necesiten tokens, o la necesidad de inicio de sesión federado (gestorías, equipos).

## Verificación

- `test_login_incorrecto_responde_siempre_igual`, `test_email_ya_registrado_responde_igual_y_no_crea_otra_cuenta`, `test_login_correcto_fija_cookie_de_sesion_con_sus_flags`, `test_verificacion_activa_la_cuenta_y_el_enlace_es_de_un_solo_uso`, `test_logout_revoca_la_sesion_en_el_servidor` y, con el límite de intentos del Bloque 10, `test_a07_bloqueo_creciente` (`@pytest.mark.req("RF-AC-01")` y los RF-AC que correspondan, `owasp("A07")`). RF-AC-02 queda para las sesiones: verlas y cerrarlas.
- `test_a04_password_argon2id` (`owasp("A04")`).
- Prueba de CSRF: una mutación sin el token CSRF se rechaza (`tests/e2e_api/test_csrf.py`), y el token de otra sesión o emitido sin sesión no sirve (`test_el_token_de_otra_sesion_no_sirve`, `test_el_token_sin_sesion_no_sirve_con_sesion`).
- Cookies: `test_csrf_entrega_cookie_host_legible_por_js`, `test_sin_cookie_secure_los_nombres_van_sin_prefijo` y `test_con_cookie_secure_no_se_leen_las_cookies_sin_prefijo`.
- Argon2: `tests/unit/infrastructure/test_argon2_concurrencia.py` y `test_sin_sitio_para_calcular_la_contrasena_responde_429_con_retry_after`.
- Enlace con contraseña: `test_secuestro_previo_la_cuenta_se_queda_con_la_contrasena_de_quien_verifica`.
- Pruebas de cuentas del plan de verificación: email ya usado, email sin verificar, enlace caducado, contraseña débil, cierre remoto, caducidad, recuperación y TOTP.
- Sesiones abiertas: `tests/e2e_api/test_sesiones_abiertas_api.py` (`req("RF-AC-02")`). Dispositivo conocido: `test_en_un_dispositivo_que_ya_entro_no_cuentan_los_fallos_de_otros`, `test_en_un_dispositivo_conocido_sus_fallos_cuentan_aparte` y `test_una_cookie_de_dispositivo_que_no_vale_no_salta_el_limite`.
- Prueba de superadministración: sin TOTP no se entra (`req("RF-SA-01")`).
- Segundo factor: la sesión a medias no abre ninguna ruta, un código no vale dos veces y recuperar la contraseña no lo desactiva (`req("RF-AC-04")`, `owasp("A07")`): `tests/e2e_api/test_segundo_factor_api.py`; con PostgreSQL y a la vez, `tests/integration/persistence/test_segundo_factor_sql.py`. `test_a07_nada_da_mas_intentos_de_codigo` recorre las formas de ganar intentos.
- Límite de intentos: `tests/e2e_api/test_limite_de_intentos_api.py`, con sus reglas en `tests/unit/domain/test_limite_de_intentos.py`. Fallar desde una IP no bloquea a quien entra desde otra hasta el límite por email, y la respuesta es igual con un email sin cuenta (`owasp("A07")`).
- Recuperar y cambiar la contraseña: `tests/e2e_api/test_contrasena_api.py`. A la vez y con PostgreSQL: `tests/integration/persistence/test_acceso_sql.py`.
- Emails con el worker de verdad: `tests/integration/test_emails_por_la_cola.py`.
