# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo.

## Estado y objetivo actual

- **Bloques 0 a 7 y PR de limpieza:** cerrados e integrados en `main`.
  - Bloque 5: PR #10 (`e9aae77`, 04/12/2026). Búsqueda híbrida; recall@5 de 0,793 con la búsqueda sola (ADR-007).
  - Bloque 6: PR #12 (`0bd455c`, 10/12/2026). Agente con consultas de lectura, seudonimización del chat y límites de uso.
  - Bloque 7: PR #15 (`a59c0ae`, 16/12/2026). Presupuestos, catálogo, propuesta de precios, PDF y compartir, propuesta del agente con el primer ejecutor de `PendingAction`, `audit_events` e indexado de los presupuestos enviados. ADR-023, 034 y 035 «Aceptado»; ADR-018, cerrado en su parte. Al cerrar: 4671 pruebas con PostgreSQL, 631 del frontend y cobertura de `domain/` del 99 %.
  - El detalle está en git, en los ADR, en `docs/07-diseno-presupuestos.md` y en Engram (`bloque-6/*`, `bloque-7/*`).
- **Excepciones aprobadas, abiertas** (en `docs/pendientes.md`):
  - Prueba del Bloque 1 con un móvil real, antes de la 1.0.0. Con ella, el menú de compartir del PDF del presupuesto, que solo se ha probado sustituido por uno de prueba.
  - Evaluaciones de pago: la fase 6 del Bloque 4 y la fase 3 del Bloque 6 (recall@5 ≥ 0,85 de extremo a extremo, coste medio por consulta, latencia, inyección con el modelo real), juntas en una campaña, antes de la 1.0.0 y con el presupuesto aprobado por Borja. Al prepararla, decidir el tope común y R6-03 a R6-05, e incluir `proponer_presupuesto`, que no se ha probado con Claude real.
  - Reindexado < 2 min en el servidor de referencia: Bloque 12.
