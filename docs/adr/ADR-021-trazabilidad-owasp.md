# ADR-021 — Trazabilidad de OWASP

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-25. Los nombres de las pruebas citadas pasan a ser los reales. La decisión no cambia.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RN-04, RN-05, RN-10, RN-11, RNF-12, RNF-13, RNF-17 (los que citan las tablas OWASP de `docs/plan-verificacion-kapataz.md`, Fase 7)

## Contexto

Kapataz es un servicio en internet con datos fiscales de varias cuentas y un agente con herramientas. La Fase 7 del plan de verificación revisa el OWASP Top 10 de aplicaciones web (edición 2025) y el OWASP Top 10 para aplicaciones LLM (edición 2025). Cada categoría tiene un riesgo concreto, una mitigación y una o varias pruebas con nombre.

Los requisitos ya se trazan con `@pytest.mark.req("ID")` y `traceability.py --check` (§3). Pero las categorías OWASP no son requisitos de la especificación: sin un mecanismo propio, una categoría puede quedarse sin prueba sin que nadie lo note hasta la auditoría final.

## Opciones consideradas

1. **Lista de comprobación manual en el plan de verificación.**
   - Ventajas: ya existe; no requiere código.
   - Inconvenientes: solo se mira antes de la release; entre bloques se pierde cobertura sin aviso.
2. **Escáneres externos (ZAP, Semgrep) como única evidencia.**
   - Ventajas: automáticos y conocidos.
   - Inconvenientes: no cubren riesgos de diseño propios (agente que emite sin confirmar, IDOR entre cuentas, fórmulas en el CSV).
3. **Marcador `owasp` en las pruebas y comprobación automática en `traceability.py`.**
   - Ventajas: la cobertura de cada categoría es visible y la CI falla si una se queda sin prueba; reutiliza la herramienta de trazabilidad que ya existe.
   - Inconvenientes: un marcador más que mantener; el marcador prueba que existe una prueba, no que sea buena.

## Decisión

Se elige la opción 3, junto con los escáneres de la opción 2 como evidencia adicional.

- Cada categoría tiene al menos una prueba automatizada en `backend/tests/security/`, o en Playwright cuando corresponde.
- La prueba lleva `@pytest.mark.owasp("A0X")` además de su marcador de requisito. El marcador `owasp` se registra en la configuración de pytest del Bloque 1, junto a `req`, `llm` y `slow`.
- `traceability.py --check --strict` falla si alguna categoría se queda sin prueba ni etapa de CI declarada; `--check` solo falla si una prueba cita una categoría inexistente.
- Las pruebas de cada categoría son las que nombra la tabla de la Fase 7 (por ejemplo, `test_a01_idor_todas_las_rutas` o `test_un_texto_que_parece_una_formula_no_se_ejecuta`).
- Las pruebas de las categorías LLM que necesitan el modelo real llevan además el marcador `llm` y se ejecutan en la Fase 4, fuera de CI.
- `seguridad-ia` revisa y `qa-testing` automatiza.

## Consecuencias

- **Positivas:**
  - La cobertura OWASP se vigila en cada PR, no solo antes de la release.
  - Las tablas de la Fase 7 y el código quedan enlazados por nombre de prueba.
- **Negativas y mitigación:**
  - Una prueba puede existir y ser débil. Se mitiga con la revisión de `seguridad-ia` y de `revisor-codigo`.
  - Algunas categorías se cubren con una etapa de CI y no con una prueba de pytest: A03 y, en parte, A02 y A06. `traceability.py` las reconoce con una lista declarada de categorías y jobs de CI (Borja, 01/12/2026; ver «Categorías cubiertas por etapas de CI», más abajo).
  - El plan no dice de forma expresa si el marcador y `--check` cubren también LLM01 a LLM10. Los criterios de salida hablan de «ninguna categoría OWASP sin prueba». Hasta que Borja lo confirme, las pruebas LLM se escriben con sus nombres de la tabla y se recomienda marcarlas con `owasp("LLM0X")`.
- **Qué haría reconsiderarla:** una nueva edición de OWASP con otras categorías (se actualiza la lista que lee `traceability.py`), o que la trazabilidad se lleve a una herramienta externa.

