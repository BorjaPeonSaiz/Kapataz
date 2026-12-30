# ADR-024 — Multitenencia con Row Level Security

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-11-17. Borja confirma `email_verifications` en la lista cerrada de tablas globales sin RLS.
- **Modificado:** 2026-11-20. Al cerrar el Bloque 3, Borja aprueba cómo se da de alta el espacio de demostración bajo RLS (migración 0004, ver «Espacio de demostración bajo RLS»).
- **Modificado:** 2026-11-21. Borja aprueba las correcciones de la segunda revisión de seguridad: la carga desde la API solo para la cuenta de la sesión (S3-R-03) y la revisión de las filas existentes antes de la migración 0004 (S3-R-05).
- **Modificado:** 2026-12-16. Entrada en la demostración (D1 de la propuesta 02 y E1 y E2 de `docs/08` §17, aprobadas por Borja; migración 0021). Ver «Entrar en la demostración». Sigue aceptado.
- **Modificado:** 2026-12-23. Rol propio del worker de la voz, `kapataz_voice` (S9-01 de la revisión de seguridad del Bloque 9; migración 0027), con su riesgo residual. Ver «Precisiones del Bloque 9: el rol del worker de la voz». Sigue aceptado.
- **Modificado:** 2026-12-25. Los nombres de las pruebas citadas pasan a ser los reales. La decisión no cambia.
- **Modificado:** 2026-12-27. Siete tablas globales más en la lista cerrada, la función de borrado también para una cuenta con el plazo vencido y el rol `kapataz_operator` (K16 y K28 de `docs/11` §14, aprobadas por Borja). Se programa en el Bloque 10. Sigue aceptado.
- **Modificado:** 2026-12-30. Bloque 10, fase 9: la carga desde la app y la marca de carga a medias (migración 0039). Ver «Precisiones de la fase 9 del Bloque 10». Sigue aceptado.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RN-10, RNF-13, RF-AC-05, RF-CF-04, RN-13, RF-SA-05

## Contexto

Kapataz es un servicio multiusuario: muchos autónomos comparten servidor y base de datos. Que una cuenta vea facturas, clientes o NIF de otra es el riesgo principal del producto (OWASP A01, LLM02, LLM08).

RN-10 prohíbe que una consulta, herramienta o tarea en segundo plano acceda a datos de otra cuenta. RNF-13 exige que el aislamiento se haga cumplir en la base de datos, además de en el código. El acceso a datos llega por muchos caminos: endpoints, herramientas del agente, búsqueda híbrida, tareas del worker y exportaciones. Un filtro olvidado en uno solo basta para una fuga.

La v1 tiene un usuario por cuenta, pero el modelo separa `tenant_id` y `user_id` para admitir equipos más adelante (§1.4).

## Opciones consideradas

1. **Una base de datos por cuenta.**
   - Ventajas: aislamiento fuerte y borrado sencillo.
   - Inconvenientes: migraciones, copias y conexiones multiplicadas por cuenta; inviable de operar para una persona en un VPS.
2. **Un esquema de PostgreSQL por cuenta.**
   - Ventajas: aislamiento razonable en una sola base.
   - Inconvenientes: migraciones por esquema, catálogo que crece con cada cuenta, y búsqueda y agregados de plataforma más complejos.
3. **Base compartida con `tenant_id` filtrado solo en el código.**
   - Ventajas: sencilla y habitual.
   - Inconvenientes: un `WHERE` olvidado expone datos; incumple RNF-13.
4. **Base compartida con `tenant_id` en toda tabla de negocio y políticas RLS.**
   - Ventajas: el aislamiento lo garantiza PostgreSQL aunque el código falle; una sola migración y una sola copia.
   - Inconvenientes: hay que fijar la cuenta en cada transacción y probar que nunca se arrastra; las políticas añaden algo de coste a las consultas.

## Decisión

Se elige la opción 4.

