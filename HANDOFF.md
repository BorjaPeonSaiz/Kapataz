# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo. Máximo, 12 KB: una fase integrada se queda en una línea. El detalle de los Bloques 5 a 10 que había aquí está en `git show af9db65:HANDOFF.md`.

## Estado y objetivo actual

**Bloque 10 en curso: fases 1 a 5, 8 reducida, 9, 14 y 15, integradas; la 19 reducida, cerrada en local, sin push.** Propuesta 04 (D1 a D12), con el orden de la propuesta 05 (G1 a G6), aprobadas por Borja el 27 y el 28/12/2026. Un PR por fase.

**Meta: el cierre de portafolio**, en local y sin servidor. Orden: 8 reducida, 9, 14, 15 y 19 reducida (hechas) y 20; lo último, de pago, el piloto y la demo en local con Claude real.

| Bloque | PR y commit en `main` | Dónde está el detalle |
|---|---|---|
| 0 a 4 y limpieza | Integrados | Plan maestro, §7 |
| 5, búsqueda | #10 (`e9aae77`) | ADR-007 |
| 6, agente | #12 (`0bd455c`) | `docs/06` |
| 7, presupuestos | #15 (`a59c0ae`) | `docs/07`; ADR-023, 034 y 035 |
| 8, facturas | #18 (`bba2918`) | `docs/08`; ADR-033 y 037 |
| 9, voz | #20 (`69aeff4`) | `docs/09`; ADR-011 |
| 9b, fotos y compras | #22 a #28 (`07b384c`) | `docs/10`; ADR-036 |
| 10, fase 1, especificación | #32 (`53df611`) | `docs/11`; ADR-038 y 039 |
| 10, fase 2, menú y Ajustes | #33 (`34428a5`) | `docs/11` §3 |
| 10, fase 3, acceso | #34 (`63ccc10`) | `docs/11` §5; ADR-025 y 026 |
| 10, fase 3b, Playwright | #35 (`5f406d1`) | ADR-013 y 027; skill `kapataz-verificar`, §4 |
| 10, fase 4, sesiones y segundo factor | #36 (`cfee64d`) | `docs/11` §5.4 y §5.5; ADR-025, «Precisiones de la fase 4» |
| 10, fase 5, superadministración en el servidor | #38 (`babc13c`) | `docs/02` §5.3; ADR-031, «Cómo queda en la fase 5»; `despliegue.md` §4.5 a §4.8 |
| 10, fase 8 reducida, borrado | #39 (`cf1bdb7`) | ADR-039, «Precisiones de la fase 8»; `docs/02` §5.4 |
| 10, fase 9, demostración desde la app | #41 (`903df99`) | `docs/11` §7; ADR-020 y ADR-024, «Precisiones de la fase 9» |
| 10, fase 14, PWA | #42 (`fa57332`) | ADR-027, «Precisiones de la fase 14»; `docs/11` §11 |
| 10, fase 15, estados, conversaciones y «Parar» | #43 (`e340232`) | `docs/11` §5.5 y §13.1; ADR-028, «Precisiones de la fase 15» |
| Botón «Guardar» en los editores | #44 (`57969e3`) | `docs/07` §5.2; `docs/08` §8.2 y CA-FA-55 |
| `js-yaml` 4.3.3 (CVE-2026-162278) | #45 (`595d21f`) | Solo desarrollo; bloqueaba el CI |
| 10, fase 19 reducida, arranque desde cero | Sin push, rama `bloque-10-fase-19-reducida` | `despliegue.md` §2; ADR-032 |
| Cambio a Claude Opus 5.6 | #37 (`73f31cc`) | ADR-005, «Último Opus, con aviso»; ADR-029 (30 días de retención) |
| Aviso de IA, texto nuevo (`2026-12-30`) | #40 (`5787ad2`) | `docs/02`, «Microcopias clave» |

**Última verificación completa** (31/12/2026, fase 19 reducida): estáticas en verde; 6.702 pruebas del backend con PostgreSQL (22 saltadas porque piden Linux, Tesseract o modelos de voz que no están en local), `domain/` al 99 %; SPA con type-check, eslint, 1.221 pruebas, build y 26 de navegador; gitleaks, Trivy, Semgrep y audits sin hallazgos. Arranque y demo ensayados con un clon nuevo en un Docker vacío (2 min 13 s la primera vez). `/code-review medium` (1 hallazgo), `seguridad-ia` (2 bajos) y `revisor-codigo` (3 menores), todos corregidos. Después de la suite solo cambiaron los scripts de `deploy/`; `local_demo.py` y sus pruebas, durante ella, y se repitieron aparte. Los pasos nuevos del CI no han corrido aún en GitHub.

