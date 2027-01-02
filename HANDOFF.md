# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo. Máximo, 12 KB: una fase integrada se queda en una línea.

## Estado y objetivo actual

**Bloque 10, parte sin gasto integrada en `main` (fases 1 a 6, 8 reducida, 9, 14, 15, 19 reducida y 20). Ahora, las aplazadas: 7a integrada; S10-54 con el PR abierto; sigue la 7b.** Propuesta 04 (D1 a D12), con el orden de la propuesta 05 (G1 a G6), aprobadas por Borja el 27 y el 28/12/2026. Un PR por fase.

**Meta: el cierre de portafolio**, en local y sin servidor. Queda la prueba en móviles reales y, después, lo de pago: el piloto y la demo en local con Claude real.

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
| 10, fase 19 reducida, arranque desde cero | #46 (`0dbda87`) | `despliegue.md` §2; ADR-032 |
| 10, fase 20, cierre del bloque | #47 (`65fa754`) | `README.md`; `docs/datos-sinteticos.md`; `docs/operacion/prueba-moviles.md` |
| CI, pruebas del backend en 3 partes | #48 (`50cb7ef`) | `ci.yml`, `pruebas-backend` y `cobertura-backend`; cada parte, de 6 a 8 min con un límite de 15 |
| Guion y vídeos de la demo, con IA simulada | #49 (`1fcbd7c`) y #53 (`b3131d6`) | `docs/portafolio/guion-demo.md`; `frontend/demo/record.sh` |
| 10, fase 6, pantallas de superadministración | #51 (`c023cd3`) | `docs/11` §12; ADR-031; `frontend/src/plataforma/` |
| Código en las cuentas de cortesía y manuales de prueba | #52 (`224c8e8`) | ADR-031; `docs/operacion/pruebas-manuales.md` |
| 10, fase 7a, gestión de proveedores | #54 (`6b9676a`) | `docs/11` §6.3; ADR-036, «Precisiones de la fase 7a»; migración 0041 |
| Hueco bajo el chat y filtro inicial de «Documentos» | #50 (`d7f79b4`) | Sin prueba manual de Borja |
| Cambio a Claude Opus 5.6 | #37 (`73f31cc`) | ADR-005, «Último Opus, con aviso»; ADR-029 (30 días de retención) |
| Aviso de IA, texto nuevo (`2026-12-30`) | #40 (`5787ad2`) | `docs/02`, «Microcopias clave» |

**Última verificación completa** (02/01/2027, S10-54): estáticas en verde; 6.822 pruebas del backend con PostgreSQL (22 saltadas porque piden Linux, Tesseract o modelos de voz que no están en local), `domain/` al 99 %; SPA con type-check, eslint, 1.283 pruebas, build y 34 de navegador; gitleaks, Trivy, Semgrep y audits sin hallazgos.

**S10-54, datos anteriores de clientes y proveedores** (rama `fix/datos-anteriores-en-el-diccionario`, migración 0042): ADR-030, «Precisiones de S10-54». Revisiones: `/code-review medium` (4) y `seguridad-ia` (2 medios, 2 bajos), corregidos salvo el RAT (S10-54-04, `docs/pendientes.md`); `revisor-codigo` (6 menores), salvo R-01 (dos umbrales iguales con motivos distintos) y R-06 (glosario, abajo). No cambia ninguna pantalla: nada que probar a mano.

**De la fase 7a quedan abiertos** R-08 (búsqueda con espera repetida en tres componentes), R-10 (sin «Probar con datos de ejemplo» en la lista vacía), S10-55 y S10-56 (`docs/pendientes.md`).

**Revisiones del bloque entero** (31/12/2026): corregidas, salvo S20-02, R20-05 y R20-08 (`docs/pendientes.md`). No miraron `deploy.sh`, `rollback.sh`, `backup-db.sh` ni el orquestador del agente.

- **Pruebas manuales de Borja, en local** (del 28 al 31/12/2026, Chrome en Windows): bien las de las fases 3, 4, 5, 8, 9, 14, 15, 19 y 20, el aviso de IA y el botón «Guardar». Acepta cómo cuenta una respuesta parada (ADR-028). El abogado ve el aviso de IA antes de usar datos reales.
- **Sin probar a mano:** lo que lista `docs/operacion/pruebas-manuales.md`, con su manual.
- **`main`:** protegida. Check `ci` obligatorio, rama al día, conversaciones resueltas y sin force push.
- **Nada que cueste dinero hasta el final** (Borja, 28/12/2026): ni servidor, ni demo en producción, ni API de Claude. Lista y orden, en `docs/pendientes.md`, «Lo que cuesta dinero».
- **Excepciones aprobadas, abiertas hasta la 1.0.0** (`docs/pendientes.md`): móvil real de los Bloques 1, 9 y 9b; medida de la voz y de las 20 fotos reales, con `base`, 120 s, umbral 79 y 90 % como valores provisionales; evaluaciones de pago de los Bloques 4 y 6. El reindexado en menos de 2 min se mide en el Bloque 12.

## Siguiente acción