- Toda tabla de negocio lleva `tenant_id` y una política RLS que filtra por la cuenta fijada.
- La aplicación se conecta con un rol sin `BYPASSRLS` y que no es propietario de las tablas. Las migraciones usan otro rol.
- La cuenta se fija en cada transacción, con alcance de transacción, para que una conexión reutilizada del pool no arrastre la cuenta anterior.
- Sin cuenta fijada, una consulta no devuelve filas.
- El código también filtra por cuenta: RLS es la segunda barrera, no la única.
- Las tareas del worker llevan su `tenant_id` y fijan la cuenta igual que una petición (ADR-026).
- `chunks` tiene RLS: la búsqueda híbrida no puede devolver fragmentos de otra cuenta. Ninguna caché ni el prompt caching mezclan cuentas.
- Un identificador de otra cuenta responde 404, nunca 403.
- El espacio de demostración es un tipo de cuenta: `tenants.kind` vale `demo` y `parent_tenant_id` guarda la cuenta a la que pertenece. Su borrado lo hace una función de mantenimiento que borra la cuenta entera, y solo si es de ese tipo o si su plazo de borrado ha vencido (ADR-039). Cómo se da de alta sin abrir RLS, en «Espacio de demostración bajo RLS».
- **Tablas globales sin RLS, en una lista cerrada.** Algunas tablas se leen antes de saber de qué cuenta se trata: al iniciar sesión, al validar la cookie o al recibir un webhook de Stripe. Esas tablas no llevan RLS: `users`, `sessions`, `email_verifications`, `subscriptions`, `payment_events` y las de plataforma (`platform_settings`, `platform_admins`, `platform_audit_events`). Desde el Bloque 10, también `auth_throttles`, `password_resets`, `login_challenges`, `account_deletions`, `account_file_purges`, `platform_sessions` y `platform_allowed_emails`. Solo las consulta un repositorio de cuentas acotado.
- Las tablas de plataforma no son de una cuenta y solo las escribe el superadministrador (ADR-031), que no lee datos de negocio (RF-SA-05).
- **Agregados del superadministrador** (como el coste por cuenta): salen de funciones `SECURITY DEFINER` que solo devuelven metadatos y agregados (RF-SA-05). Así el rol de la aplicación no necesita `BYPASSRLS`.

## Consecuencias

- **Positivas:**
  - Una consulta mal escrita no cruza datos entre cuentas.
  - Una sola base que migrar, copiar y restaurar (ADR-004).
  - Preparado para varios usuarios por cuenta sin cambiar el modelo.
- **Negativas y mitigación:**
  - Coste de rendimiento de las políticas. Se mitiga con índices que empiezan por `tenant_id` y se mide con `EXPLAIN`.
  - Riesgo de fijar mal la cuenta en el pool. Se mitiga con alcance de transacción y una prueba específica.
  - Los agregados de plataforma (coste por cuenta) necesitan otro camino de lectura. Se resuelve con funciones `SECURITY DEFINER` que solo devuelven metadatos y agregados, sin dar al superadministrador acceso a datos de negocio (ADR-031).
  - Las tablas globales quedan fuera de RLS. Se mitiga con una lista cerrada, un único repositorio de cuentas que las consulta y una prueba que falla si aparece otra tabla sin RLS.
- **Qué haría reconsiderarla:** clientes que exijan aislamiento físico por contrato, o un volumen que obligue a repartir cuentas entre varias bases.

## Verificación