- **Prueba manual de las fases 3 y 4** (Borja, 28/12/2026, Chrome en Windows, en local): bien el registro, la verificación del correo, la verificación en dos pasos con una app de códigos, el código de recuperación y el cierre de otra sesión. Sin probar a mano: el bloqueo por intentos, la recuperación de la contraseña y la app en un móvil real.
- **Prueba manual de la fase 5** (Borja, 29/12/2026, PowerShell en Windows, en local): bien los ajustes, los valores rechazados y el alta del superadministrador con `kapataz-admin`. Sin probar a mano: la petición del código al subir un límite, que aún no tiene pantalla.
- **Prueba manual de la fase 8** (Borja, 29/12/2026, en local): bien. Vaciar la demostración se prueba con la fase 9.
- **Prueba manual del aviso de IA nuevo** (Borja, 30/12/2026, en local): bien. El abogado lo ve igualmente antes de usar datos reales.
- **Prueba manual de la fase 14** (Borja, 30/12/2026, Chrome en Windows, en local): bien instalar la app, quedarse sin conexión y volver, y cerrar sesión con dos ventanas. Sin probar a mano: el aviso de versión nueva y los móviles reales (fase 20).
- **Prueba manual de la fase 15** (Borja, 30/12/2026, Chrome en Windows, en local): bien parar una respuesta, reabrir y borrar una conversación, la sesión cerrada desde otra ventana, y sin conexión y volver. Acepta cómo cuenta una respuesta parada (ADR-028).
- **Prueba manual del botón «Guardar»** (Borja, 30/12/2026, en local, ya integrado): bien guardar un presupuesto, guardar con un error, sin conexión y volver, y la factura con ancho de móvil. Sin probar a mano: el fallo del servidor con red, la rectificativa y un móvil real.
- **`main`:** protegida. Check `ci` obligatorio, rama al día, conversaciones resueltas y sin force push.
- **Nada que cueste dinero hasta el final** (Borja, 28/12/2026): ni servidor, ni demo en producción, ni API de Claude. Lista y orden, en `docs/pendientes.md`, «Lo que cuesta dinero».
- **Excepciones aprobadas, abiertas hasta la 1.0.0** (`docs/pendientes.md`): móvil real de los Bloques 1, 9 y 9b; medida de la voz y de las 20 fotos reales, con `base`, 120 s, umbral 79 y 90 % como valores provisionales; evaluaciones de pago de los Bloques 4 y 6. El reindexado en menos de 2 min se mide en el Bloque 12.
- **Forma de trabajo desde el 28/12/2026:** cierre de fase de `CLAUDE.md`, solo dos agentes activos y los otros ocho en `.claude/agentes-archivados/`.

## Siguiente acción

1. **Fase 19 reducida:** Borja la prueba en local y da permiso para el push y el PR. Después, `/clear` y la **fase 20** (cierre: revisiones, móviles reales, README y capturas). La 6 y la 16 van tras el cierre de portafolio; hasta entonces se administra con `kapataz-admin`.
2. Si Borja encuentra algo al probar la fase 9, se arregla antes, en su propia rama.

## Espera a Borja

- **Probar las fases 19 y 9 en local** (unos 10 minutos): `local-up.sh`, `local-demo.sh`, entrar en la demostración, vaciarla y volver a cargarla.
- **Confirmar las ofertas de la demo:** salen de `samples/purchases/`, que el 26/12/2026 se dejó solo para evaluación (ADR-020, «Precisiones de la fase 9»).
- **Contar al abogado** que ya no se pide la retención cero a Anthropic: sus consultas dicen que sí (`docs/consultas/`, privado).
- Ya después del cierre de portafolio, antes de la fase 10, una cuenta de Stripe en modo de pruebas con PayPal activado (comprobar en su panel que admite cobros recurrentes en una cuenta española). Antes de la fase 20, un Android y un iPhone.

## Pendiente

Solo lo del bloque en curso. Lo demás está en `docs/pendientes.md`, y lo nuevo que no sea de este bloque se apunta allí.

- La propuesta 04 (fila de la fase 2) cita RF-CF-03 como «navegación», pero RF-CF-03 es la exportación de datos. Las pruebas del menú llevan RNF-10 y las del cierre de sesión, RF-AC-02.
- Los arreglos de las revisiones de las fases 1 (S10-18 a 21), 2, 3, 3b, 4, 5, 8, 9, 14, 15 y 19, y los del botón «Guardar», no han vuelto a pasar por ellas.
- `npm audit` deja 7 avisos moderados en herramientas de desarrollo (`glob` y `minimatch`, 31/12/2026). No bloquean el CI, y npm solo propone arreglarlos bajando `vite-plugin-pwa` a la 1.1.0: mirar en la fase 20 si ya hay versión corregida.
- Las pruebas de navegador no cubren WebKit, axe ni los escenarios Gherkin (Bloque 11), y descargan el PDF en vez de compartirlo. `ScriptedLlm` repite el identificador de las llamadas entre iteraciones del turno: el orquestador solo los empareja dentro de cada una.

