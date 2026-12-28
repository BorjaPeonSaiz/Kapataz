# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo. Máximo, 12 KB: una fase integrada se queda en una línea. El detalle de los Bloques 5 a 10 que había aquí está en `git show af9db65:HANDOFF.md`.

## Estado y objetivo actual

**Bloque 10 en curso, fase 4 de 20 terminada, con commit local y sin push. La siguiente es la 5.** Propuesta 04 (D1 a D12), con el orden de la propuesta 05 (G1 a G6), aprobadas por Borja el 27 y el 28/12/2026. Un PR por fase.

**Meta: el cierre de portafolio**, en local y sin servidor. Orden: 5, 8 reducida, 9, 14, 15, 19 reducida y 20; lo último, de pago, el piloto y la demo en local con Claude real.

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
| 10, fase 4, sesiones y segundo factor | Rama `bloque-10-fase-4-sesiones-y-segundo-factor`, sin push | `docs/11` §5.4 y §5.5; ADR-025, «Precisiones de la fase 4» |

Última verificación completa (fase 4, 28/12/2026): 6397 pruebas de backend en verde y 22 saltadas, `domain/` al 99 %, trazabilidad correcta, 1099 pruebas de la SPA, 10 de navegador, y seguridad (gitleaks, Trivy, Semgrep, pip-audit, bandit y npm audit) sin hallazgos nuevos. Sin GitHub Actions: la rama no está subida.

- **Prueba manual de las fases 3 y 4** (Borja, 28/12/2026, Chrome en Windows, en local): bien el registro, la verificación del correo, la verificación en dos pasos con una app de códigos, el código de recuperación y el cierre de otra sesión. Sin probar a mano: el bloqueo por intentos, la recuperación de la contraseña y la app en un móvil real.
- **`main`:** protegida. Check `ci` obligatorio, rama al día, conversaciones resueltas y sin force push.
- **Nada que cueste dinero hasta el final** (Borja, 28/12/2026): ni servidor, ni demo en producción, ni API de Claude. Lista y orden, en `docs/pendientes.md`, «Lo que cuesta dinero».
- **Excepciones aprobadas, abiertas hasta la 1.0.0** (`docs/pendientes.md`): móvil real de los Bloques 1, 9 y 9b; medida de la voz y de las 20 fotos reales, con `base`, 120 s, umbral 79 y 90 % como valores provisionales; evaluaciones de pago de los Bloques 4 y 6. El reindexado en menos de 2 min se mide en el Bloque 12.
- **Forma de trabajo desde el 28/12/2026:** cierre de fase de `CLAUDE.md`, solo dos agentes activos y los otros ocho en `.claude/agentes-archivados/`.

## Siguiente acción

1. **Push y PR de la fase 4**, cuando Borja lo permita. «Para leer tú»: migración 0035, `admin_cli.py`, `application/auth_throttle.py`, `settings.py` (`SECOND_FACTOR_KEY`) y las dependencias `pyotp` y `cryptography`.
2. Integrada, **fase 5** (plan maestro, §7), en su rama y tras un `/clear`. Lo que hereda de la 4 está en `docs/pendientes.md`: el permiso de `remove_second_factor` y el autor en `platform_audit_events`.

## Espera a Borja

- **Aprobar las «Precisiones de la fase 4»** del ADR-025: contadores propios para los códigos, cookie de dispositivo ligada a la contraseña y emails de aviso.
- **La dirección de correo de soporte.** La app dice «Escríbenos» sin decir dónde.
- El texto del aviso de IA (`docs/02`, «Microcopias clave»), que cambió con la revisión de seguridad y también tiene que ver el abogado.
- Ya después del cierre de portafolio, antes de la fase 10, una cuenta de Stripe en modo de pruebas con PayPal activado (comprobar en su panel que admite cobros recurrentes en una cuenta española). Antes de la fase 20, un Android y un iPhone.

## Pendiente

Solo lo del bloque en curso. Lo demás está en `docs/pendientes.md`, y lo nuevo que no sea de este bloque se apunta allí.

- La propuesta 04 (fila de la fase 2) cita RF-CF-03 como «navegación», pero RF-CF-03 es la exportación de datos. Las pruebas del menú llevan RNF-10 y las del cierre de sesión, RF-AC-02.
- Los arreglos de las revisiones de las fases 1 (S10-18 a 21), 2, 3, 3b y 4 no han vuelto a pasar por ellas.
- Las pruebas de navegador no cubren WebKit, la PWA (fase 14), axe ni los escenarios Gherkin (Bloque 11), y descargan el PDF en vez de compartirlo. `ScriptedLlm` repite el identificador de las llamadas entre iteraciones del turno: el orquestador solo los empareja dentro de cada una.

## Trampas del entorno

Las de la verificación (vitest, Prettier, mypy, puertos, PostgreSQL de pruebas, gitleaks y Trivy) están en la skill `kapataz-verificar`, y la del reloj parado, en `.claude/rules/pruebas.md`.

- **Python en Windows:** no te fíes de `python` ni de `python3`. En `backend/`, `uv run …`; fuera, `uv run --no-project --python 3.12 python …`.
- **Docker Desktop:** hay que arrancarlo a mano antes de las pruebas de integración o de `deploy/local-up.sh`.
- **OCR en local:** Tesseract no está en el portátil. Las pruebas y medidas con OCR corren en la imagen `ocr-test`; la orden, en `docs/04` §7.9. Lleva el `src/` de cuando se construyó: tras cambiar la app, reconstrúyela.
- **`.env.local` del portátil:** aún no tiene `KAPATAZ_VOICE_DB_PASSWORD`, y sin ella Compose no arranca (`despliegue.md` §2).
- **Concurrencia en Windows:** con el equipo muy cargado, `test_emision_concurrente.py` puede fallar con `WinError 6` o `MemoryError`, con la factura ya emitida; `test_photo_converter.py`, también. No lances nada pesado junto a la suite.
- **psycopg en Windows:** no funciona con el bucle de eventos por defecto. Las pruebas de la cola usan `SelectorEventLoop`; el worker solo corre en Linux.
- **HTTPS local:** `https://localhost:8443` deja HSTS fijado y rompe `http://localhost:8000`; entra por la IP o por `127.0.0.1`. No mezcles órdenes de Compose a mano con `local-up.sh`: recrea `kapataz-db`, sin perder datos.
- **Logs de procrastinate:** escribe los argumentos de cada tarea. Solo pueden ser identificadores.
- **Red `kronoqr-app`:** es la de desarrollo de KronoQR y Kapataz se une a ella. No se borra nunca.
- **Migración nueva con un CHECK:** necesita su limpieza en `tests/integration/conftest.py` (como `_DROP_BILLING_OF_0025`), o fallan todas las pruebas de migraciones.
- **Finales de línea:** `.gitattributes` fuerza LF en `*.sh`, `Dockerfile` y `*.yml`. Con CRLF fallan el init de PostgreSQL y el despliegue.
- **Escapes Unicode con Write y Edit:** convierten `\u00a0` y similares en el carácter literal. Usa `\N{NO-BREAK SPACE}` o un script de Python, y comprueba después que no han entrado caracteres invisibles.
- **Bash y PowerShell:** ShellCheck sobre `deploy/*.sh` se lanza desde Bash; `git show rama:ruta` en Git Bash necesita `MSYS_NO_PATHCONV=1`.
- **Documentos:** `docs/01` repite §1 y §3 del plan, así que se editan los dos a la vez. `docs/consultas/` es privado y no se versiona. Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado. El aviso MD060 de markdownlint no es un error.
