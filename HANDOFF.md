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
- **Forma de trabajo (Borja, 15/12/2026; `CLAUDE.md` y plan maestro §6.3):** desarrolla el hilo principal; agentes solo para la revisión de seguridad y la de cierre, o para dos tareas grandes que no compartan ficheros; una fase por sesión, con `/clear` al cerrarla. Al cerrar cada fase, con la verificación en verde, se hace un commit local sin volver a pedir permiso; el push sigue necesitándolo. Medición: Engram `proceso/agentes-y-sesiones`.
- **Cierre documental del Bloque 7:** PR #16 integrada (`6ce74f8`, 16/12/2026).
- **Bloque 9b nuevo:** fotos de documentos y compras a proveedores. Borja aprobó la propuesta `docs/propuestas/01-fotos-y-compras.md` el 16/12/2026, con D1 a D8 como se recomendaban. Va después del 9; la especificación y los ADR cambian en su fase 1. No bloquea el Bloque 8. Integrado en el plan con la PR #17 (`163ceb3`), que también arregló el fallo de Trivy del CI de `main` (falló el 55; el 57, en verde).
- **Bloque 8, facturas, en curso** (rama `bloque-08-facturas`, sin push; un solo PR al final).
  - Fase 1: Borja aprobó `docs/propuestas/02-bloque-8-facturas.md` el 16/12/2026, con D1 a D12 como se recomendaban, incluida la dependencia nueva `XlsxWriter`.
  - Fase 2.0, cerrada el 16/12/2026, solo documentación: plan, especificación, ADR-033 «Aceptado», ADR-037 nuevo, precisiones en ADR-007, 010, 012, 018 y 035, `docs/08-diseno-facturas.md` (CA-FA-01 a 54) y `docs/pendientes.md`. `tools/traceability.py --check`, correcto, y en verde las 69 pruebas de las herramientas que leen la especificación; el resto no se ejecutó, porque no hay código.
  - Fase 2.1, cerrada el 16/12/2026: migración 0021, API de «Mis datos» (`/api/professional`), ver y editar un cliente, entrada en la demostración (`PUT /api/auth/space`) e interruptor `REAL_INVOICING_ENABLED`. Borja confirmó E1 y E2. ADR-024 y ADR-025 ampliados; en ADR-035, corregida la frase sobre `KZA02` (es `AFTER`, no `BEFORE`). Verificación: 4780 pruebas del backend con PostgreSQL (la suite completa dio 2 fallos, los dos en pruebas sin actualizar; corregidas, se repitieron solo sus ficheros, más 2 pruebas nuevas), 631 del frontend y cobertura de `domain/` del 99 %. Sin revisión de seguridad todavía: va al cerrar el bloque.
  - Fase 2.2, cerrada el 16/12/2026: borradores, resumen de emisión y emisión por la API (`/api/invoices`, `/api/quotes/{id}/invoices`, solo la factura completa), estado del presupuesto, evento de emisión, `SystemInfo` por ajustes, errores `KZF` y migración 0022 (RN-F-04 entre años y fechas futuras). Borja decidió que no se emite con una serie que choca con facturas importadas del año. De ahí sale una excepción a D4, que Borja confirmó el mismo día: si la serie ya está en uso y choca, «Mis datos» deja cambiarla (`docs/08` §4). Verificación: suite completa del backend con PostgreSQL, 4882 pruebas en verde y 14 saltadas; 631 del frontend, build y estáticas, en verde; cobertura de `domain/` del 98 % solo con sus pruebas unitarias. Sin revisión de seguridad todavía: va al cerrar el bloque.
  - Fase 2.3, cerrada el 16/12/2026: facturar por fases (`advance`, `progress`, `final`, además de `full`), trabajos adicionales, garantía por fases, control de lo facturado (`GET /api/quotes/{id}/billing`), exceso sobre lo pendiente que se acepta al emitir y «Dar la obra por facturada» (`POST /api/quotes/{id}/close-billing`; Borja confirmó E3). Sin migración. Corrige la 2.2: al borrar el último borrador con la obra ya facturada, el presupuesto queda «facturado», como dice ADR-033. Verificación: la suite completa con PostgreSQL dio 4909 pruebas en verde, 14 saltadas y 1 fallo intermitente de una prueba nueva (dos facturas con la misma hora de creación). Corregida esa prueba y otra de contrato con el mismo defecto, se repitieron sus ficheros varias veces, en verde; no la suite entera. 631 del frontend, build y estáticas, en verde; cobertura de `domain/` del 99 %. Sin revisión de seguridad todavía: va al cerrar el bloque.
  - Fase 2.4, cerrada el 16/12/2026 (Borja confirmó E4 y E5): saldo común de una factura y sus rectificativas (ADR-037), cobros, devoluciones y anulaciones, rectificativas por motivo y por obra facturada de más, listado con saldo, filtros y búsqueda, aviso de vencidas y texto de reclamación. Todo por la API; las pantallas van en la 2.6 y la 2.7. Migración 0023 (qué línea corrige cada una). `pendientes_de_cobro` y `seed_demo` usan ya el saldo y el caso de uso. Verificación: suite completa del backend con PostgreSQL, 4992 pruebas en verde y 14 saltadas; cobertura de `domain/` del 99 %; 631 del frontend, build y estáticas, en verde. Sin revisión de seguridad todavía: va al cerrar el bloque.
  - Fase 2.5, cerrada el 17/12/2026 (Borja confirmó E6): PDF de la factura y de su borrador (`GET /api/invoices/{id}/pdf`), copia de las partes al enviar un presupuesto, para que su PDF no cambie después, y libro de facturas en Excel o CSV (`GET /api/invoices/export` y `/export/summary`). Sin migración: las columnas ya venían en la 0021. Dependencia nueva `xlsxwriter==3.3.6`, aprobada en D10. Verificación: la suite completa del backend con PostgreSQL dio 5080 pruebas en verde, 14 saltadas y 1 fallo, la prueba que vigila los datos personales en los `repr` (faltaba registrar una clase nueva y ocultar un campo). Corregido, se repitieron las unitarias, las de seguridad y contrato y las nuevas de la API, el PDF y el libro (3958 en verde); no la suite entera. Cobertura de `domain/` del 99 %; 631 del frontend, build, estáticas y pip-audit, en verde. Sin revisión de seguridad todavía: va al cerrar el bloque.
