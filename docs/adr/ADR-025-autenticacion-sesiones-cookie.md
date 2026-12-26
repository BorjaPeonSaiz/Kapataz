# ADR-025 — Autenticación propia con sesiones en cookie

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-16. La sesión guarda si trabaja en la demostración (`docs/08` §6, migración 0021). Sigue aceptado.
- **Modificado:** 2026-12-25. Los nombres de las pruebas citadas pasan a ser los reales. La decisión no cambia.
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

- `test_login_incorrecto_responde_siempre_igual`, `test_email_ya_registrado_responde_igual_y_no_crea_otra_cuenta`, `test_login_correcto_fija_cookie_de_sesion_con_sus_flags`, `test_verificacion_activa_la_cuenta_y_el_enlace_es_de_un_solo_uso`, `test_logout_revoca_la_sesion_en_el_servidor` y, con el límite de intentos del Bloque 10, `test_a07_bloqueo_creciente` (`@pytest.mark.req("RF-AC-02")` y los RF-AC que correspondan, `owasp("A07")`).
- `test_a04_password_argon2id` (`owasp("A04")`).
- Prueba de CSRF: una mutación sin el token CSRF se rechaza (`tests/e2e_api/test_csrf.py`), y el token de otra sesión o emitido sin sesión no sirve (`test_el_token_de_otra_sesion_no_sirve`, `test_el_token_sin_sesion_no_sirve_con_sesion`).
- Cookies: `test_csrf_entrega_cookie_host_legible_por_js`, `test_sin_cookie_secure_los_nombres_van_sin_prefijo` y `test_con_cookie_secure_no_se_leen_las_cookies_sin_prefijo`.
- Argon2: `tests/unit/infrastructure/test_argon2_concurrencia.py` y `test_sin_sitio_para_calcular_la_contrasena_responde_429_con_retry_after`.
- Enlace con contraseña: `test_secuestro_previo_la_cuenta_se_queda_con_la_contrasena_de_quien_verifica`.
- Pruebas de cuentas del plan de verificación: email ya usado, email sin verificar, enlace caducado, contraseña débil, cierre remoto, caducidad, recuperación y TOTP.
- Prueba de superadministración: sin TOTP no se entra (`req("RF-SA-01")`).