- `test_a01_rls_sin_cuenta_sin_filas`: con el rol de la aplicación, una consulta sin cuenta fijada no devuelve filas (`@pytest.mark.req("RNF-13")`, `owasp("A01")`).
- Prueba de que toda tabla de negocio tiene `tenant_id` y política RLS: recorre el catálogo de PostgreSQL y falla si aparece una tabla sin RLS que no esté en la lista cerrada de tablas globales (`req("RNF-13")`).
- Prueba de que el rol de la aplicación no tiene `BYPASSRLS` ni es propietario de las tablas.
- Prueba del pool: una conexión reutilizada no conserva la cuenta anterior.
- `test_a01_idor_todas_las_rutas`: recorre `openapi.json`, llama a cada ruta con un identificador de otra cuenta y espera 404; con su dueña, los mismos identificadores existen. Sin sesión, toda ruta que no sea pública responde 401 (`req("RN-10")`). Con PostgreSQL y RLS, `test_a01_idor_con_postgres`.
- `test_la_busqueda_de_una_cuenta_no_devuelve_documentos_de_otra` (`tests/integration/search/test_aislamiento_busqueda.py`) y escenario «Aislamiento entre cuentas».
- Prueba del worker: cada tarea corre en el contexto de su cuenta.
- Espacio de demostración (migración 0004): `tests/integration/persistence/test_espacio_demo_sql.py` (alta desde la cuenta fijada; padre ajeno e inexistente con el mismo error; ni demo dentro de demo, ni dos espacios por cuenta, ni cambios de `id`, `kind` o `parent_tenant_id`, tampoco para el propietario; la app solo actualiza `name`), `tests/integration/test_migrations.py::test_la_0004_se_deshace_y_se_rehace` y el id derivado en `tests/unit/domain/test_accounts.py` (`req("RF-CF-04")`, `req("RN-10")`, `req("RNF-13")`).
- import-linter: `kapataz.api` no importa `kapataz.application.use_cases.admin` ni, directamente, `kapataz.application.use_cases.demo_space_loader` (`backend/pyproject.toml`, S3-R-03).
- Carga desde la sesión: `LoadDemoSpace` crea siempre el espacio de la cuenta del usuario, y las variantes por email y por id hacen lo mismo con el mismo núcleo (`tests/unit/application/test_load_demo_space.py` y, contra PostgreSQL, `tests/integration/persistence/test_seed_demo.py::test_desde_la_sesion_carga_el_espacio_de_la_cuenta_del_usuario`; `req("RF-CF-04")`, `req("RN-10")`).
- La 0004 no se aplica sobre filas que la incumplen, y su error no lleva ids (`tests/integration/test_migrations.py::test_la_0004_no_se_aplica_si_hay_filas_que_la_incumplen`, `req("RF-CF-04")`).

## Espacio de demostración bajo RLS

Añadido al cerrar el Bloque 3 (20/11/2026). Detalle en el docstring de `backend/alembic/versions/20261120_0004_espacio_de_demostracion.py`.

**Problema.** RLS solo deja ver la fila de `tenants` de la cuenta fijada. El espacio tiene otro id, así que desde su cuenta padre no se puede ni buscar ni insertar con `tenant_isolation`.

**Id derivado.** El id del espacio es `uuid5(espacio de nombres fijo, id de la cuenta)` (`demo_tenant_id` en `domain/accounts/model.py`): la cuenta padre lo calcula sin leer la fila. La base de datos no lo exige: UUIDv5 usa SHA-1, que PostgreSQL no trae de serie (solo `md5` y la familia SHA-2), y `pgcrypto` o `uuid-ossp` son extensiones que el despliegue no garantiza. Lo que sí exige es un espacio por cuenta, con el índice único `uq_tenants_parent_tenant_id`: si un fallo diera de alta un espacio con otro id, la cuenta no lo encontraría y tampoco podría crear el bueno.

**Migración 0004:**