## Trampas del entorno

Las de la verificación (vitest, Prettier, mypy, puertos, PostgreSQL de pruebas, gitleaks y Trivy) están en la skill `kapataz-verificar`, y la del reloj parado, en `.claude/rules/pruebas.md`.

- **`npm run build`, desde PowerShell:** desde Bash (`/d/...`), Vite mete `pinia` dos veces y la app compilada no arranca.
- **Python en Windows:** no te fíes de `python` ni de `python3`. En `backend/`, `uv run …`; fuera, `uv run --no-project --python 3.12 python …`.
- **Docker Desktop:** hay que arrancarlo a mano antes de las pruebas de integración o de `deploy/local-up.sh`.
- **OCR en local:** Tesseract no está en el portátil. Las pruebas y medidas con OCR corren en la imagen `ocr-test`; la orden, en `docs/04` §7.9. Lleva el `src/` de cuando se construyó: tras cambiar la app, reconstrúyela.
- **`.env.local` del portátil:** necesita `KAPATAZ_VOICE_DB_PASSWORD`, `KAPATAZ_OPERATOR_DB_PASSWORD` y `SECOND_FACTOR_KEY`; sin las dos primeras, Compose no arranca (`despliegue.md` §2).
- **La zona de plataforma en las pruebas con PostgreSQL** usa el reloj real: la base de datos valida la sesión con su propia hora.
- **Concurrencia en Windows:** con el equipo muy cargado, `test_emision_concurrente.py` puede fallar con `WinError 6` o `MemoryError`, con la factura ya emitida; cualquiera de PostgreSQL, con `WinError 121` al conectar; `test_photo_converter.py`, también. No lances nada pesado junto a la suite.
- **psycopg en Windows:** no funciona con el bucle de eventos por defecto. Las pruebas de la cola usan `SelectorEventLoop`; el worker solo corre en Linux.
- **Service worker:** el navegador abre la app guardada, no la del servidor. Tras reconstruir la imagen, pulsa «Actualizar» o verás la versión anterior.
- **HTTPS local:** `https://localhost:8443` deja HSTS fijado y rompe `http://localhost:8000`; entra por la IP o por `127.0.0.1`. No mezcles órdenes de Compose a mano con `local-up.sh`: recrea `kapataz-db`, sin perder datos.
- **Ensayar un arranque desde cero sin tocar la pila local:** los nombres de los volúmenes son fijos, así que se hace en un contenedor `docker:29-dind` desechable (`--privileged`, con un clon montado), no con otro proyecto de Compose.
- **PDF en Windows:** el worker no puede leerlos (su bucle de eventos no lanza subprocesos) y el documento se queda «leyendo». Las subidas se prueban en Docker, no con `tests/browser/server.py` en local.
- **Logs de procrastinate:** escribe los argumentos de cada tarea. Solo pueden ser identificadores.
- **Suite en paralelo:** tres partes a la vez (`tests/integration`, `tests/e2e_api` y el resto), cada una con su PostgreSQL y su `COVERAGE_FILE`, no se estorban: 21 minutos, los que tarda la de integración.
- **Suite por partes en segundo plano:** parar la tarea no mata sus pytest. Comprueba que no queda ninguno antes de relanzar, o dos tandas comparten base y registro y dan fallos falsos.
- **Paso del CI con Compose:** necesita `KAPATAZ_IMAGE_TAG: ${{ env.IMAGE_TAG }}`; sin ella busca `kapataz:local`, que en GitHub no existe.
- **Red `kronoqr-app`:** es la de desarrollo de KronoQR y Kapataz se une a ella. No se borra nunca.
- **Migración nueva con un CHECK:** necesita su limpieza en `tests/integration/conftest.py` (como `_DROP_BILLING_OF_0025`), o fallan todas las pruebas de migraciones.
- **Finales de línea:** `.gitattributes` fuerza LF en `*.sh`, `Dockerfile` y `*.yml`. Con CRLF fallan el init de PostgreSQL y el despliegue.
- **Escapes Unicode con Write y Edit:** convierten `\u00a0` y similares en el carácter literal. Usa `\N{NO-BREAK SPACE}` o un script de Python, y comprueba después que no han entrado caracteres invisibles.
- **Bash y PowerShell:** ShellCheck sobre `deploy/*.sh` se lanza desde Bash; `git show rama:ruta` en Git Bash necesita `MSYS_NO_PATHCONV=1`.
- **Documentos:** `docs/01` repite §1 y §3 del plan, así que se editan los dos a la vez. `docs/consultas/` es privado y no se versiona. Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado. El aviso MD060 de markdownlint no es un error.