## Categorías cubiertas por etapas de CI

Estado a 01/12/2026 (PR de limpieza tras el Bloque 4), según `.github/workflows/ci.yml`. Estas etapas no llevan marcador `owasp`; `traceability.py` las reconoce por la lista `CI_COVERAGE` (decisión más abajo).

| Categoría | Etapas de CI que la cubren | Qué falta |
|---|---|---|
| A03 Fallos en la cadena de suministro (toda) | `seguridad`: pip-audit, npm audit (`--audit-level=high`), Trivy sobre el repositorio (vulnerabilidades y secretos) y gitleaks. `imagen`: Trivy sobre la imagen. `lint · plataforma`: acciones fijadas por SHA, imágenes por digest y nunca `latest` (ADR-022). `uv sync --locked` y `npm ci` en todos los jobs: dependencias con huella del lock. | El job `sbom-y-auditoria` que cita el plan no existe todavía: no se genera SBOM. |
| A02 Configuración de seguridad incorrecta (en parte) | `seguridad`: Trivy `misconfig` sobre el Dockerfile (Trivy no analiza Docker Compose; el modelo de credenciales de Compose lo comprueba `check-compose-env.sh`); Semgrep con `p/dockerfile` y `p/github-actions`. `imagen`: «Sin root» y «Contenedores en marcha sin credenciales del propietario» (ADR-024). `lint · plataforma`: `kapataz_owner` solo en `kapataz-db` y `kapataz-migrate`. Con marcador: `test_security_headers.py`, `test_app_env_obligatorio.py` y `test_proxy_headers.py`. | ZAP baseline contra la app servida, que pide el plan (Fase 7). |
| A06 Diseño inseguro (en parte) | `lint · backend`: los contratos de import-linter que hacen cumplir el diseño (capas, el SDK de Anthropic solo en `infrastructure.llm`, `SanitizedPrompt` solo desde el seudonimizador, la API sin persistencia). `seguridad`: la regla propia de Semgrep contra `float` en `domain/billing` y sus casos. | Los escenarios Gherkin del plan (Parte II). |

Decisión (Borja, 01/12/2026): una lista declarada en `traceability.py`, `CI_COVERAGE`, como la de cobertura parcial (`PARTIAL_COVERAGE`). Cada entrada lleva la categoría, el id del job en `ci.yml` (la clave bajo `jobs:`, no su `name` visible), las etapas que la cubren y, si la cobertura es parcial, qué falta. Una categoría puede tener varias entradas, una por job.

- El informe la muestra aparte, junto a las categorías con prueba.
- `--strict` da una categoría por cubierta con esta lista solo si su job existe en `ci.yml`. La herramienta lee los ids de los jobs con un análisis mínimo del YAML, sin PyYAML: sigue usando solo la biblioteca estándar.
- `--check` falla si una entrada cita una categoría o un job que no existen, si no dice qué etapas la cubren o si `ci.yml` no se puede leer.
- Una entrada se cambia o se quita en el mismo PR que cambia su etapa en `ci.yml`.

Así A03 y A06 dejan de salir «sin prueba» sin inventar una prueba de pytest que no compruebe nada nuevo, y lo que falta en cada categoría sigue a la vista en el informe.

## Verificación

- `traceability.py --check` en CI (desde el Bloque 1) falla si una prueba cita una categoría inexistente; `--check --strict` falla además si una categoría no tiene prueba ni etapa de CI declarada.
- Prueba del propio `traceability.py`: con una suite de ejemplo sin prueba para A05, `--check --strict` devuelve error y `--check` no.
- Pruebas de `CI_COVERAGE` en `backend/tests/unit/tools/test_traceability.py`: una categoría cubierta por un job que existe pasa `--strict`; un job o una categoría inexistentes hacen fallar `--check`, y las entradas reales citan jobs de `ci.yml`.
- Criterio de salida de la verificación: «`traceability.py --check --strict` en verde: ningún requisito ni categoría OWASP sin prueba» (Parte II; hasta entonces el CI lanza `--check`).