- **Al desplegar el Bloque 8:** `REAL_INVOICING_ENABLED` se queda en `false`; con `true`, la aplicación no arranca. Variables nuevas: `SYSTEM_PRODUCER_NAME`, `SYSTEM_PRODUCER_TAX_ID` (vacía, se usa un NIF ficticio) e `INSTALLATION_NUMBER`.

## Siguiente acción

Fase 2.6 del Bloque 8: primeras pantallas de facturas (propuesta 02, §8; `docs/08`). Sesión nueva.

- Antes de empezar, Borja confirma E7 (en móvil, «Documentos» pasa dentro de «Más» hasta el menú del Bloque 10; `docs/08` §3.2 y §17).
- Por decidir con Borja, sin bloquear la 2.6 (`docs/pendientes.md`, «Bloque 8»): la serie `R` frente a facturas `R-…` importadas; un presupuesto que sigue «facturado» tras rectificar entera su factura; el céntimo que puede quedar al quitar una factura ya corregida; y si enviar un presupuesto sin «Mis datos» se impide o solo se avisa.

## Pendiente

Solo lo del bloque en curso. Lo de bloques futuros y lo que depende de terceros está en `docs/pendientes.md` (Borja, 24/11/2026). Lo nuevo que no sea de este bloque se apunta allí.

Reparto por fases de la sección «Bloque 8» de `docs/pendientes.md`, donde está el detalle. Cada fase borra de allí lo que resuelve.

- **2.6:** historial en la ficha de la factura (`list_for_subject`). La SPA todavía no envía `X-Kapataz-Space` (sin cabecera se entiende `own`, así que en la demostración toda escritura daría 409) ni ofrece `rented_dwelling` en el editor y la ficha del presupuesto. La hoja de envío de un presupuesto avisa si `has_issuer` es falso. El borrador de una factura se ve sin botones de compartir ni descargar (E6).
- **2.8:** indexado de facturas; enlaces del chat (RF-CO-03, CA-CH-25); emisión como paso aparte (S6-15).
- **2.9:** schemathesis de las facturas; prueba de caos de ADR-018.

Además:

- CI, job `imagen`: el paso «Logs de Compose si algo falla» ya no falla si el job cae antes del arranque (en `main` desde `0bd455c`). Aún no se ha visto en una ejecución fallida con el arreglo; el fallo del 09/12/2026 fue en `deps-vue-i18n`, que no lo tenía.

## Trampas del entorno

