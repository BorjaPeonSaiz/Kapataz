# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo.

## Estado y objetivo actual

- **Bloques 0 a 9 y PR de limpieza:** cerrados e integrados en `main`.
  - Bloque 5: PR #10 (`e9aae77`, 04/12/2026). Búsqueda híbrida; recall@5 de 0,793 con la búsqueda sola (ADR-007).
  - Bloque 6: PR #12 (`0bd455c`, 10/12/2026). Agente con consultas de lectura, seudonimización del chat y límites de uso.
  - Bloque 7: PR #15 (`a59c0ae`, 16/12/2026). Presupuestos, catálogo, propuesta de precios, PDF y compartir, propuesta del agente con el primer ejecutor de `PendingAction`, `audit_events` e indexado de los presupuestos enviados. ADR-023, 034 y 035 «Aceptado»; ADR-018, cerrado en su parte. Al cerrar: 4671 pruebas con PostgreSQL, 631 del frontend y cobertura de `domain/` del 99 %.
  - Bloque 8: PR #18 (`bba2918`, 22/12/2026). «Mis datos», emisión con registro encadenado, facturación por fases (ADR-033 «Aceptado»), saldo común, cobros y rectificativas (ADR-037 nuevo), PDF y libro de facturas, `proponer_factura`, `proponer_rectificativa` y `proponer_cobro`, y `kapataz-admin verify-billing-chain`. Un presupuesto ya no se envía sin «Mis datos». Migraciones 0021 a 0025 y dependencia `XlsxWriter`. Al cerrar: 5200 pruebas con PostgreSQL, 787 del frontend y cobertura de `domain/` del 99 %. En el PR, pip-audit pasó a ignorar CVE-2026-137940 de Pillow, sin corrección (`docs/pendientes.md`).
  - Bloque 9: PR #20 (`69aeff4`, 23/12/2026). Dictado en el chat: transcripción con faster-whisper en el contenedor `kapataz-voz` (solo red interna, sin el `.env`, con el rol `kapataz_voice`), audio en tmpfs, cola «transcripcion», límite diario de audio por cuenta con su demostración y SPA del micrófono. Migraciones 0026 y 0027 y dependencia `faster-whisper`. `base` es el modelo provisional. Al cerrar: 5471 pruebas con PostgreSQL (17 saltadas), 846 del frontend y cobertura de `domain/` del 99 %. Las decisiones que Borja no ha confirmado están en `docs/pendientes.md`, «Bloque 9: decisiones de la voz por confirmar».
  - El detalle está en git, en los ADR, en `docs/07-diseno-presupuestos.md`, `docs/08-diseno-facturas.md` y `docs/09-diseno-voz.md`, y en Engram (`bloque-6/*` a `bloque-9/*`, `entorno/ci-seguridad`).
- **Excepciones aprobadas, abiertas** (en `docs/pendientes.md`):
  - Prueba del Bloque 1 con un móvil real, antes de la 1.0.0. Con ella, el menú de compartir del PDF del presupuesto, que solo se ha probado sustituido por uno de prueba.
  - Evaluaciones de pago: la fase 6 del Bloque 4 y la fase 3 del Bloque 6 (recall@5 ≥ 0,85 de extremo a extremo, coste medio por consulta, latencia, inyección con el modelo real), juntas en una campaña, antes de la 1.0.0 y con el presupuesto aprobado por Borja. Al prepararla, decidir el tope común y R6-03 a R6-05, e incluir `proponer_presupuesto`, `proponer_factura`, `proponer_rectificativa` y `proponer_cobro`, que no se han probado con Claude real.
  - Medida de la voz (fase 2.2b del Bloque 9: WER, RNF-14, elección del modelo y tiempo máximo de la transcripción) y voz en un móvil real (fase 2.5), antes de la 1.0.0. Hasta entonces, `base` y 120 s son provisionales.
  - Reindexado < 2 min en el servidor de referencia: Bloque 12.