- **Al desplegar el Bloque 7:** las cuentas con presupuestos enviados antes de la migración 0020 necesitan un `kapataz-admin reindex`.
- **`main`:** protegida desde el 17/11/2026: check `ci` obligatorio, rama al día, conversaciones resueltas, también para administradores y sin force push.
- **Demo de portafolio sin despliegue hasta el Bloque 12** (Borja, 17/11/2026; plan maestro §1.5, ADR-014): todo se construye y se prueba en local. La 1.0.0 es la demo que supera la Parte II, y publicarla no abre el registro mientras quede algún pendiente legal (RN-13).
- **README para reclutadores:** su tabla de estado se actualiza al cerrar cada bloque, en un PR de documentación aparte desde `main`.
- **Forma de trabajo (Borja, 15/12/2026; `CLAUDE.md` y plan maestro §6.3):** desarrolla el hilo principal; agentes solo para la revisión de seguridad y la de cierre, o para dos tareas grandes que no compartan ficheros; una fase por sesión, con `/clear` al cerrarla, y commit local al cerrar cada fase (`CLAUDE.md`). Medición: Engram `proceso/agentes-y-sesiones`.
- **Cierre documental del Bloque 7:** PR #16 integrada (`6ce74f8`, 16/12/2026).
- **Bloque 9b nuevo:** fotos de documentos y compras a proveedores. Borja aprobó la propuesta `docs/propuestas/01-fotos-y-compras.md` el 16/12/2026, con D1 a D8 como se recomendaban. Va después del 9; la especificación y los ADR cambian en su fase 1. No bloquea el Bloque 8. Integrado en el plan con la PR #17 (`163ceb3`), que también arregló el fallo de Trivy del CI de `main` (falló el 55; el 57, en verde).
- **Bloque 8, facturas, en curso** (rama `bloque-08-facturas`, sin push; un solo PR al final). Una línea por fase; el detalle está en git (también el de cada fase en el historial de este archivo), en `docs/08-diseno-facturas.md`, en los ADR y en Engram (`bloque-8/*`).
  - Fase 1 (16/12/2026): Borja aprobó `docs/propuestas/02-bloque-8-facturas.md`, D1 a D12, con la dependencia nueva `XlsxWriter`.
  - Fase 2.0 (16/12/2026): solo documentación. ADR-033 «Aceptado», ADR-037 nuevo y `docs/08` (CA-FA-01 a 54).
  - Fase 2.1 (16/12/2026): «Mis datos», ver y editar un cliente, entrar en la demostración e interruptor `REAL_INVOICING_ENABLED`. Migración 0021.
  - Fase 2.2 (16/12/2026): borradores, resumen de emisión y emisión por la API. Migración 0022. No se emite con una serie que choca con facturas importadas del año (`docs/08` §4).
  - Fase 2.3 (16/12/2026): facturar por fases, trabajos adicionales, garantía, control de lo facturado y «Dar la obra por facturada».
  - Fase 2.4 (16/12/2026): saldo común (ADR-037), cobros, devoluciones y anulaciones, rectificativas, listado y vencidas. Migración 0023.
  - Fase 2.5 (17/12/2026): PDF de la factura y del borrador, y libro de facturas en Excel o CSV.
  - Fase 2.6 (17/12/2026): primeras pantallas de facturas: listado, editor del borrador, emisión, ficha y PDF.
  - Fases 2.7a y 2.7b (17/12/2026): cobros, reclamación e historial en la ficha; exportación del libro; pantallas «Facturar» y «Corregir la factura».
  - Fases 2.8a a 2.8c (17/12/2026): indexado de las facturas (migración 0024) y enlaces del chat; `proponer_factura`, `proponer_rectificativa` y `proponer_cobro`, con sus tarjetas.
  - Fases 2.9a a 2.9c (17/12/2026): schemathesis y prueba de caos de ADR-018; `kapataz-admin verify-billing-chain` y confirmaciones a la vez; auditoría en navegador (`docs/08` §13.1).
  - Fase 3 (18/12/2026): revisión de seguridad, S8-01 a 06, ni críticos ni altos. S8-01 y S8-02, arreglados; el resto, en `docs/pendientes.md`.
  - Fase 4 (18/12/2026): revisión de cierre, R8-B-01 a 16 y R8-F-01 a 26, ningún bloqueante. La 4a (22/12/2026) arregló backend y docs (migración 0025) y la 4b (22/12/2026), la SPA. Lo aplazado, en `docs/pendientes.md`.
  - Documentación de cierre (22/12/2026), sin cambios de código: decisiones de Borja sobre lo que quedaba de la sección «Bloque 8» de `docs/pendientes.md`. La serie `R` frente a las importadas pasa al Bloque 12 y el presupuesto que sigue «facturado» tras rectificar, al 11; el IBAN actual en la reclamación y el céntimo del redondeo se aceptan (`docs/08` §17, E8 y E9); enviar sin «Mis datos» se impide (fase 4c). El resto, a su bloque.
  - Fase 4c (22/12/2026): un presupuesto no se envía sin «Mis datos» (basta el nombre). El 422 `faltan-datos-para-enviar` lleva el código nuevo `issuer`, que también da el resumen de envío; `has_issuer` desaparece de la API. En la SPA, el panel de lo que falta lleva a «Mis datos» y vuelve a la vista previa, y la hoja ya no avisa. `Quote.send` exige las partes. `docs/07` (§6.3, CA-PR-122) y `docs/08` (E10) al día. La sección «Bloque 8» de `docs/pendientes.md`, borrada.
  - Última verificación completa (fase 4c): 5200 pruebas del backend con PostgreSQL y 14 saltadas (la suite entera dio 3 fallos de la regla nueva en dos ficheros de integración; arreglados, esos dos ficheros se repitieron en verde), cobertura de `domain/` del 99 %, estáticas, trazabilidad y OpenAPI en verde; frontend con type-check, eslint, Prettier, 787 pruebas y build en verde.
  - Puesta a punto de Claude Code (22/12/2026), sin cambios en la aplicación: comandos de `CLAUDE.md` iguales a los del CI, commit local por fase en `CLAUDE.md`, skill `kapataz-verificar` (eslint sin avisos, Prettier con `--end-of-line auto` y Trivy sobre una copia de lo versionado), descripciones de los agentes, `.claude/settings.json` (permisos) y `.claude/rules/` (backend, frontend, IA y pruebas). El plan ya no copia los agentes ni `CLAUDE.md`. Detalle en Engram `proceso/puesta-a-punto-claude-code`.
  - Al abrir el PR, el CI dio dos fallos de seguridad que no se ven en local con la skill: Semgrep (falsos positivos de `text()` con constantes, con `nosemgrep`) y pip-audit (CVE-2026-137940 de Pillow, sin corrección; excepción aprobada por Borja y apuntada en `docs/pendientes.md`).