- **Antes de nada, revisa las filas que ya hay** (S3-R-05). El trigger no revisa las existentes y el índice único fallaría con un `DETAIL` que lleva el id repetido. Por eso, antes de crear el índice y el trigger, bloquea `tenants` con `LOCK TABLE public.tenants IN SHARE ROW EXCLUSIVE MODE` hasta el final de la migración, para que nadie escriba entre la comprobación y el trigger. Un bloque `DO` cuenta los espacios sin cuenta padre, los que cuelgan de una cuenta que no es `standard` y las cuentas con más de un espacio. Si alguno no es cero, lanza `KZF14` con un mensaje que solo da los recuentos, sin ids ni nombres, y no cambia nada (`tests/integration/test_migrations.py::test_la_0004_no_se_aplica_si_hay_filas_que_la_incumplen`).
- **Política solo de `INSERT` `demo_space_from_parent`:** `WITH CHECK (kind = 'demo' AND parent_tenant_id = cuenta fijada)`. `tenant_isolation` no cambia: leer, actualizar y dar de alta una cuenta normal siguen exigiendo `id` igual a la cuenta fijada.
- **Trigger `tenants_check_hierarchy`** (`BEFORE INSERT OR UPDATE`, también para el propietario): al actualizar, `id`, `kind` y `parent_tenant_id` no cambian; al insertar un `demo`, la cuenta padre tiene que verse desde la transacción y ser `standard`. SQLSTATE `KZF14` (arquitectura §5.4).
- **`SECURITY INVOKER`, a propósito.** El trigger busca al padre con RLS aplicado: para la app, un padre ajeno y uno inexistente no se ven y dan el mismo error, así que no sirve de oráculo de existencia de otras cuentas. Como es `BEFORE`, falla antes que la clave foránea, que sí los distinguiría. Con `SECURITY DEFINER` vería todas las cuentas, y un espacio podría colgar de una cuenta ajena.
- **`kapataz_app` solo tiene `UPDATE (name)` en `tenants`**, no `UPDATE` de la tabla.

**Tres entradas, un núcleo** (S3-R-03). Las tres cargas comparten `demo_space_loader.load_demo_space`, que crea y llena el espacio de la cuenta que recibe, sea cual sea:

- **`LoadDemoSpace`**, la de la API (a través de `SetUpDemoSpace`, desde la fase 9 del Bloque 10): `execute(user: AuthenticatedUser, build)` toma la cuenta de `user.tenant_id` y nunca recibe un id.
- **Administración**, en `application/use_cases/admin/`: `LoadDemoSpaceForAccount` elige la cuenta por email (`tools/seed_demo.py --account`) y `LoadDemoSpaceForAccountId` por id (`--account-id`).

Dos contratos de import-linter impiden que la API elija la cuenta:

- `kapataz.api` no importa `admin/`;
- tampoco importa directamente `demo_space_loader` («La API carga el espacio de demostración solo de la cuenta de la sesión (S3-R-03)»). Lleva `allow_indirect_imports = true` a propósito, porque la API sí llega al núcleo a través de `LoadDemoSpace`.

Límite conocido: `AuthenticatedUser` es un dataclass que cualquiera puede construir con el `tenant_id` que quiera. El tipo no lo impide. Lo que protege es la convención de que la API solo lo obtiene de la sesión, con `session_user` y las dependencias que la usan (`api/dependencies.py`).

Desde S3-R-08 la vigila una prueba AST, `tests/security/test_api_aislamiento_estructural.py` (RN-10, A01). La prueba comprueba que:

- solo `AuthenticateSession` construye `AuthenticatedUser`, y nadie en `src/kapataz` lo copia cambiando `tenant_id`;
- nada en `api/` nombra el núcleo ni importa nombres privados o dinámicos de `kapataz`.

`load_demo_space.py` importa el núcleo con un alias privado y declara `__all__ = ["LoadDemoSpace"]`, porque import-linter no ve las reexportaciones. `test_a01_idor_todas_las_rutas` recorre las rutas del contrato, y la del botón, `POST /api/auth/space`, no recibe ningún id.

## Entrar en la demostración

Añadido en la fase 2.1 del Bloque 8 (16/12/2026). El comportamiento para el usuario está en `docs/08` §6.

