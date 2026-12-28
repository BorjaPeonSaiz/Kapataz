# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo. Máximo, 12 KB: una fase integrada se queda en una línea. El detalle de los Bloques 5 a 10 que había aquí está en `git show af9db65:HANDOFF.md`.

## Estado y objetivo actual

**Bloque 10 en curso. Fase 3b (Playwright) cerrada, con el PR #35 abierto desde `bloque-10-fase-3b-playwright`. La siguiente es la 4.** Propuesta 04 (D1 a D12), con el orden de la propuesta 05 (G1 a G6), aprobadas por Borja el 27 y el 28/12/2026. Un PR por fase.

**Meta: el cierre de portafolio**, en local y sin servidor. Orden: 4, 5, 8 reducida, 9, 14, 15, 19 reducida y 20; lo último, de pago, el piloto y la demo en local con Claude real.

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

Última verificación completa (fase 3b, 28/12/2026): 6313 pruebas con PostgreSQL (22 saltadas), 1076 del frontend, 8 de navegador (también contra la imagen, en contenedores como en el CI), cobertura de `domain/` del 99 % y job de seguridad en verde.

- **`main`:** protegida. Check `ci` obligatorio, rama al día, conversaciones resueltas y sin force push.
- **Nada que cueste dinero hasta el final** (Borja, 28/12/2026): ni servidor, ni demo en producción, ni API de Claude. Lista y orden, en `docs/pendientes.md`, «Lo que cuesta dinero».
- **Excepciones aprobadas, abiertas hasta la 1.0.0** (`docs/pendientes.md`): móvil real de los Bloques 1, 9 y 9b; medida de la voz y de las 20 fotos reales, con `base`, 120 s, umbral 79 y 90 % como valores provisionales; evaluaciones de pago de los Bloques 4 y 6. El reindexado en menos de 2 min se mide en el Bloque 12.
- **Forma de trabajo desde el 28/12/2026:** cierre de fase de `CLAUDE.md`, solo dos agentes activos y los otros ocho en `.claude/agentes-archivados/`.

## Siguiente acción

1. **Integrar el PR #35 (fase 3b)**, cuando Borja lo pida y con el CI en verde. Para leer él: `ci.yml` (job «imagen») y la dependencia nueva `@playwright/test`. En el CI hay que mirar por primera vez el paso «Pruebas de navegador contra la imagen».
2. **Fase 4, sesiones abiertas y segundo factor**, tras un `/clear`. Además: el límite de intentos por email no cuenta en un dispositivo que ya entró bien, con una cookie firmada (S10-32; ADR-025, «Precisiones de la fase 3»). Al completar RF-AC-02, quitarlo de `PARTIAL_COVERAGE` (`tools/traceability.py`) y de su prueba.

## Espera a Borja

- **Prueba manual de la fase 3 (acceso):** Borja la dejó para otro día (28/12/2026), con la fase ya integrada. Falta ver en un navegador el registro, la verificación, el bloqueo, la recuperación y Ajustes › Seguridad. El entorno está parado. Lo arrancaba un script temporal, `C:/Users/borja/AppData/Local/Temp/claude/s/779723979124/scratchpad/prueba.py` (desde `backend/`, con `uv run python`); si ya no existe, cómo rehacerlo está en Engram, `bloque-10/acceso`. La guía, con la skill `guia-de-prueba`.
- El texto del aviso de IA (`docs/02`, «Microcopias clave»), que cambió con la revisión de seguridad y también tiene que ver el abogado.
- Ya después del cierre de portafolio, antes de la fase 10, una cuenta de Stripe en modo de pruebas con PayPal activado (comprobar en su panel que admite cobros recurrentes en una cuenta española). Antes de la fase 20, un Android y un iPhone.

## Pendiente

Solo lo del bloque en curso. Lo demás está en `docs/pendientes.md`, y lo nuevo que no sea de este bloque se apunta allí.

- La propuesta 04 (fila de la fase 2) cita RF-CF-03 como «navegación», pero RF-CF-03 es la exportación de datos. Las pruebas del menú llevan RNF-10 y las del cierre de sesión, RF-AC-02.
- Los arreglos de las revisiones de las fases 1 (S10-18 a 21), 2, 3 y 3b no han vuelto a pasar por ellas.
- Las pruebas de navegador no cubren WebKit, la PWA (fase 14), axe ni los escenarios Gherkin (Bloque 11), y descargan el PDF en vez de compartirlo. `ScriptedLlm` repite el identificador de las llamadas entre iteraciones del turno: el orquestador solo los empareja dentro de cada una.

## Trampas del entorno

Las de la verificación (vitest, Prettier, mypy, puertos, PostgreSQL de pruebas, gitleaks y Trivy) están en la skill `kapataz-verificar`, y la del reloj parado, en `.claude/rules/pruebas.md`.

- **Python en Windows:** no te fíes de `python` ni de `python3`. En `backend/`, `uv run …`; fuera, `uv run --no-project --python 3.12 python …`.
- **Docker Desktop:** hay que arrancarlo a mano antes de las pruebas de integración o de `deploy/local-up.sh`.
- **OCR en local:** Tesseract no está en el portátil. Las pruebas y medidas con OCR corren en la imagen `ocr-test`; la orden, en `docs/04` §7.9. Lleva el `src/` de cuando se construyó: tras cambiar la app, reconstrúyela.
- **`.env.local` del portátil:** aún no tiene `KAPATAZ_VOICE_DB_PASSWORD`, y sin ella Compose no arranca (`despliegue.md` §2).
- **Concurrencia en Windows:** con el equipo muy cargado, `test_emision_concurrente.py` puede fallar con `WinError 6`, con la factura ya emitida. No lances nada pesado junto a la suite.
- **psycopg en Windows:** no funciona con el bucle de eventos por defecto. Las pruebas de la cola usan `SelectorEventLoop`; el worker solo corre en Linux.
- **HTTPS local:** `https://localhost:8443` deja HSTS fijado y rompe `http://localhost:8000`; entra por la IP o por `127.0.0.1`. No mezcles órdenes de Compose a mano con `local-up.sh`: recrea `kapataz-db`, sin perder datos.
- **Logs de procrastinate:** escribe los argumentos de cada tarea. Solo pueden ser identificadores.
- **Red `kronoqr-app`:** es la de desarrollo de KronoQR y Kapataz se une a ella. No se borra nunca.
- **Migración nueva con un CHECK:** necesita su limpieza en `tests/integration/conftest.py` (como `_DROP_BILLING_OF_0025`), o fallan todas las pruebas de migraciones.
- **Finales de línea:** `.gitattributes` fuerza LF en `*.sh`, `Dockerfile` y `*.yml`. Con CRLF fallan el init de PostgreSQL y el despliegue.
- **Escapes Unicode con Write y Edit:** convierten `\u00a0` y similares en el carácter literal. Usa `\N{NO-BREAK SPACE}` o un script de Python, y comprueba después que no han entrado caracteres invisibles.
- **Bash y PowerShell:** ShellCheck sobre `deploy/*.sh` se lanza desde Bash; `git show rama:ruta` en Git Bash necesita `MSYS_NO_PATHCONV=1`.
- **Documentos:** `docs/01` repite §1 y §3 del plan, así que se editan los dos a la vez. `docs/consultas/` es privado y no se versiona. Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado. El aviso MD060 de markdownlint no es un error.