- **Python en Windows:** no hay `python` en el PATH (el de `WindowsApps` es el acceso directo a la Microsoft Store), y `python3` desde Bash se queda colgado esperando. En `backend/`, todo va con `uv run …`; fuera, con `uv run --no-project --python 3.12 python …`.
- **Docker Desktop:** hay que arrancarlo a mano antes de las pruebas de integración o de `deploy/local-up.sh`.
- **HTTPS local:** entrar por `https://localhost:8443` deja HSTS fijado para `localhost` y rompe `http://localhost:8000`; se entra por la IP o por `127.0.0.1`. Mezclar órdenes de Compose a mano con `local-up.sh` recrea `kapataz-db` sin perder datos (la ruta del proyecto llega escrita de dos formas).
- **psycopg y el worker en Windows:** psycopg no funciona con el bucle de eventos por defecto de Windows. Las pruebas de la cola usan `SelectorEventLoop`; el worker solo corre en el contenedor Linux.
- **Logs de procrastinate:** escribe los argumentos de cada tarea. Hoy solo son identificadores y así debe seguir (nada de datos personales en logs).
- **Red `kronoqr-app` en el portátil:** existe y es la del entorno de desarrollo de KronoQR (`kronoqr-nginx`, `kronoqr-postgres`). Kapataz se une a ella en local igual que en el servidor. No hay que borrarla nunca.
- **Reloj parado en las pruebas:** con `FrozenClock`, dos filas creadas seguidas tienen el mismo `created_at` y su orden depende del UUID, así que la prueba falla unas veces sí y otras no. Pasa también con `issued_at`: decide qué factura lleva el saldo. Adelantar el reloj o comparar sin orden.
- **PostgreSQL de pruebas:** las de integración necesitan `TEST_DATABASE_URL` (y `TEST_DATABASE_MIGRATION_URL` si se separan los roles). Sin ella, se saltan con su motivo. La skill `kapataz-verificar` monta uno desechable con los roles del CI.
- **Finales de línea:** `.gitattributes` fuerza LF en `*.sh`, `Dockerfile` y `*.yml`. Con CRLF fallan el init de PostgreSQL y los scripts de despliegue.
- **vitest en Windows:** desde Git Bash con `cd /d/...`, todas las suites fallan con `Cannot read properties of undefined (reading 'config')`, porque el módulo `vitest` se resuelve dos veces. Hay que lanzarlo desde una ruta con la unidad en mayúscula (`cd 'D:\Trabajo\...'`). En el CI de Linux no pasa.
- **Prettier en Windows:** con `core.autocrlf=true`, `npm run lint` falla en local en 9 ficheros de configuración de `frontend/` (CRLF en la copia de trabajo y LF en el índice). En el CI de Linux pasa; no es un error del código.
- **Escapes Unicode con Write y Edit:** las herramientas convierten `\u00a0`, `\u2028` y otros escapes del contenido en el carácter literal (también en Markdown). En ficheros con expresiones regulares, usa `\N{NO-BREAK SPACE}` o escribe esas partes con un script de Python, y comprueba después que no han entrado caracteres invisibles.
- **Puertos reservados en Windows:** los rangos 55458-55657 están reservados por el sistema; un contenedor publicado en, por ejemplo, el 55471 no arranca. Usa puertos fuera de ese rango (55440 o 56481, por ejemplo).
- **mypy de las pruebas:** el CI pasa `uv run mypy --strict` y además `uv run mypy tests`, con la configuración propia de `pyproject.toml`. La orden de `CLAUDE.md` (`mypy src`) no cubre las pruebas, así que hay que pedir las dos en cada encargo.
- **Trivy en el CI, job `imagen`:** puede fallar sin cambios nuestros cuando Debian publica un parche, porque la capa de paquetes sale de la caché. Se arregla cambiando la fecha de `DEBIAN_SECURITY_REFRESH` en el `Dockerfile` (última vez, 16/12/2026, CVE-2026-150246). Comprobar también el CI de `main` después de cada integración.
- **gitleaks en el CI:** el checkout trae todas las ramas y gitleaks las revisa todas. Un falso positivo en una rama de trabajo bloquea cualquier PR hasta que su huella esté en el `.gitleaksignore` de `main`.
- **Trivy en local:** sobre la carpeta de trabajo montada desde Windows agota el tiempo (5 minutos). Pasarlo sobre una exportación de `git ls-files -co --exclude-standard`, que además es lo que ve el CI.
- **ShellCheck en PowerShell:** no expande `deploy/*.sh`; hay que lanzarlo desde Bash.
- **`git show rama:ruta` en Git Bash:** convierte la ruta a formato Windows y falla; hay que exportar `MSYS_NO_PATHCONV=1`.
- `docs/consultas/` está en `.gitignore`: las consultas a profesionales son privadas y solo existen en local.
- `docs/01-especificacion.md` se genera desde §1 y §3 del plan: si cambia un RF, RN o RNF, se cambia en el plan y se regenera, o se editan los dos a la vez.
- Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado; solo se ha revisado la sintaxis a mano.
- markdownlint avisa de MD060 en todas las tablas (estilo compacto `|---|`, el mismo del plan). No es un error.
