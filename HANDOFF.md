# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo. Máximo, 12 KB: una fase integrada se queda en una línea. El detalle de los Bloques 5 a 10 que había aquí está en `git show af9db65:HANDOFF.md`.

## Estado y objetivo actual

**Bloque 10 en curso, fase 3 de 20 a medias.** Propuesta 04 (D1 a D12), con el orden de la propuesta 05 (G1 a G6), aprobadas por Borja el 27 y el 28/12/2026. Un PR por fase.

**Meta: el cierre de portafolio**, en local y sin servidor. Orden: 3, 3b (Playwright), 4, 5, 8 reducida, 9, 14, 15, 19 reducida y 20; lo último, de pago, el piloto y la demo en local con Claude real.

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

Última verificación completa (fase 2, 27/12/2026): 6123 pruebas con PostgreSQL (22 saltadas), 1048 del frontend y cobertura de `domain/` del 99 %.

- **`main`:** protegida. Check `ci` obligatorio, rama al día, conversaciones resueltas y sin force push.
- **Nada que cueste dinero hasta el final** (Borja, 28/12/2026): ni servidor, ni demo en producción, ni API de Claude. Lista y orden, en `docs/pendientes.md`, «Lo que cuesta dinero».
- **Excepciones aprobadas, abiertas hasta la 1.0.0** (`docs/pendientes.md`): móvil real de los Bloques 1, 9 y 9b; medida de la voz y de las 20 fotos reales, con `base`, 120 s, umbral 79 y 90 % como valores provisionales; evaluaciones de pago de los Bloques 4 y 6. El reindexado en menos de 2 min se mide en el Bloque 12.
- **Forma de trabajo desde el 28/12/2026:** cierre de fase de `CLAUDE.md`, solo dos agentes activos y los otros ocho en `.claude/agentes-archivados/`.

## Siguiente acción

1. **Bloque 10, fase 3 (acceso), a medias y sin commit** en la rama `bloque-10-fase-3-acceso`: no descartes los cambios de la copia de trabajo. Alcance en la propuesta 04, §4 y §5; pantallas en `docs/11` §5.
   - **Hecho (27/12/2026):** backend completo (límite de intentos, recuperación y cambio de contraseña, emails por la cola «correo» con un segundo worker en el mismo proceso, limpieza cada hora, migración 0034 y API) y pruebas que ya existían, adaptadas. `docs/api/openapi.json`, exportado. En verde: ruff, mypy, contratos de importación, unitarias, API, contrato, seguridad, persistencia, migraciones y `test_cola.py`. Sin pasar: el resto de `tests/integration` y la trazabilidad.
   - **Falta, en este orden:**
     - (a) pruebas nuevas: `test_a07_bloqueo_creciente`, `test_a01_idor_todas_las_rutas` (recorre `openapi.json`: otra cuenta, 404; sin sesión, 401), reglas de `domain/accounts/throttling.py`, HMAC e IP, recuperación, cambio de contraseña, `SendAccountEmail`, el worker real con «correo», limpieza y concurrencia en PostgreSQL;
     - (b) `npm run gen:api` y la SPA: `/recuperar`, `/restablecer`, bloqueo en el acceso, registro cerrado, contraseña al verificar y «Seguridad» en Ajustes;
     - (c) documentos: `docs/02` (colas), `docs/03` (T-10 a T-14, T-17, T-74), `docs/11`, `docs/pendientes.md`, `docs/00`, `despliegue.md` y precisiones en ADR-025 y 026;
     - (d) el cierre de fase de `CLAUDE.md`, con las revisiones `seguridad-ia` (S10-30 en adelante) y `revisor-codigo` (R10-25 en adelante).
   - **Decidido al construirlo, para contárselo a Borja:** la cuenta nace al verificar el email, no al registrarse; el fallo se apunta antes de calcular Argon2 y se quita si la contraseña era buena; IPv6 se cuenta por /64; cambiar la contraseña anula los enlaces de recuperación pendientes.
   - El arnés usa una IP al azar por prueba, porque con PostgreSQL los contadores se comparten; `h.deliver_emails()` hace de worker.
2. **Después de la fase 3, la 3b:** `@playwright/test` con cuatro recorridos (entrar, chat, presupuesto y factura) e IA simulada. Propuesta 05, G6, y ADR-027.

## Espera a Borja

- El texto del aviso de IA (`docs/02`, «Microcopias clave»), que cambió con la revisión de seguridad y también tiene que ver el abogado.
- Ya después del cierre de portafolio, antes de la fase 10, una cuenta de Stripe en modo de pruebas con PayPal activado (comprobar en su panel que admite cobros recurrentes en una cuenta española). Antes de la fase 20, un Android y un iPhone.

## Pendiente

Solo lo del bloque en curso. Lo demás está en `docs/pendientes.md`, y lo nuevo que no sea de este bloque se apunta allí.

- La propuesta 04 (fila de la fase 2) cita RF-CF-03 como «navegación», pero RF-CF-03 es la exportación de datos. Las pruebas del menú llevan RNF-10 y las del cierre de sesión, RF-AC-02.
- Los arreglos de las revisiones de las fases 1 (S10-18 a 21) y 2 no han vuelto a pasar por ellas.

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