1. **Integrar el PR de S10-54** (`fix/datos-anteriores-en-el-diccionario`), con el CI en verde y el permiso de Borja.
2. **Fase 7b, exportar los datos** (RF-CF-03; `docs/11` §6.1; ADR-039, «Exportación»; K12), en una sesión y una rama nuevas.
3. Alternativa sin gasto: la prueba en el Android de Borja (`docs/operacion/prueba-moviles.md`; el portátil necesita antes la red en «Privada» y permiso en Bitdefender).
4. Después, lo de pago, solo cuando Borja lo pida (`docs/pendientes.md`, «Lo que cuesta dinero»). La 16 va tras el cierre. El guion del vídeo está sin ensayar con Claude real.

## Espera a Borja

- **S10-54, tres decisiones:** añadir «Dato anterior | `FormerDatum`» al glosario de `docs/01`; guardar también los datos anteriores del propio profesional (nombre, NIF, domicilio, teléfono, email e IBAN), antes de usar datos reales; y, con el abogado, si basta quitarlos uno a uno.
- **Las pruebas manuales**, todas juntas antes de la 1.0.0 (Borja, 01/01/2027): `docs/operacion/pruebas-manuales.md`. Tiene Android; el iPhone, más adelante.
- **Confirmar las ofertas de la demo:** salen de `samples/purchases/`, que el 26/12/2026 se dejó solo para evaluación (ADR-020, «Precisiones de la fase 9»).
- **Contar al abogado** que ya no se pide la retención cero a Anthropic: sus consultas dicen que sí (`docs/consultas/`, privado).
- Ya después del cierre de portafolio, antes de la fase 10, una cuenta de Stripe en modo de pruebas con PayPal activado (comprobar en su panel que admite cobros recurrentes en una cuenta española).

## Pendiente

Solo lo del bloque en curso. Lo demás está en `docs/pendientes.md`, y lo nuevo que no sea de este bloque se apunta allí.

- El cambio entre personas en un mismo navegador (S20-02) también afecta a las escrituras: `docs/pendientes.md`, Bloque 10.
- `npm audit` deja 7 avisos moderados en herramientas de desarrollo; no bloquean el CI. `js-beautify` ya tiene versión corregida y `vite-plugin-pwa`, no (`docs/pendientes.md`).
- Las pruebas de navegador no cubren WebKit, axe ni los escenarios Gherkin (Bloque 11), y descargan el PDF en vez de compartirlo. `ScriptedLlm` repite el identificador de las llamadas entre iteraciones del turno: el orquestador solo los empareja dentro de cada una.

## Trampas del entorno

Las de la verificación (vitest, Prettier, mypy, puertos, PostgreSQL de pruebas, gitleaks y Trivy) están en la skill `kapataz-verificar`, y la del reloj parado, en `.claude/rules/pruebas.md`.

- **`npm run build`, desde PowerShell:** desde Bash (`/d/...`), Vite mete `pinia` dos veces y la app compilada no arranca.
- **Python en Windows:** no te fíes de `python` ni de `python3`. En `backend/`, `uv run …`; fuera, `uv run --no-project --python 3.12 python …`.
- **Docker Desktop:** hay que arrancarlo a mano antes de las pruebas de integración o de `deploy/local-up.sh`.
- **Puerto 8010 ocupado:** lo usa `radar-renovables-app-1`, otro proyecto, y Playwright no arranca. No lo pares: usa una copia temporal de `playwright.config.ts` y de `APP_PORT` con otro puerto.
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
- **Suite en paralelo:** cuatro partes a la vez (`tests/integration/persistence`, el resto de `tests/integration`, `tests/e2e_api` y lo demás), cada una con su PostgreSQL y su `COVERAGE_FILE`, no se estorban: 12 minutos.
- **Suite por partes en segundo plano:** parar la tarea no mata sus pytest. Comprueba que no queda ninguno antes de relanzar, o dos tandas comparten base y registro y dan fallos falsos.
- **Paso del CI con Compose:** necesita `KAPATAZ_IMAGE_TAG: ${{ env.IMAGE_TAG }}`; sin ella busca `kapataz:local`, que en GitHub no existe.
- **Red `kronoqr-app`:** es la de desarrollo de KronoQR y Kapataz se une a ella. No se borra nunca.
- **Migración nueva con un CHECK:** necesita su limpieza en `tests/integration/conftest.py` (como `_DROP_BILLING_OF_0025`), o fallan todas las pruebas de migraciones.
- **Finales de línea:** `.gitattributes` fuerza LF en `*.sh`, `Dockerfile` y `*.yml`. Con CRLF fallan el init de PostgreSQL y el despliegue.
- **Escapes Unicode con Write y Edit:** convierten `\u00a0` y similares en el carácter literal. Usa `\N{NO-BREAK SPACE}` o un script de Python, y comprueba después que no han entrado caracteres invisibles.
- **Documentos:** `docs/01` repite §1 y §3 del plan, así que se editan los dos a la vez. `docs/consultas/` es privado y no se versiona. Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado.