- **Al desplegar el Bloque 8:** `REAL_INVOICING_ENABLED` se queda en `false`; con `true`, la aplicación no arranca. Variables nuevas: `SYSTEM_PRODUCER_NAME`, `SYSTEM_PRODUCER_TAX_ID` (vacía, se usa un NIF ficticio) e `INSTALLATION_NUMBER`. Tras la migración 0024, un `kapataz-admin reindex` por cuenta para indexar las facturas ya emitidas.

## Siguiente acción

PR #18 del Bloque 8 abierta contra `main`, con el CI en verde (`11876e0`). Falta que Borja la integre. Después, desde `main`, el PR de documentación del README (tabla de estado), que lleva también este `HANDOFF.md` al día con el Bloque 8 integrado.

## Pendiente

Solo lo del bloque en curso. Lo de bloques futuros y lo que depende de terceros está en `docs/pendientes.md` (Borja, 24/11/2026). Lo nuevo que no sea de este bloque se apunta allí.

- Al empezar la próxima sesión, comprobar que se cargan `.claude/settings.json` (`/permissions`) y las reglas de `.claude/rules/` (`/memory`), que no se cargan en la sesión que los creó.

Además:

- CI, job `imagen`: el paso «Logs de Compose si algo falla» ya no falla si el job cae antes del arranque (en `main` desde `0bd455c`). Aún no se ha visto en una ejecución fallida con el arreglo; el fallo del 09/12/2026 fue en `deps-vue-i18n`, que no lo tenía.

## Trampas del entorno

Las de la verificación (vitest, Prettier, mypy, puertos, PostgreSQL de pruebas, gitleaks y Trivy) están solo en la skill `kapataz-verificar`, y la del reloj parado, en `.claude/rules/pruebas.md`.

- **Python en Windows:** `python` puede ser el del `.venv` del backend (si el terminal lo activa) y `python3`, un 3.14 de uv; no te fíes de ninguno. En `backend/`, todo va con `uv run …`; fuera, con `uv run --no-project --python 3.12 python …`.
- **Docker Desktop:** hay que arrancarlo a mano antes de las pruebas de integración o de `deploy/local-up.sh`.
- **HTTPS local:** entrar por `https://localhost:8443` deja HSTS fijado para `localhost` y rompe `http://localhost:8000`; se entra por la IP o por `127.0.0.1`. Mezclar órdenes de Compose a mano con `local-up.sh` recrea `kapataz-db` sin perder datos (la ruta del proyecto llega escrita de dos formas).
- **psycopg y el worker en Windows:** psycopg no funciona con el bucle de eventos por defecto de Windows. Las pruebas de la cola usan `SelectorEventLoop`; el worker solo corre en el contenedor Linux.
- **Logs de procrastinate:** escribe los argumentos de cada tarea. Hoy solo son identificadores y así debe seguir (nada de datos personales en logs).
- **Red `kronoqr-app` en el portátil:** existe y es la del entorno de desarrollo de KronoQR (`kronoqr-nginx`, `kronoqr-postgres`). Kapataz se une a ella en local igual que en el servidor. No hay que borrarla nunca.
- **Migración nueva con una restricción:** las pruebas bajan la base hasta `base` antes de cada una de migraciones, y `tests/integration/conftest.py` limpia antes lo que la versión anterior no admite. Una migración que añade datos con un CHECK necesita allí su limpieza (`_DROP_BILLING_OF_0025`), o fallan todas las pruebas de migraciones.
- **Finales de línea:** `.gitattributes` fuerza LF en `*.sh`, `Dockerfile` y `*.yml`. Con CRLF fallan el init de PostgreSQL y los scripts de despliegue.
- **Escapes Unicode con Write y Edit:** las herramientas convierten `\u00a0`, `\u2028` y otros escapes del contenido en el carácter literal (también en Markdown). En ficheros con expresiones regulares, usa `\N{NO-BREAK SPACE}` o escribe esas partes con un script de Python, y comprueba después que no han entrado caracteres invisibles.
- **ShellCheck en PowerShell:** no expande `deploy/*.sh`; hay que lanzarlo desde Bash.
- **`git show rama:ruta` en Git Bash:** convierte la ruta a formato Windows y falla; hay que exportar `MSYS_NO_PATHCONV=1`.
- `docs/consultas/` está en `.gitignore`: las consultas a profesionales son privadas y solo existen en local.
- `docs/01-especificacion.md` se genera desde §1 y §3 del plan: si cambia un RF, RN o RNF, se cambia en el plan y se regenera, o se editan los dos a la vez.
- Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado; solo se ha revisado la sintaxis a mano.
- markdownlint avisa de MD060 en todas las tablas (estilo compacto `|---|`, el mismo del plan). No es un error.