- **Al desplegar el Bloque 7:** las cuentas con presupuestos enviados antes de la migración 0020 necesitan un `kapataz-admin reindex`.
- **`main`:** protegida desde el 17/11/2026: check `ci` obligatorio, rama al día, conversaciones resueltas, también para administradores y sin force push.
- **Demo de portafolio sin despliegue hasta el Bloque 12** (Borja, 17/11/2026; plan maestro §1.5, ADR-014): todo se construye y se prueba en local. La 1.0.0 es la demo que supera la Parte II, y publicarla no abre el registro mientras quede algún pendiente legal (RN-13).
- **README para reclutadores:** su tabla de estado se actualiza al cerrar cada bloque, en un PR de documentación aparte desde `main`.
- **Forma de trabajo (Borja, 15/12/2026; `CLAUDE.md` y plan maestro §6.3):** desarrolla el hilo principal; agentes solo para la revisión de seguridad y la de cierre, o para dos tareas grandes que no compartan ficheros; una fase por sesión, con `/clear` al cerrarla, y commit local al cerrar cada fase (`CLAUDE.md`). Medición: Engram `proceso/agentes-y-sesiones`.
- **Cierre documental:** el del Bloque 7, PR #16 (`6ce74f8`, 16/12/2026); el del Bloque 8, PR #19 (`22a9352`, 22/12/2026), y el del Bloque 9, en la PR de README y HANDOFF que sigue a la #20.
- **Bloque 9b en curso:** fotos de documentos y compras a proveedores (propuesta `docs/propuestas/01-fotos-y-compras.md`, D1 a D8 aprobadas por Borja el 16/12/2026). Fases cerradas el 23/12/2026; el detalle está en los documentos que se citan y en git:
  - 1, especificación y diseño: ADR-036 y `docs/10-diseno-compras.md`;
  - 2, dominio `purchases`, RN-14 y base de datos (migración 0028);
  - 3a, subida de fotos y conversión a PDF (migración 0029; ADR-010, «Lectura de fotos: lo que fijó la fase 3»);
  - 3b, fotos simuladas y primera medida del OCR (`docs/04` §4.8 y §7.9). La confianza no detecta el giro ni la sombra, y por eso Borja pidió la fase 3c.
  - 3c (26/12/2026, integrada con el PR #23, `b37d7b2`): enderezado con Pillow, Sauvola solo en las fotos y segunda medida (`docs/04` §7.10). Los campos leídos pasan del 59,3 % al 77,9 %, y las fotos completas, de 79 a 116 de 200. Confirmado por Borja el 26/12/2026: umbral de «Repite la foto» en 79 (como mucho, el 5 % de las fotos completas por debajo), acierto mínimo del 90 % de los campos críticos en las que pasan (hoy, 93,5 % con las simuladas) y hojas en blanco sin saltar (R9b-12). Memoria de la api y del worker con fotos, en `despliegue.md` §12.5 (S9b-05). Revisiones sin críticos ni altos; corregidos S9b-14 a 16 (un OCR agotado no se repite con fotos, Tesseract con 512 MiB, fotos diminutas) y R9b-13 a 18. Verificación del hilo principal: estáticas en verde, 5739 pruebas con PostgreSQL (22 saltadas por Windows o Tesseract; las de OCR pasan aparte en la imagen de Linux) y cobertura de `domain/` del 99 %. El frontend no cambia.
  - Fases 1 a 3b integradas: PR #22 (`619ea00`, 26/12/2026), tras las revisiones de código (R9b-01 a 12) y de seguridad (S9b-01 a 13), sin hallazgos críticos ni altos. Lo que quedó abierto está en «Pendiente» y en `docs/pendientes.md`. Al integrar: 5716 pruebas con PostgreSQL (18 saltadas), 846 del frontend y cobertura de `domain/` del 99 %.
- **Análisis general del 25/12/2026** (pedido por Borja): sin cambios de código. Corregidos los documentos desfasados (casillas del plan, `docs/02`, `docs/03`, plan de verificación). Los hallazgos están en `docs/pendientes.md`. Semgrep, gitleaks y pip-audit, limpios.
- **Decisiones de Borja del 25/12/2026:** un PR por fase, con sus revisiones (plan maestro, §7); el hilo principal integra un PR solo si Borja lo pide para ese PR; hook `Stop` con ruff, mypy y type-check (`.claude/hooks/stop-checks.sh`); dos métricas de éxito (§1.6; umbrales propuestos por el hilo principal); la base común de la SPA se extrae antes de la fase 5 del Bloque 9b. No se adelantan ni el despliegue (Bloque 12) ni el piloto con Claude real.
- **Al desplegar el Bloque 8:** `REAL_INVOICING_ENABLED` se queda en `false`; con `true`, la aplicación no arranca. Variables nuevas: `SYSTEM_PRODUCER_NAME`, `SYSTEM_PRODUCER_TAX_ID` (vacía, se usa un NIF ficticio) e `INSTALLATION_NUMBER`. Tras la migración 0024, un `kapataz-admin reindex` por cuenta para indexar las facturas ya emitidas.
- **Al desplegar el Bloque 9:** variable nueva `KAPATAZ_VOICE_DB_PASSWORD` (en `kapataz-db` y en `kapataz-voz`, vacía en la app); sin ella Compose no arranca. `deploy.sh` y `local-up.sh` crean el rol `kapataz_voice` con `10-roles.sh` antes de migrar. El `.env.local` del portátil aún no la tiene (`despliegue.md` §2).

## Siguiente acción

1. **Fase 4 del Bloque 9b, cerrada en local (26/12/2026)** en la rama `bloque-09b-fase-4`, sin push. **Pedir a Borja permiso para el push y el PR** (uno solo, con los cuatro commits). Antes del push, el job `seguridad` en local (skill `kapataz-verificar`, §5).
   - **4a** (`0257271`): clases de proveedor, emisor dudoso, aprobación como compra, repositorios, migración 0030 y API básica. ADR-036, «Lo que fijó la fase 4».
   - **4b** (`4c02db7`): posible duplicado (migración 0031), confirmación rápida, `GET /api/purchases`, `GET /api/suppliers` y proveedores en el diccionario de seudónimos.
   - **4c** (`156b399`): dataset de compras (esquema 1.3.0, `samples/purchases/`, `evals/purchases/`) y sus medidas en `docs/04` §7.11 a §7.13: cero compras como ventas, cero fugas y 75,7 % de los campos leídos en fotos. También, los arreglos de las dos revisiones de cierre.
   - **Ajustes tras las decisiones de Borja del 26/12/2026** (el commit de esta entrada): un documento propio dirigido al NIF del profesional es «emisor dudoso» (S9b-18, ADR-036; se añade a la 0030, que aún no está integrada), y la demo carga como compras los cuatro documentos de proveedor de `samples/` (R9b-25, ADR-020). El umbral de «Repite la foto» sigue en 79 hasta sus fotos reales (D8).
   - **Revisiones de cierre:** sin críticos. Un alto, corregido (S9b-17: rescatar un descartado como propio se saltaba el «emisor dudoso»), y corregidos también S9b-19, S9b-20, S9b-22 (en proveedores), S9b-23, S9b-24 y R9b-19 a R9b-33. Lo que queda, en `docs/pendientes.md`.
   - **Verificación del hilo principal:** estáticas en verde; 5979 pruebas con PostgreSQL (22 saltadas por Windows o Tesseract; las de OCR pasan aparte en la imagen de Linux) y cobertura de `domain/` del 99 %; frontend: type-check, eslint, 849 pruebas y build. Job `seguridad` en local: Trivy, Semgrep, pip-audit, bandit, npm audit y gitleaks, limpios.
2. **Decisión que espera a Borja:** S9b-21, en qué bloque se hace editar, fusionar y borrar proveedores (RGPD). No bloquea el PR.
3. Después de integrar: la base común de la SPA (ver «Pendiente»), en su propia fase y PR, antes de la fase 5.

## Pendiente

Solo lo del bloque en curso. Lo de bloques futuros y lo que depende de terceros está en `docs/pendientes.md` (Borja, 24/11/2026). Lo nuevo que no sea de este bloque se apunta allí.

**Bloque 9b, en curso.** Desde la 3c, una rama y un PR por fase. Fases 1 (especificación, ADR y diseño), 2 (dominio y base de datos), 3a (fotos en el servidor) y 3b (fotos simuladas y primera medida) cerradas el 23/12/2026, y la 3c y la 4, el 26/12/2026; quedan las fases 5 a 7 de la propuesta 01 (§8).

- Las consultas de compras (precio de coste, fase 6) tienen que justificar sus índices con `EXPLAIN`: la 0028 ya crea los de concepto y referencia. Los del listado y el total están comprobados (fase 4b).

- **Decisiones de la fase 1 confirmadas por Borja el 23/12/2026, tal como están:** lo añadido a la especificación (RF-IN-10, RNF-05, RNF-17, RN-14 con los NIF y los cuatro escenarios), ADR-036 «Decisiones de la fase 1» 1 a 5, las cifras de ADR-010 (50 Mpx, 30 s, hash de las fotos), el ajuste de ADR-020 (esquema 1.3.0, `samples/purchases/`, fotos reales fuera de git) y C1 a C9 de `docs/10-diseno-compras.md`; el 23/12/2026 confirmó también el nombre con guiones de C4 («Foto del 23-12-2026, 2 hojas»; el nombre no admite `/`). Los huecos 24 y 25 de `docs/04` §9 siguen abiertos: se cierran en las fases 3 y 6.
- Comprobar con un iPhone real que Safari convierte a JPEG las fotos HEIC cuando el campo solo acepta `image/jpeg` (WebKit 303803 es un informe de error, no documentación).
- Borja: unas 20 fotos con su móvil de documentos sintéticos impresos (D8). Con ellas se repite la medida (`measure_photos.py --reales`) y se revisan el umbral y el acierto mínimo del 90 % (hueco 24). Hasta entonces el umbral se queda en 79, aunque rechaza el 23 % de las fotos de compras completas (con 68, el 4 %; `docs/04` §7.13).
- **Antes de la fase 5** (Borja, 25/12/2026): extraer la base común de los editores, tarjetas de línea, totales y listados de presupuestos y facturas de la SPA, en su propia fase y PR y sin cambiar el comportamiento (R8-F-19, R8-F-20 y R8-F-26; `docs/pendientes.md`, Bloque 11; `docs/08` §15 explica por qué se copió el guardado automático).
- Fase 5, de la fase 4: elegir la clase («Es una factura mía» o «de un proveedor») y el proveedor en la revisión y al rescatar un descartado. Hasta entonces, un documento de emisor dudoso no se puede aprobar desde la pantalla. «Confirmar» de la tarjeta tiene que ir ligado a la extracción que se enseñó (S9b-23). El contador de avisos del listado puede quedar desfasado hasta abrir el documento.
- La campaña de pago hay que volver a estimarla: 152 extracciones en vez de 148, y el lote de compras.
- Fase 6: la demo tiene por oficio una factura y un albarán de proveedor, sin ofertas. Decidir si basta para enseñar el precio de coste.
- Fase 5: el aviso del papel una vez por cuenta (C2) necesita guardar en el servidor que ya se ha visto; no está hecho.
- R9-F-14 (revisión de cierre del Bloque 9): sacar de `ChatView.vue` la zona de avisos y el formulario a componentes propios al añadir el botón de adjuntar (fase 5), y retirar la guarda `getCurrentInstance` de `useVoice`.
- La dependencia del NIF del profesional quedó resuelta con «Mis datos» (Bloque 8).

Además:

- CI, job `imagen`: el paso «Logs de Compose si algo falla» ya no falla si el job cae antes del arranque (en `main` desde `0bd455c`). Aún no se ha visto en una ejecución fallida con el arreglo; el fallo del 09/12/2026 fue en `deps-vue-i18n`, que no lo tenía.
- En la base local queda la cuenta de prueba `voz-prueba-2-3@example.test` de la fase 2.3 del Bloque 9 (contraseña aleatoria no guardada), y la última pila local corrió con la imagen `kapataz:medir-voz-base`.

## Trampas del entorno

Las de la verificación (vitest, Prettier, mypy, puertos, PostgreSQL de pruebas, gitleaks y Trivy) están solo en la skill `kapataz-verificar`, y la del reloj parado, en `.claude/rules/pruebas.md`.

- **Python en Windows:** `python` puede ser el del `.venv` del backend (si el terminal lo activa) y `python3`, un 3.14 de uv; no te fíes de ninguno. En `backend/`, todo va con `uv run …`; fuera, con `uv run --no-project --python 3.12 python …`.
- **OCR en local:** Tesseract no está en el portátil. Las medidas y pruebas con OCR corren en la imagen `ocr-test` (`docker build --target ocr-test`, tarda unos minutos), con el repositorio montado de solo lectura y `PYTHONPATH=/repo/backend/tools:/repo/backend`; la orden está en `docs/04` §7.9. La imagen lleva el `src/` de cuando se construyó: tras cambiar la app, hay que reconstruirla.
- **Docker Desktop:** hay que arrancarlo a mano antes de las pruebas de integración o de `deploy/local-up.sh`.
- **Pruebas de concurrencia en Windows:** con el equipo muy cargado, un proceso hijo de `test_emision_concurrente.py` puede fallar con `WinError 6` al devolver el resultado por la cola de `multiprocessing`, con la factura ya emitida. Visto una vez (26/12/2026), con la suite en ocho partes y medidas de OCR a la vez. No lances nada pesado junto a la suite.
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