- **El espacio es un dato de la sesión** (`sessions.in_demo`, E1), no de la petición. Solo lo cambia `PUT /api/auth/space`, que recibe `own` o `demo` y nunca un id. Cada inicio de sesión crea una sesión con `own`.
- **La cuenta de trabajo se deriva en cada petición** (S3-09). `AuthenticateSession` calcula `demo_tenant_id` con la cuenta del usuario, la fija, lee la fila de `tenants` y comprueba que es `demo` y que su padre es esa cuenta. Si no lo es, la sesión trabaja en la cuenta normal.
- **`AuthenticatedUser.tenant_id` es la cuenta de trabajo** y `demo_of`, la del usuario cuando está en la demostración. Los casos de uso siguen recibiendo solo `tenant_id`: no distinguen un espacio de otro.
- **`X-Kapataz-Space`:** cada escritura lleva el espacio que la pestaña cree tener; sin cabecera, `own`. `authenticate_request` solo lo compara: si no coincide, 409 `espacio-cambiado`. No elige la cuenta, así que falsificarla no da acceso a nada.
- **Lo que se paga es de la cuenta del usuario** (E2, RN-12): la suscripción (`PayingAccountSubscriptions`), el límite mensual de IA (`usage_group`, que ya los juntaba) y los huecos y el ritmo del chat y de las subidas (`paying_tenant_id`).
- **El usuario es de la cuenta padre.** `conversations.user_id` y `agent_runs.user_id` apuntan solo a `users`, y el trigger `check_user_of_account` (`KZA02`, ADR-035) exige que el usuario sea de la cuenta de la fila o de su cuenta padre. Antes, las claves compuestas `(tenant_id, user_id)` habrían hecho fallar el chat dentro de la demostración.
- **Emitir** (RN-13, ADR-012): con `REAL_INVOICING_ENABLED=false`, `IssueInvoice` solo emite si la fila de `tenants` es `demo`. Lo comprueba antes de bloquear el contador, así que un intento no gasta número.

**Verificación:** `tests/e2e_api/test_space_api.py` (entrar, salir, pestaña vieja, padre que cambia, suscripción), `tests/integration/test_api_demostracion.py` (un turno con propuesta confirmada dentro de la demostración, con RLS), `tests/integration/persistence/test_rls_facturacion.py::test_el_usuario_de_una_fila_es_de_la_cuenta_o_de_su_padre`, `tests/security/test_limites_del_chat.py` y `tests/unit/application/test_issue_invoice.py` (`req("RF-CF-04")`, `req("RN-10")`, `req("RN-12")`, `req("RN-13")`).

## Precisiones del Bloque 9: el rol del worker de la voz

Añadido en la fase 3a del Bloque 9 (23/12/2026), por S9-01 de la revisión de seguridad del bloque. Aprobado por Borja el 23/12/2026.

- **Un tercer rol, `kapataz_voice`**, para `kapataz-voz`: `LOGIN`, sin `BYPASSRLS`, sin propiedad de tablas y sin crear objetos, como `kapataz_app`. Lo crea `deploy/postgres-init/10-roles.sh`, que ahora se puede repetir sobre una base que ya tiene los roles, y `deploy.sh` y `local-up.sh` lo lanzan antes de migrar.
- **Con RLS no basta para un proceso que fija la cuenta él mismo.** El worker de la voz recibe la cuenta en la tarea y la fija; comprometido, podría fijar cualquiera. Por eso su rol no puede leer el texto de `transcriptions` (`SELECT` de columnas, sin `text`), no tiene ninguna otra tabla de `public` y, en `procrastinate`, no puede insertar tareas. La migración 0027 lo concede, columna a columna.
- **`kapataz-voz` usa su propia app de procrastinate**, sin periódicas (`build_voice_procrastinate_app`); el barrido del audio lo sigue encolando el worker general en la cola «transcripcion».
- **Riesgo residual** (revisión de cierre del Bloque 9, R9-B-05). Comprometido, `kapataz-voz` puede fijar cualquier cuenta y, con el `UPDATE` de columnas que necesita para guardar el resultado, escribir el texto y el estado de cualquier transcripción aún no entregada: el usuario recibiría en la caja del chat un texto que no ha dictado, que revisa antes de enviarlo (RF-VO-02). En `procrastinate`, sin RLS, puede tomar, terminar o borrar tareas de todas las colas, no solo de la suya; solo llevan identificadores, así que no saca datos, pero puede hacer que una ingesta o un indexado no se ejecuten. No se acota más sin RLS en las tablas de la cola. Lo que no puede: leer el texto, leer o tocar otra tabla de `public` ni encolar tareas.

**Verificación:** `tests/integration/speech/test_rol_de_la_voz.py`, `tests/integration/speech/test_prompt_inicial.py` (el worker real con `kapataz_voice`) y `deploy/check-compose-env.sh`, que exige la URL de `kapataz_voice` en `kapataz-voz`.

## Precisiones del Bloque 10: borrado de cuentas y rol del operador

Añadido en la fase 1 del Bloque 10 (27/12/2026). Aprobado por Borja el 27/12/2026.

- **Tablas globales nuevas:** las de acceso y plataforma se leen antes de conocer la cuenta. `account_deletions` y `account_file_purges` las usa el borrado, y la segunda sigue haciendo falta cuando la cuenta ya no existe. Cada una entra en la lista de la prueba de RLS en la fase que la crea (3, 4, 5 y 8).
- **Un cuarto rol, `kapataz_operator`**, para lo que `kapataz-admin` hace como «servidor»: solo `EXECUTE` sobre las funciones del operador, sin tablas, sin `BYPASSRLS` y en un servicio de un solo uso (ADR-039).

Hecho en la fase 5 (28/12/2026, migración 0036): el rol, `platform_sessions` y `platform_allowed_emails`. `tenants` lleva además una política restrictiva, `platform_only`, que solo afecta a `kapataz_app` al insertar: no puede crear una cuenta de cortesía ni con un límite de IA propio (ADR-031). Pruebas: `tests/integration/persistence/test_plataforma_sql.py` y `test_rls_facturacion.py`.

## Precisiones de la fase 9 del Bloque 10: cargar la demostración desde la app

Añadido el 30/12/2026.

- **`SetUpDemoSpace` es la entrada de la API.** Llama a `LoadDemoSpace`, emite después las facturas de ejemplo y, si algo falla, vacía el espacio. Toma la cuenta del `AuthenticatedUser`; la petición solo lleva el oficio.
- **El contrato de import-linter cubre también `demo_space_billing`**, que emite en la cuenta que recibe, sea cual sea.
- **Va en la misma petición, sin cola.** Tarda entre 2 y 3 segundos con unos 55 PDF (medido en local). Una tarea en el worker obligaría a guardar su progreso y a consultarlo, y no ahorraría nada al usuario, que espera igual.
- **Una demostración a medias no existe para el usuario.** La carga son varias transacciones, porque la base de datos solo admite una emisión en cada una. `tenants.demo_loading_since` (migración 0039) lleva la hora de la carga hasta que está entera; con ella puesta, `demo_available` es falso y `PUT /api/auth/space` responde 404. Quien termina o descarta una carga compara esa hora, así que una petición lenta no da por buena ni borra la de otra.
- **Si se para el servidor a medias**, la marca se da por abandonada a los 5 minutos y la siguiente carga vacía el espacio antes de empezar.
- **Límites:** una carga a la vez por cuenta, dos en total y cinco por usuario y minuto (T-85). Las dos primeras cuentas van en memoria: la app corre en un solo proceso.
- **Lo que emite la carga no sale nunca hacia la AEAT:** usa siempre `NullBillingRecordSubmission`, también cuando haya envío de verdad (S10-44). No cierra P-07, que incluye lo que emite el usuario dentro de la demostración.
- **Permisos:** `kapataz_app` gana `UPDATE (demo_loading_since)` en `tenants`, con la misma política que el nombre: solo la fila de la cuenta fijada. Un `CHECK` impide la marca en una cuenta que no sea `demo`.

**Verificación:** `tests/e2e_api/test_carga_de_la_demostracion_api.py`, `tests/integration/persistence/test_carga_de_la_demostracion_sql.py`, `tests/integration/test_migrations.py::test_la_0039_da_por_enteras_las_demostraciones_que_ya_hay_y_no_se_deshace_a_medias` y `frontend/e2e/demostracion.spec.ts`.
