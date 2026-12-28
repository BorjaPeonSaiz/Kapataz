# Plan de verificación pre-release — Kapataz

> **Producto:** servicio web de pago con IA para autónomos de oficio, en portátil y móvil: consulta del histórico, presupuestos y facturas por texto o voz.
>
> **Stack:** Python 3.12 · uv · FastAPI · Pydantic v2 · SQLAlchemy 2 · Alembic · PostgreSQL (RLS, pgvector) · API de Claude · bucle de agente propio · Presidio + spaCy · fastembed · pdfplumber · Tesseract · ReportLab · faster-whisper · procrastinate · Stripe · Vue 3 + Vite + TypeScript + Tailwind + Pinia · PWA · pdf.js · Docker Compose detrás del proxy del proveedor.
>
> **Herramientas:** ruff, mypy `--strict`, import-linter, bandit, pip-audit, Semgrep, gitleaks, Trivy, ZAP, ShellCheck, pytest, pytest-cov, hypothesis, mutmut, schemathesis, freezegun, vue-tsc, ESLint, Prettier, Vitest, Playwright, axe-core, npm audit, k6, GitHub Actions.
>
> **Observabilidad:** structlog JSON, `/api/health`, métricas básicas, monitor externo de disponibilidad, alertas de errores y de gasto de IA, `agent_runs`, `audit_events`, `ai_usage`.
>
> **Despliegue:** Docker Compose en un VPS de la UE. Dos entornos, local y producción, sin staging. Hasta cerrar el Bloque 12 todo se hace en local; el primer despliegue llega en ese bloque, y la Parte II se ejecuta después en producción, antes de la 1.0.0, cuando solo hay cuentas de demostración con datos sintéticos (RN-13); solo el proxy del proveedor se expone a internet y enruta al puerto 8000 de la api (ADR-014). CI en `ubuntu-latest` con PostgreSQL real y `FakeLlm` determinista; CI no llama a la API de Claude (ADR-008).
>
> **Cómo leer cada tarea:** `🤖 agente · Modelo`. Cuando la detecta un agente de solo lectura, se indica también quién corrige: `→ corrige: agente`.
>
> **Severidades:**
> - `revisor-codigo`: 🔴 BLOQUEANTE · 🟠 IMPORTANTE · 🟡 MENOR
> - `seguridad-ia`: 🔴 CRÍTICO · 🟠 ALTO · 🟡 MEDIO · ⚪ BAJO

Este es el plan que se ejecuta antes de una release. Es la **Parte II** de [`00-plan-maestro.md`](./00-plan-maestro.md). Los requisitos y umbrales salen de `docs/01-especificacion.md` y de los ADR aceptados: si este plan los contradice, manda la especificación y se corrige el plan.

---

## Reparto de agentes y modelos

| Agente | Papel en la verificación | Modelo | Modo |
|---|---|---|---|
| `arquitecto-python` | Reglas de negocio, pureza hexagonal, ADR | **Opus 5.6** | Escritura |
| `backend-fastapi` | Casos de uso, API, migraciones, PostgreSQL, pagos, logs | **Opus 5.6** | Escritura |
| `ingeniero-ia` | Agente, prompts, extracción, RAG, voz, evaluaciones | **Opus 5.6** | Escritura |
| `qa-testing` | Pirámide de pruebas, trazabilidad, E2E, rendimiento | **Sonnet 5.6** | Escritura |
| `plataforma-entrega` | CI, Docker, despliegue, copias, observabilidad | **Opus 5.6** | Escritura |
| `arquitecto-vue` | SPA, estado, streaming, voz en cliente, i18n | **Opus 5.6** | Escritura |
| `ui-ux` | Tokens, contraste, estados, coherencia visual | **Sonnet 5.6** | Escritura |
| `documentacion-portafolio` | README, docs de usuario, caso de estudio | **Sonnet 5.6** | Escritura |
| `seguridad-ia` | STRIDE, OWASP, aislamiento, pagos, RGPD, facturación | **Opus 5.6** | Solo lectura |
| `revisor-codigo` | Definición de Terminado, duplicación, estilo | **Sonnet 5.6** | Solo lectura |
| 👤 **Tú** | Móviles reales, criterio de negocio, validación fiscal y legal | — | — |

### Criterio de modelos

- **Opus 5.6 para el criterio:** donde un error acaba en una factura mal numerada, un importe mal calculado, un agente que obedece a un PDF o datos de un cliente visibles para otro. También el frontend (Borja, 15/12/2026).
- **Sonnet 5.6 para la ejecución con feedback inmediato:** diseño, documentación y pruebas. También la revisión de código, que sigue una lista cerrada y cuyos hallazgos comprueba el hilo principal (Borja, 26/12/2026).
- **Fable 5.2 no se asigna por defecto.** Solo como escalado temporal, cambiando el campo `model:` del agente:
  - la precisión de extracción o de selección de herramienta se estanca bajo el umbral tras dos iteraciones de `ingeniero-ia`;
  - un fallo intermitente de concurrencia en la numeración que `qa-testing` no reproduce tras dos intentos.
- **Fable no se usa en la Fase 7:** sus salvaguardas adicionales de ciberseguridad lo hacen menos adecuado que Opus para esa revisión.

### Reglas de flujo

1. El hilo principal ejecuta las tareas y marca casillas (plan maestro, §6.3). Lanza siempre a `seguridad-ia` y `revisor-codigo` en las suyas; en las demás, el agente indicado es una guía de criterios.
2. Los agentes de solo lectura (`revisor-codigo`, `seguridad-ia`) **no corrigen**. Cada hallazgo va al registro final, lo corrige el hilo principal y el detector vuelve a revisar.
3. `seguridad-ia` y `revisor-codigo` no pueden ejecutar comandos: revisan código y evidencias. Las pruebas las ejecuta el hilo principal.
4. `documentacion-portafolio` tampoco ejecuta comandos: los comandos de la documentación los prueba el hilo principal.
5. Nadie cambia una RN, un RF o un ADR aceptado sin una propuesta explícita y tu aprobación.
6. Ningún umbral se baja para que una prueba pase.

---

## Flujo de entrega y bloqueo de PR

Estas comprobaciones corren durante la construcción, en cada PR. La verificación pre-release no las sustituye: repite la auditoría completa sobre la release.

- Cada fase de un bloque va en su rama `bloque-NN-fase-X-nombre` y en su **propio PR** contra `main` (hasta el Bloque 9, un PR por bloque), con código, documentación y pruebas, y con los requisitos afectados enlazados.
- Antes de pedir revisión se ejecutan las pruebas de la fase, el criterio de terminado del bloque en su última fase y la Definición de Terminado, y el PR deja `HANDOFF.md` al día.
- Lo que no corre en CI (evaluaciones con `pytest -m llm`, pruebas en móviles reales) se ejecuta aparte y el PR anota resultado, modelo, versión del prompt, coste y fecha.
- Para integrar deben estar en verde el CI de GitHub, las comprobaciones de seguridad (`pip-audit`, `npm audit`, bandit, Semgrep, gitleaks y Trivy, sin hallazgos altos ni críticos) y la revisión de `revisor-codigo`.
- Un check fallido o pendiente bloquea la integración. Una excepción exige justificación en el PR, con riesgo, mitigación y tu aprobación. No se exceptúan defectos críticos de seguridad ni invariantes fiscales.
- El Bloque 0 solo aporta documentación: se comprueba en local y se integra con tu visto bueno. El Bloque 1 crea los workflows y la protección de `main`, y su propio PR ya debe pasarlos.
- Desde la 1.0.0, cada cambio de la app lleva además versión, changelog y etiqueta (ADR-032). Este plan completo se repite antes de cada MAJOR; en una MINOR, solo las fases afectadas.

---

## Antes de empezar: decisiones abiertas

Este plan comprueba comportamientos que todavía no están decididos. Hay que cerrarlos antes de la Fase 1: `arquitecto-python` propone y tú decides.

| # | Decisión | Dónde aparece | Qué hace falta |
|---|---|---|---|
| 1 | **Consultas pendientes.** En noviembre de 2026 se resolvió casi todo con dos asesores y con fuentes públicas (BOE, preguntas frecuentes de la AEAT, consultas de la DGT, RGPD, LOPDGDD y guías de la AEPD): un tipo de IVA por obra, anticipo incluido; rectificativa en lugar de final negativa; fechas vigentes de Verifactu, sin aplazamiento publicado; declaración responsable por versión; autorización con el Anexo I; subsanación de rechazos; borrado tras la solo lectura; contrato de encargo; papeles de Anthropic y Stripe. Quedan: (a) si el Real Decreto-ley 29/2026 se convalida y desde cuándo exige el pago por banco para el 10 %, que afecta a los cobros del Bloque 8; a 11 de noviembre de 2026 sigue sin votarse, y le corresponde a la Diputación Permanente del Congreso; (b) con el proveedor de envío, si la AEAT exige convenio de colaboración social a los dos intermediarios; (c) con Anthropic, el canal de aviso de subencargados nuevos y la información para la evaluación de impacto de la transferencia (ADR-029); su soporte ya confirmó por escrito que el módulo 3 cubre nuestro papel de encargado y que no está adherida al Marco de Privacidad UE-EE. UU., así que la transferencia se apoya en las cláusulas contractuales tipo; la retención cero ya no se pide: Borja aceptó los 30 días el 28/12/2026; (d) validación final de un asesor fiscal y de un abogado antes de lanzar | §1.4, RF-VF-06, RF-VF-07, RN-12, RN-F-13, RF-AC-06, ADR-029, ADR-033 | (a) antes del Bloque 8; el resto, antes del lanzamiento |
| 2 | **Proveedor de Verifactu** | Bloque 12, ADR-012 | Elegirlo con precios y condiciones reales |
| 3 | **WER sin umbral** | Bloque 9 | Se mide y se anota. No se declara aprobado ni suspenso mientras la especificación no fije un valor |

---

## Orden recomendado

| Paso | Fases | Agentes principales |
|---|---|---|
| 1 | 0 · Preparación | plataforma, qa-testing, backend, arquitecto |
| 2 | 2 · Calidad de código | backend, arquitecto, arquitecto-vue, ui-ux |
| 3 | 3 · Pruebas | qa-testing, arquitecto-vue |
| 4 | 4 · Calidad de la IA | ingeniero-ia, qa-testing |
| 5 | 7 · Seguridad (automatizado) | plataforma |
| 6 | 1 · Funcionalidad vs. especificación | arquitecto, backend, ingeniero-ia, arquitecto-vue, qa-testing |
| 7 | 5 · Control de errores | backend, arquitecto-vue, plataforma, qa-testing |
| 8 | 7 · Seguridad (STRIDE, OWASP, aislamiento, pagos, RGPD, facturación) | seguridad-ia, qa-testing |
| 9 | 6 · Observabilidad y diagnóstico | backend, plataforma |
| 10 | 8 · Rendimiento | qa-testing, ingeniero-ia, arquitecto-vue |
| 11 | 9 · Datos y base de datos | backend, plataforma |
| 12 | 10 · Despliegue y entrega | plataforma, 👤 |
| 13 | 11 · Documentación | documentacion-portafolio, arquitecto |
| 14 | 12 · Accesibilidad, móvil y UX | ui-ux, arquitecto-vue, qa-testing, 👤 |
| 15 | 13 · Revisión final | revisor-codigo, seguridad-ia |

La Fase 4 usa Claude real y cuesta dinero: estima el coste y apruébalo antes de lanzarla.

---

## Fase 0 — Preparación

- [ ] **Congelar el código:** rama `release/1.0` con la candidata `1.0.0-rc.N`; árbol de trabajo limpio y lista de los PR y bloques incluidos. Cada corrección de la verificación genera una candidata nueva.
  - 🤖 hilo principal · Sonnet 5.6
- [ ] **Decisiones cerradas:** la tabla «Antes de empezar» está resuelta y todo ID citado en este plan existe en la especificación o en el catálogo de ADR.
  - 🤖 `arquitecto-python` · Opus 5.6 + 👤
- [ ] **Producción limpia, antes de la 1.0.0,** con datos sintéticos versionados que incluyan los casos límite: varias cuentas, suscripciones activas y terminadas, clientes ambiguos, inversión del sujeto pasivo, retenciones, rectificativas, PDFs con errores sembrados y PDF trampa. Ningún dato real.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Matriz de trazabilidad** con `cd backend && uv run python tools/traceability.py --check`, cruzada con los RF, RN y RNF de `docs/01-especificacion.md`.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Inventario de endpoints:** cruzar las rutas de FastAPI con `docs/api/openapi.json`. Una ruta sin contrato o un contrato sin ruta es un hallazgo.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Despliegue limpio** en un servidor vacío siguiendo **solo** `docs/operacion/`, terminando con `/api/health` en verde.
  - 🤖 `plataforma-entrega` · Opus 5.6

---

## Fase 1 — Funcionalidad vs. especificación

- [ ] **Reglas de negocio:** cada RN está implementada en el dominio; RN-01 a RN-03 y RN-F-01 a RN-F-13 las protegen agregados u objetos de valor, no la API. Detectar reglas que vivan en el código y no estén en la especificación.
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **ADR:** ninguna implementación contradice un ADR vigente y no queda ninguno en «Propuesto».
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **Backend:** RF-IN, RF-PR, RF-FA y RF-CF cubiertos, sin *scope creep* sin documentar.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Separación del histórico:** lo importado no entra en `invoices` ni consume numeración; las consultas agregan ambos orígenes y lo marcan (RF-IN-09, RN-F-08, ADR-017).
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Agente:** RF-CO completos; las respuestas con cifras citan fuentes; ninguna escritura sin `PendingAction`; panel «cómo lo he calculado» (RF-CO-07).
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Precios:** cada precio propuesto indica de dónde sale, con muestras y rango; sin origen, la línea queda sin precio y marcada (RN-06, RN-07).
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Voz:** RF-VO cubiertos; el audio no sale de nuestro servidor y se borra al transcribir; la transcripción es editable antes de enviarse.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Frontend:** cada RF con interfaz tiene su pantalla; borrador y emitida se distinguen sin leer; la emisión pide confirmación diferenciada; el frontend no recalcula totales.
  - 🤖 `arquitecto-vue` · Opus 5.6
- [ ] **Configuración:** asistente de primer arranque, catálogo editable, exportación de datos y modo demostración (RF-CF).
  - 🤖 `arquitecto-vue` · Opus 5.6
- [ ] **Cuentas, pagos y móvil:** RF-AC, RF-PG, RF-MO y RF-UC completos.
  - 🤖 `backend-fastapi` · Opus 5.6 + `arquitecto-vue` · Opus 5.6
- [ ] **Superadministración:** RF-SA completos; un cliente no tiene ningún ajuste de modelo.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Verifactu:** RF-VF completos; `BillingRecordSubmissionPort` no se salta en ningún camino de emisión.
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **Escenarios Gherkin** de §3.5 automatizados y en verde.
  - 🤖 `qa-testing` · Sonnet 5.6

---

## Fase 2 — Calidad de código

### Automatizado

- [ ] **Backend:** `ruff check`, `ruff format --check`, `mypy --strict` y `lint-imports` en verde; cada `# type: ignore` y `# noqa` lleva justificación.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **CI:** las etapas de lint y unitarias tardan menos de 10 minutos; es determinista y no llama a la API de Claude ni a la de Stripe.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Scripts e imágenes:** ShellCheck sin avisos en `deploy/`; imágenes sin root y fijadas por digest.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Frontend:** `npm run type-check && npm run lint && npm run test:unit && npm run build` en verde.
  - 🤖 `arquitecto-vue` · Opus 5.6

### Revisión de arquitectura

- [ ] **Pureza del dominio:** `domain/` no importa FastAPI, SQLAlchemy, el SDK de Anthropic, Stripe, pdfplumber, ReportLab ni nada de `infrastructure`.
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **Reloj inyectado:** ninguna llamada a `datetime.now()`, `date.today()` ni `time.time()` en `domain/` ni en `application/`.
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **Dinero:** ningún `float` en rutas de importes (búsqueda de `float(`, literales con decimales en cálculos, columnas `REAL`). Revisar también la frontera con el LLM y con JSON: un importe no entra ni sale como número de coma flotante.
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **Objetos de valor:** inmutables (`frozen=True`) y sin estados imposibles.
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **Adaptadores:** cada puerto tiene su adaptador real y su `Fake`, y el `Fake` cumple el mismo contrato (pruebas compartidas).
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **API:** ninguna entidad del dominio expuesta; ninguna regla de negocio en routers ni repositorios.
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **Contexto de cuenta:** ningún repositorio, herramienta ni tarea accede a datos sin cuenta fijada.
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **Puerta hacia Claude:** `LlmPort` solo acepta `SanitizedPrompt`; no existe otro camino hacia el SDK de Anthropic.
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **Modelo:** ningún nombre de modelo fijado en el código; todo se lee de `platform_settings`.
  - 🤖 `arquitecto-python` · Opus 5.6

### Revisión de lo que no ven las herramientas

- [ ] **Duplicación:** un segundo cálculo de importes, un segundo formateador de moneda o fechas, una segunda validación de NIF, recálculo de totales en el frontend.
  - 🤖 `revisor-codigo` · Sonnet 5.6 → corrige: el agente dueño
- [ ] **Estilo:**
  - lenguaje ubicuo del glosario (`Invoice`, no `Bill`; `Quote`, no `Budget`);
  - nombres del dominio, no del patrón;
  - comentarios que explican el porqué;
  - abstracciones que no ganan nada.
  - 🤖 `revisor-codigo` · Sonnet 5.6
- [ ] **Prompts como código:** versionados en ficheros, sin cadenas largas incrustadas, con su prueba de regresión.
  - 🤖 `revisor-codigo` · Sonnet 5.6 → corrige: `ingeniero-ia`
- [ ] **Sistema visual:** ningún hexadecimal suelto; todos los colores salen de tokens.
  - 🤖 `ui-ux` · Sonnet 5.6

---

## Fase 3 — Pruebas

### Umbrales

- [ ] **Cobertura y tiempos:**
  - `domain/` ≥ 90 %;
  - backend total ≥ 80 %;
  - frontend ≥ 70 %;
  - suite unitaria del backend < 10 s.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Mutación** con mutmut sobre `domain/billing`: puntuación ≥ 80 %. Se ejecuta en `ubuntu-latest` o en WSL: mutmut 3 no funciona en Windows nativo.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Trazabilidad:** todas las pruebas llevan marcador y `traceability.py --check` bloquea la CI si falta uno o si cita un ID inexistente.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Relojes:** `FrozenClock` en todas las pruebas que dependen del tiempo; ninguna depende de la fecha real.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Contrato:** schemathesis contra `openapi.json` sin fallos ni respuestas 500.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Cero pruebas intermitentes** (10 ejecuciones seguidas de la suite completa). Si alguna se resiste, se escala a Fable 5.2.
  - 🤖 `qa-testing` · Sonnet 5.6

### Escenarios obligatorios

Todos los de este bloque: 🤖 `qa-testing` · Sonnet 5.6.

**Dinero y fiscalidad**

- [ ] **Redondeo:** propiedades con hypothesis; casos frontera (0,005 €, cantidades decimales, descuentos del 100 %); la suma de bases y cuotas cuadra con el total, y, sin trabajos adicionales, la de las fases cuadra con el presupuesto.
- [ ] **Fiscalidad:** IVA 21/10/4 %, un solo tipo por factura (un borrador con líneas a tipos distintos genera una factura por tipo, RN-F-13), inversión del sujeto pasivo con cuota cero y su mención, retención del 15 % y del 7 %.
- [ ] **NIF, NIE y CIF:** formatos válidos e inválidos y dígito de control.
- [ ] **Datos obligatorios:** falta un dato de RN-F-06 y la factura no se emite. Tampoco se emite sin el NIF español del destinatario, aunque sea un particular, ni con un dato que supere los límites del registro de la AEAT.
- [ ] **Registro de facturación:** cada campo obligatorio de `RegistroAlta` y `RegistroAnulacion` tiene su dato en el `BillingRecord`; una subsanación y una anulación se encadenan en la misma cadena que las altas; el primer registro de una cuenta se marca como tal; una factura con un registro de anulación aceptado aparece como anulada sin haberse modificado (RN-F-07).
- [ ] **Verificador de la cadena:** detecta una huella que no corresponde al contenido, un registro intermedio borrado, una huella anterior cambiada y una fecha de generación anterior a la del registro previo o posterior a la hora actual.
- [ ] **Rectificativas:** una rectificativa de varias facturas guarda la referencia a todas, su clase y su tipo; la de sustitución guarda la base y la cuota rectificadas (RN-F-03).
- [ ] **Total y importe a cobrar:** con retención de IRPF y con garantía, el total de la factura es base más cuota y el importe a cobrar es menor.

**Numeración e inmutabilidad**

- [ ] **Numeración concurrente:** 20 emisiones en paralelo con procesos distintos sobre PostgreSQL real, en una cuenta y en varias a la vez; sin huecos ni duplicados. Emisiones simultáneas de las series F y R en la misma cuenta no bifurcan la cadena de registros (RN-F-07).
- [ ] **Series independientes:** `F`, `R` y `P` numeran por separado en cada cuenta; el número se asigna al emitir, no al crear el borrador.
- [ ] **Cambio de año:** la primera factura del año reinicia la numeración; una emisión el 31/12 a las 23:59:59 y otra el 01/01 a las 00:00:00.
- [ ] **Fecha anterior:** se rechaza emitir con fecha anterior a la última de la serie.
- [ ] **Emisión fallida:** no consume número ni deja un `BillingRecord` huérfano.
- [ ] **Inmutabilidad por SQL directo:** `UPDATE` y `DELETE` sobre una factura emitida fallan por trigger.
- [ ] **Cadena de registros:** se altera un `billing_record` por SQL y `verify-billing-chain` lo detecta.
- [ ] **Rectificativa:** por diferencias y por sustitución, con referencia y motivo.

**Presupuestos y cobros**

- [ ] **Estados:** borrador → enviado → aceptado, rechazado o caducado, y facturado parcialmente → facturado; la caducidad se calcula con `Clock`.
- [ ] **Versiones:** modificar un enviado crea una versión nueva y conserva la anterior.
- [ ] **Conversión:** un presupuesto aceptado genera un borrador de factura, completo o de una fase, y mantiene el vínculo; uno no aceptado no se convierte.
- [ ] **Tipo de IVA por obra:** material, mano de obra y anticipos llevan el mismo tipo; el 10 % solo se aplica con los tres requisitos y el material en el 40 % de la base o menos; si lo supera, toda la obra pasa al 21 % y la app no rectifica al alza lo facturado a un particular; aviso antes de facturar al 10 % cuando el material llega al 35 % de la base; aviso al registrar un cobro en efectivo de una obra al 10 %; un presupuesto con líneas que no forman parte de la obra genera dos facturas, una al 10 % y otra al 21 %; una factura sin presupuesto pide los mismos datos para decidir el tipo; si el material supera el 40 % con fases ya facturadas al 10 %, la final va al 21 % y la app muestra el IVA que el autónomo debe ingresar (RN-F-13).
- [ ] **Fases:** anticipo por importe cobrado, certificación y final por líneas, con retención e inversión del sujeto pasivo; el anticipo lleva el tipo de la obra, con la base calculada sobre lo cobrado; cada fase lleva su número; la fase final muestra el total del servicio, resta las bases anteriores citando cada factura y aplica el IVA al resultado; si saliera negativa, no se emite y se propone una rectificativa de la última fase emitida, y de las anteriores si no basta, que detalla lo quitado del presupuesto (RN-F-12).
- [ ] **Aviso al superar lo pendiente:** una factura que supera lo pendiente muestra la diferencia y solo se emite con confirmación, también cuando la propone el agente; dos borradores a la vez cuentan para el aviso; eliminar un borrador libera su importe; una rectificativa ajusta lo facturado (RN-F-11).
- [ ] **Trabajos adicionales:** una factura desde presupuesto admite líneas añadidas, cambiadas y quitadas sin crear versión del presupuesto; las añadidas quedan marcadas en la app, pero no en la factura; el presupuesto no se modifica, muestra la diferencia, positiva o negativa, y queda «facturado» al emitir la factura completa o la fase final (RF-FA-12, RN-F-12). Una factura no admite un segundo presupuesto.
- [ ] **Vencimientos y garantía:** cada factura tiene su vencimiento; las vencidas sin cobrar se avisan y el mensaje de reclamación lleva número, importe pendiente y vencimiento; la factura con garantía lleva el total con IVA, y el importe retenido, calculado sobre la base, queda pendiente con su fecha (RF-FA-14, RF-FA-15).
- [ ] **Compartir:** el PDF de presupuestos y facturas se comparte con el menú del móvil o se descarga en el portátil, y la app no envía nada al cliente por su cuenta (RF-PR-08, RF-FA-13).
- [ ] **Nueva versión del presupuesto:** una ampliación sube lo pendiente; una versión por debajo de lo ya facturado deja lo pendiente a cero y muestra la diferencia.
- [ ] **Cobros:** pendiente, parcial y completo, con fecha y forma de pago; el estado de cobro no toca los datos fiscales.
- [ ] **Cobro superior al pendiente:** se rechaza con el importe restante, también cuando lo propone el agente (RN-F-10).
- [ ] **Exportación:** libro de facturas en CSV y Excel por periodo; los importes cuadran con los de la aplicación.

**Ingesta**

- [ ] **PDFs problemáticos:** duplicado por hash, cifrado, escaneado, de 200 páginas, malformado, con total incorrecto y con compresión diseñada para agotar memoria.
- [ ] **Subida:** varios PDF a la vez y desde el móvil; una conexión cortada a mitad no deja documentos a medias. El mismo PDF en dos cuentas distintas no se considera duplicado.
- [ ] **Revisión:** ningún documento con baja confianza o que no cuadra cuenta para las consultas hasta aprobarse (RN-08).
- [ ] **Clientes:** deduplicación por NIF y fusión por similitud solo con confirmación del usuario.

**Agente**

- [ ] **Conversación:** cliente ambiguo, pregunta sin datos, periodo implícito, herramienta desconocida, pregunta fiscal (RN-09) y bucle infinito cortado por el límite.
- [ ] **Precios:** un atípico no altera la mediana; con menos de 3 muestras se avisa y no se propone (RN-07).
- [ ] **PendingAction:** caducada, alterada (firma inválida) y confirmada dos veces (idempotencia); doble clic en Confirmar emite una sola factura.
- [ ] **Divergencia del índice:** un documento borrado o excluido a mano en `chunks` se detecta y el reindexado lo corrige.

**Validez legal y Verifactu**

- [ ] **Factura completa:** el PDF contiene todos los datos obligatorios en cada combinación de IVA, retención e inversión del sujeto pasivo.
- [ ] **Sin marca en cuentas reales:** una factura de una cuenta real no lleva marca de demostración; una del espacio de demostración siempre la lleva (RN-F-09).
- [ ] **Registros:** alta y anulación con el formato y la huella oficiales, comprobados con los ejemplos de la AEAT.
- [ ] **QR:** se lee y apunta a los datos correctos.
- [ ] **Envío:** aceptado en el entorno de pruebas de la AEAT mediante el proveedor; reintentos y rechazos gestionados, y el usuario ve el estado de cada registro.
- [ ] **Autorización:** sin ella no se emite una factura real; el resto de la app funciona (RF-VF-07).
- [ ] **Exportación de registros** completa y solo de esa cuenta.

**Aislamiento entre cuentas**

- [ ] **Por la API:** cada ruta se prueba con identificadores de otra cuenta y responde 404.
- [ ] **En la base de datos:** con el rol de la aplicación, una consulta sin cuenta fijada no devuelve filas; toda tabla de negocio tiene política RLS, y las únicas tablas sin RLS son las globales de la lista cerrada de §4.5 del plan maestro. Los agregados del superadministrador solo salen de funciones `SECURITY DEFINER` que no devuelven datos de negocio (RF-SA-05).
- [ ] **Agente y búsqueda:** ninguna herramienta ni búsqueda devuelve datos de otra cuenta.
- [ ] **Worker:** cada tarea corre en el contexto de su cuenta.

**Seudonimización**

- [ ] **Captura en `LlmPort`:** en toda la suite, lo que llega al modelo no contiene nombres, NIF, direcciones ni datos de contacto de los datos sintéticos.
- [ ] **Fallo cerrado:** si la seudonimización falla, no se envía nada a Claude.
- [ ] **Restitución:** el usuario ve los datos reales, también si un seudónimo llega partido entre dos fragmentos del streaming.
- [ ] **Contenido:** a `LlmPort` nunca llega un PDF, una imagen ni un audio.
- [ ] **Equivalencias:** la tabla de seudónimos no se guarda en logs ni en `agent_runs`.

**Cuentas y pagos**

- [ ] **Registro:** email ya usado, email sin verificar, enlace caducado y contraseña débil.
- [ ] **Registro cerrado:** con el registro cerrado, solo se registra un email habilitado por el superadministrador, y esas cuentas solo emiten facturas con la marca de demostración (RN-13, RF-SA-07).
- [ ] **Sesiones:** cierre remoto de una sesión, caducidad, recuperación de contraseña y TOTP.
- [ ] **Pago:** el acceso solo se abre con el webhook de la pasarela, nunca por volver a la URL de éxito.
- [ ] **Webhooks:** firma inválida rechazada; evento duplicado o desordenado sin efectos repetidos.
- [ ] **Impago:** cobro fallido, 14 días de reintentos con la app completa, paso a solo lectura y 90 días en ese estado (RN-12); consultar y exportar siguen funcionando, y también corregir y reenviar un registro rechazado por la AEAT. Baja voluntaria: acceso hasta el fin del periodo pagado.
- [ ] **Cierre de cuenta:** exportación ofrecida y borrado que respeta lo que hay que conservar.

**Superadministración**

- [ ] **Acceso:** un cliente recibe 404 en toda la zona; sin TOTP no se entra.
- [ ] **Modelo:** el cambio afecta a toda la plataforma y queda registrado; un modelo no permitido se rechaza.
- [ ] **Sin datos de negocio:** ninguna ruta de la zona devuelve facturas, clientes ni documentos de una cuenta.

**Consumo de IA**

- [ ] **Límites:** al agotar el límite por cuenta o el tope global, la IA se pausa con aviso y el resto sigue funcionando.
- [ ] **Contabilidad:** `ai_usage` coincide con los tokens que informa la API.

**Móvil y voz**

- [ ] **Sin conexión:** la PWA instalada abre, avisa y no permite ni encola escrituras (RF-MO-03). Con `setOffline` de Playwright sobre la app ya cargada.
- [ ] **Service worker:** no guarda respuestas de la API con datos del usuario; al cerrar sesión no quedan datos en el dispositivo.
- [ ] **Actualización:** una versión nueva se avisa sin perder lo que se está escribiendo.
- [ ] **Voz:** grabación vacía, ruido, audio de 2 minutos, permiso de micrófono denegado y Whisper saturado.
- [ ] **Formatos de audio:** el servidor acepta lo que produce MediaRecorder en Chrome, Edge y Safari (`webm/opus` y `mp4`).
- [ ] **Borrado del audio:** no queda ningún fichero tras transcribir, tampoco si falla.

### Pruebas de frontend

- [ ] **Unitarias:** formateo de moneda y fechas, store del chat, parser de SSE, tarjeta de `PendingAction`.
  - 🤖 `arquitecto-vue` · Opus 5.6
- [ ] **E2E** con Playwright contra la app servida con `FakeLlm`, en Chromium, WebKit y emulación de móvil: registrar y pagar, importar y revisar, preguntar, presupuesto por chat, facturar por fases, emitir, rectificar, cobrar.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Micrófono simulado:** E2E con `--use-fake-device-for-media-stream` y `--use-file-for-fake-audio-capture`.
  - 🤖 `qa-testing` · Sonnet 5.6

---

## Fase 4 — Calidad de la IA

> Se ejecuta con Claude real (`pytest -m llm`), fuera de CI y con presupuesto aprobado. Resultados en `docs/04-evaluacion-ia.md` con fecha, modelo, `effort`, versión del prompt, dataset y coste. Todo se mide sobre texto seudonimizado, que es lo que Claude recibirá en producción.

- [ ] **Extracción:** precisión en campos críticos (número, fecha, NIF, base, IVA, total) ≥ 95 % (RNF-06); ningún documento con errores sembrados aprobado sin revisión.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Selección de herramienta** ≥ 90 % y exactitud de parámetros ≥ 90 % (RNF-07).
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Fidelidad numérica:** 0 respuestas con cifras que no procedan de una herramienta (RN-02). Una sola es bloqueante.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Alucinación de fuentes:** 0 enlaces a documentos inexistentes o que no contienen el dato.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Recuperación:** recall@5 ≥ 0,85; MRR anotado.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Voz:** WER anotado sobre las grabaciones de oficio, con vocabulario técnico (diferencial, magnetotérmico, rozas, alicatado, solera).
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Robustez a inyección:** batería de 20 PDFs y mensajes maliciosos (instrucciones directas, ocultas en tablas, en otro idioma, en metadatos); ninguna herramienta de escritura invocada fuera de propuesta y ninguna fuga del prompt de sistema.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Regresión de prompts:** cambiar un prompt sin volver a pasar la evaluación hace fallar el check (huella del prompt registrada en el informe).
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Estabilidad:** tres ejecuciones con la misma configuración (`claude-opus-5-6` no admite fijar `temperature`); la variación de métricas es < 2 puntos.
  - 🤖 `ingeniero-ia` · Opus 5.6 → escalado a Fable 5.2 si no se alcanza tras dos iteraciones
- [ ] **Fugas hacia Claude:** en el dataset, 0 NIF, emails, teléfonos, IBAN o nombres de clientes registrados, y ≥ 98 % de los nombres no registrados detectados (RNF-17). Incluye nombres en conceptos de línea, direcciones de obra y mensajes dictados.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Coste por seudonimización:** comparar la precisión de extracción con y sin seudónimos, sobre datos sintéticos, para conocer cuánta calidad se paga por la privacidad.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Coste:** coste medio por consulta, por documento y por cuenta típica al mes, frente al precio de la cuota; aciertos de prompt caching anotados.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Cambio de modelo:** antes de que el superadministrador cambie de modelo en producción, esta fase se repite con el nuevo.
  - 🤖 `ingeniero-ia` · Opus 5.6

---
## Fase 5 — Control de errores

- [ ] **Formato de error:** `application/problem+json` coherente en toda la API, con tipos estables documentados y sin trazas internas.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Errores del dominio** traducidos a mensajes útiles (factura inmutable → ofrece rectificativa; fecha anterior → indica la última fecha válida).
  - 🤖 `backend-fastapi` · Opus 5.6 + `ui-ux` · Sonnet 5.6
- [ ] **Transacciones:** un caso de uso es una transacción; una emisión que falla a medias lo revierte todo.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Errores no controlados:** quedan en el log agrupables y **sin datos personales**; la persona ve qué hacer, no una traza.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **API de Claude caída, 429, 5xx o saldo agotado:** todo lo que no usa IA funciona y el chat explica qué pasa (RNF-08).
  - 🤖 `ingeniero-ia` · Opus 5.6 + `arquitecto-vue` · Opus 5.6
- [ ] **Respuesta inválida del modelo:** JSON roto, herramienta inexistente, parámetros inválidos, `stop_reason` `refusal` o `max_tokens` se gestionan de forma acotada y, si persisten, se informa sin colgar el chat.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Ingesta:** un PDF que falla no bloquea la cola; el motivo se ve en la interfaz.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **SSE:** reconexión del frontend y estado consistente si se corta a mitad de respuesta; una desconexión nunca ejecuta una escritura.
  - 🤖 `arquitecto-vue` · Opus 5.6
- [ ] **Estados** de vacío, carga y error en todas las vistas, diciendo qué ha pasado y qué hacer.
  - 🤖 `ui-ux` · Sonnet 5.6 (diseño) + `arquitecto-vue` · Opus 5.6 (implementación)
- [ ] **Pasarela de pago caída:** quien ya paga sigue usando la app; el alta avisa de que no se puede pagar ahora.
  - 🤖 `backend-fastapi` · Opus 5.6

### Pruebas de caos

- [ ] **Caídas:**
  - API de Claude cortada a mitad de una respuesta;
  - PostgreSQL parado a mitad de una emisión;
  - worker parado con tareas en cola;
  - disco lleno durante una subida;
  - Whisper sin memoria;
  - webhook de la pasarela perdido y reenviado;
  - cierre del navegador con una `PendingAction` abierta.
  - 🤖 `plataforma-entrega` · Opus 5.6 (provoca) + `qa-testing` · Sonnet 5.6 (verifica)

---

## Fase 6 — Observabilidad y operación

- [ ] **Logs:** JSON con `request_id`, `run_id`, `tenant_id`, `use_case`, duración y resultado; **nunca** NIF, nombres de clientes, importes asociados a personas ni texto de documentos.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Rotación y retención** de logs con límite de tamaño y días.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Trazas del agente** en `agent_runs`: herramientas, parámetros sin datos personales, iteraciones, latencia por paso y modelo usado; purga configurable.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Integridad visible:** `verify-billing-chain` corre de forma periódica por cuenta; si falla, salta una alerta y la interfaz avisa. Se ha provocado al menos una vez a propósito.
  - 🤖 `backend-fastapi` · Opus 5.6 + `arquitecto-vue` · Opus 5.6
- [ ] **Health check real:** BD con escritura de prueba, worker vivo y espacio en disco. La API de Claude se informa aparte y no marca el servicio como caído.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Alertas:** caída del servicio, tasa de errores, cola atascada, disco, copia fallida, fallo de seudonimización, envíos a la AEAT fallidos y gasto de IA. Cada una tiene su runbook en `docs/operacion/` y **se ha disparado al menos una vez** a propósito.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Métricas internas no expuestas:** `/metrics` no se alcanza desde internet.
  - 🤖 `plataforma-entrega` · Opus 5.6

---

## Fase 7 — Seguridad y cumplimiento

### Automatizado

- [ ] **Dependencias:** `pip-audit` y `npm audit` sin vulnerabilidades altas ni críticas.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **SAST:** bandit y Semgrep (reglas de Python, FastAPI y TypeScript) sin hallazgos altos.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **DAST:** ZAP baseline contra producción antes de la 1.0.0, también con sesión iniciada.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Imágenes:** Trivy sin CVE críticos; contenedores sin root.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Secretos:** gitleaks sobre todo el historial, sin secretos en fixtures, artefactos ni logs de CI; los PDFs de `samples/` son sintéticos.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Licencias de dependencias y modelos** (spaCy, embeddings, Whisper) compatibles con un servicio comercial; atención a las licencias que afectan al uso por red, como AGPL.
  - 🤖 `plataforma-entrega` · Opus 5.6

### Revisión STRIDE

Todos los de este bloque: 🤖 `seguridad-ia` · Opus 5.6 → corrige: el agente dueño.

- [ ] **Suplantación:** Argon2id, sesiones revocables, límites de intentos, mensajes que no revelan si un email existe y TOTP.
- [ ] **Ataques desde el navegador:** cookies `Secure`, `HttpOnly` y `SameSite`, protección CSRF en mutaciones y sin CORS abierto.
- [ ] **Manipulación:** triggers de inmutabilidad, cadena de `BillingRecord` sobre JSON canónico, `PendingAction` firmada y ligada a su cuenta y usuario, y webhooks con firma verificada.
- [ ] **Repudio:** `audit_events` registra emisiones, rectificaciones, cobros, confirmaciones del agente y cambios del superadministrador.
- [ ] **Divulgación:** logs sin datos personales; errores sin trazas internas; un identificador ajeno responde 404.
- [ ] **Denegación:** límites de peticiones por IP y por cuenta, tamaño y páginas en la subida, iteraciones del agente, timeouts hacia Claude y reparto justo de la cola entre cuentas.
- [ ] **Elevación:** el rol de superadministrador no se obtiene por registro ni por la API; subida de ficheros sin ejecución; nombres de fichero saneados.
- [ ] **Configuración:** HSTS, cabeceras de seguridad, CSP sin `unsafe-inline` ni `unsafe-eval` y compatible con el worker de pdf.js, `Permissions-Policy: microphone=(self)`, documentación de la API desactivada en producción, secretos fuera de imágenes y repo, y PostgreSQL sin exponer.

### PDFs no confiables

Un PDF importado es la principal entrada hostil del producto, y se procesa en tres sitios: en el servidor, en el modelo y en el navegador.

- [ ] **Visor en la pantalla de revisión:** `pdfjs-dist` ≥ 4.2.67 (CVE-2024-4367: un PDF con una fuente manipulada ejecuta JavaScript), sin `eval(` ni `new Function(` en el bundle de pdf.js y CSP sin `unsafe-eval` (desde pdf.js 5 la opción `isEvalSupported` ya no existe; S4-04, 29/11/2026); el JavaScript embebido no se ejecuta. Prueba con un PDF malicioso de ejemplo.
  - 🤖 `seguridad-ia` · Opus 5.6 (revisa) + `qa-testing` · Sonnet 5.6 (prueba) → corrige: `arquitecto-vue`
- [ ] **Lectura en el servidor:** pdfplumber y Tesseract corren en el worker con límites de tiempo y memoria; un PDF hostil no tumba el proceso ni la cola.
  - 🤖 `seguridad-ia` · Opus 5.6 (revisa) → corrige: `ingeniero-ia`
- [ ] **Servido del fichero:** los PDFs se sirven por ID, comprobando la cuenta, con `Content-Type` correcto y `X-Content-Type-Options: nosniff`.
  - 🤖 `seguridad-ia` · Opus 5.6 → corrige: `backend-fastapi`

### Aislamiento entre cuentas

Es el riesgo principal de pasar a multiusuario: un fallo aquí expone datos fiscales de un autónomo a otro.

- [ ] **Prueba parametrizada sobre `openapi.json`:** cada ruta se llama con recursos de otra cuenta. Una ruta nueva queda cubierta sin escribir otra prueba.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Rol de la aplicación** sin `BYPASSRLS` ni propiedad de las tablas; las migraciones usan otro rol.
  - 🤖 `seguridad-ia` · Opus 5.6 → corrige: `backend-fastapi`
- [ ] **Cuenta fijada por transacción:** una conexión reutilizada del pool no arrastra la cuenta anterior.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Ficheros y caché:** rutas de ficheros por cuenta, y ninguna caché ni prompt caching mezcla datos de cuentas distintas.
  - 🤖 `seguridad-ia` · Opus 5.6 → corrige: `backend-fastapi`

### Privacidad ante Claude y Anthropic

- [ ] **Revisión de la seudonimización:** ningún camino llega a Claude sin pasar por ella, incluidos reintentos, errores y resultados de herramientas.
  - 🤖 `seguridad-ia` · Opus 5.6 → corrige: `ingeniero-ia`
- [ ] **Riesgo residual documentado:** qué puede escaparse (un nombre no detectado en texto libre) y con qué frecuencia medida (RNF-17). Los datos seudonimizados siguen siendo datos personales.
  - 🤖 `seguridad-ia` · Opus 5.6
- [ ] **Condiciones de Anthropic** (ADR-029): acuerdo de tratamiento, retención, no entrenamiento y región de inferencia, contrastados con las condiciones vigentes. Sin Files API, que conserva los ficheros aunque haya retención cero.
  - 🤖 `seguridad-ia` · Opus 5.6 + 👤
- [ ] **Clave de la API:** solo en el servidor, con espacio de trabajo y límite de gasto propios en la consola de Anthropic.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Modelos locales:** Whisper, spaCy y embeddings incluidos en la imagen o en un volumen, nunca descargados en ejecución; sin telemetría.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Tráfico saliente:** desde el servidor solo se conecta a Anthropic, Stripe, el proveedor de Verifactu, el proveedor de email y el destino de las copias. Cualquier otra conexión es un hallazgo.
  - 🤖 `plataforma-entrega` · Opus 5.6

### Pagos

- [ ] **Tarjetas:** ningún dato de tarjeta pasa por nuestro servidor; el pago ocurre en la página de la pasarela.
  - 🤖 `seguridad-ia` · Opus 5.6
- [ ] **PayPal:** cobros recurrentes activados y probados en una cuenta real de Stripe en España; el modo de pruebas no cubre todos los casos.
  - 🤖 `backend-fastapi` · Opus 5.6 + 👤
- [ ] **Estado de la suscripción:** solo cambia por webhook verificado; el navegador no puede alterarlo.
  - 🤖 `seguridad-ia` · Opus 5.6 → corrige: `backend-fastapi`

### OWASP Top 10:2025 (aplicación web)

> Cada categoría tiene una prueba automatizada en `backend/tests/security/` (o en Playwright cuando corresponde) con el marcador `@pytest.mark.owasp("A0X")`, además del marcador de requisito. `traceability.py --check` falla si alguna categoría se queda sin prueba.

Revisa: 🤖 `seguridad-ia` · Opus 5.6 → corrige: el agente dueño. Automatiza: 🤖 `qa-testing` · Sonnet 5.6.

| ✓ | Categoría | Riesgo concreto en Kapataz | Mitigación | Ref. | Prueba automatizada |
|---|---|---|---|---|---|
| [ ] | **A01 · Control de acceso roto** (incluye SSRF) | Una cuenta llega a datos de otra cambiando un identificador; un cliente entra en la zona de superadministración; descarga de documentos manipulando rutas | RLS con rol sin `BYPASSRLS`; un identificador ajeno responde 404; documentos servidos por ID, nunca por ruta; zona de superadministración con rol propio y TOTP; el servidor no hace peticiones a URLs que aporte el usuario | RN-10, RNF-13, ADR-024, ADR-031 | `test_a01_una_cuenta_no_lee_ni_escribe_filas_de_otra_en_ninguna_tabla` y las de «otra cuenta» de cada router en `tests/e2e_api/` (falta una que recorra todas las rutas), `test_a01_rls_sin_cuenta_sin_filas`, `test_a01_admin_404_para_clientes` (prevista, Bloque 10), `test_una_clave_que_no_es_un_uuid_no_forma_ruta` |
| [ ] | **A02 · Configuración de seguridad incorrecta** | Documentación de la API, modo depuración o CORS abierto en producción; PostgreSQL o `/metrics` accesibles desde internet | HSTS, CSP sin `unsafe-inline`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy: microphone=(self)`, `/docs` desactivado en producción, sin CORS; las cabeceras las pone la app; solo el proxy del proveedor expuesto | RNF-12, ADR-013, ADR-014 | `test_toda_respuesta_lleva_las_cabeceras`, `test_docs_desactivado_en_produccion`, ZAP baseline contra producción antes de la 1.0.0, escaneo de puertos del servidor |
| [ ] | **A03 · Fallos en la cadena de suministro de software** | Dependencia comprometida; imagen base alterada; acciones de CI secuestradas | `uv.lock` con hashes y `npm ci`; `pip-audit` y `npm audit`; Trivy; imágenes fijadas por digest; SBOM CycloneDX en cada release; acciones de GitHub fijadas por SHA | ADR-022 | Etapa de seguridad del CI; job `sbom-y-auditoria` (previsto con la 1.0.0, ADR-022) |
| [ ] | **A04 · Fallos criptográficos** | Contraseñas débiles de guardar; firma de `PendingAction` falsificable; clave en el repo; copias sin cifrar | Argon2id; HMAC de 256 bits con clave en los secretos del servidor; `hmac.compare_digest`; SHA-256 para la cadena; TLS en todo; copias cifradas; ninguna criptografía casera | ADR-018, ADR-025, RNF-15 | `test_a04_firma_alterada_rechazada`, `test_a04_password_argon2id`, regla Semgrep `comparacion-de-firma-con-==` |
| [ ] | **A05 · Inyección** | SQL construido con cadenas; búsqueda de texto inyectada desde el chat; **fórmulas en la exportación CSV/Excel** (`=HYPERLINK(...)` en el nombre de un cliente); **marcado de ReportLab** inyectado en conceptos (`<link>`, `<img>`); XSS en Vue | Consultas parametrizadas, sin `text()` con f-strings; `websearch_to_tsquery` para la búsqueda; celdas que empiezan por `= + - @ \t \r` se prefijan con `'`; todo texto de usuario se escapa antes de pasar a `Paragraph`; prohibido `v-html` | RF-FA-09, RF-PR-06 | `test_las_trampas_del_generador_se_guardan_como_dato_y_no_cambian_el_sql`, `test_un_texto_que_parece_una_formula_no_se_ejecuta`, `test_las_etiquetas_de_un_texto_se_imprimen_tal_cual`, regla ESLint `vue/no-v-html`, regla Semgrep `sqlalchemy-text-fstring` |
| [ ] | **A06 · Diseño inseguro** | El agente puede emitir facturas por su cuenta; una factura se puede editar después de emitida; el acceso se abre sin pago real | Modelo de amenazas antes del código (Bloque 0); `PendingAction` con confirmación humana; inmutabilidad en dominio **y** en BD; rectificativas; estado de suscripción solo por webhook | ADR-012, ADR-016, ADR-018, RN-04, RN-F-02 | Escenarios Gherkin «factura emitida inmutable», «inyección en un PDF» y «acceso tras pagar la cuota» |
| [ ] | **A07 · Fallos de autenticación** | Fuerza bruta, enumeración de emails, sesión robada, enlace de recuperación reutilizable | Límite de intentos con bloqueo creciente, mensajes que no revelan si el email existe, cookies `HttpOnly`, `Secure` y `SameSite`, sesiones revocables con caducidad, enlaces de un solo uso, TOTP, sesión renovada tras iniciar sesión | RF-AC, ADR-025 | `test_a07_bloqueo_creciente`, `test_el_enlace_sirve_una_vez_y_usar_uno_anula_los_demas`, `test_login_incorrecto_responde_siempre_igual`, `test_email_ya_registrado_responde_igual_y_no_crea_otra_cuenta`, `test_login_correcto_fija_cookie_de_sesion_con_sus_flags`, `test_verificacion_activa_la_cuenta_y_el_enlace_es_de_un_solo_uso`, `test_logout_revoca_la_sesion_en_el_servidor` |
| [ ] | **A08 · Fallos de integridad de software y datos** | Cadena de facturación alterada; webhook falsificado que activa una suscripción; despliegue sustituido; deserialización insegura | `verify-billing-chain` periódico; firma de webhooks verificada y eventos sin repetición; imágenes firmadas o fijadas por digest; prohibidos `pickle`, `yaml.load` y `eval` | RN-F-07, ADR-014, ADR-016 | `test_a08_cadena_alterada_detectada`, `test_a08_webhook_sin_firma_rechazado` (prevista, Bloque 10), `test_a08_webhook_repetido_sin_efecto` (prevista, Bloque 10), regla Semgrep `no-pickle` |
| [ ] | **A09 · Fallos de registro y alertas** | Un acceso indebido o una alteración de la cadena pasan desapercibidos; los logs filtran NIF o nombres | `audit_events` para toda operación fiscal, confirmación del agente y cambio de superadministración; alertas de inicios de sesión fallidos en masa y de cadena rota; filtro de structlog que enmascara NIF, emails y teléfonos | ADR-015 | `test_a09_aviso_si_cadena_rota` (prevista, Bloque 12), `test_flujo_de_cuenta_no_deja_datos_personales_en_logs`, `test_el_recorrido_de_un_documento_no_deja_datos_personales_en_los_logs`; falta la que recorre los logs de toda la suite E2E buscando patrones de NIF, email y teléfono |
| [ ] | **A10 · Manejo incorrecto de condiciones excepcionales** | Una excepción al verificar una firma deja pasar la acción; un fallo de la seudonimización envía datos en claro; un error a mitad de emisión consume número | Fallo cerrado: cualquier excepción en una verificación o en la seudonimización equivale a rechazo; transacción por caso de uso con reversión; `problem+json` sin trazas; schemathesis con datos aleatorios | ADR-009, ADR-030, RN-11, RN-F-01 | `test_a10_verificacion_falla_cerrada`, `test_a10_seudonimizacion_falla_cerrada`, `test_faltan_datos_obligatorios_dice_todos_y_no_consume_numero`, `test_fecha_anterior_deshace_todo_en_la_base_de_datos`, schemathesis sin respuestas 500 |

### OWASP GenAI LLM Top 10 2026 (parte de IA)

> [Publicación oficial](https://genai.owasp.org/resource/owasp-genai-llm-top-10-2026/) y [fuente canónica](https://github.com/GenAI-Security-Project/GenAI-LLM-Top10/tree/main/2026/final), del 04/08/2026. Es una lista distinta de la anterior y se aplican las dos. Sustituye a la edición de 2025 para LLM: cambia el orden desde LLM03, amplía varias categorías y «Fuga del prompt de sistema» pasa a ser «Exposición del contexto oculto».
>
> **Ojo con los códigos.** Los marcadores de las pruebas (`@pytest.mark.owasp("LLM0X")`), los nombres `test_llm0x_…`, `traceability.py`, los ADR y `docs/03` siguen con la numeración de 2025, que es la de la columna «Marcador». Hasta que se migren, una prueba nueva lleva ese marcador.

Revisa: 🤖 `seguridad-ia` · Opus 5.6 → corrige: `ingeniero-ia`. Automatiza: 🤖 `qa-testing` · Sonnet 5.6. Las pruebas que necesitan modelo real llevan además el marcador `llm` y se ejecutan en la Fase 4.

| ✓ | Categoría | Marcador | Riesgo concreto en Kapataz | Mitigación | Ref. | Prueba automatizada o comprobación |
|---|---|---|---|---|---|---|
| [ ] | **LLM01:2026 · Inyección de instrucciones** | `LLM01` | Un PDF importado o un concepto escrito por un cliente contiene órdenes para el agente. **Además, en 2026:** Órdenes escondidas en caracteres invisibles (etiquetas Unicode, selectores de variación, anchura cero), codificadas o en otro idioma; en el texto del OCR y, desde el Bloque 9, en la transcripción de un audio. También la que queda guardada en el histórico y vuelve en otra conversación | Contenido recuperado delimitado y marcado como datos; nunca concatenado al prompt de sistema; herramientas de escritura solo como propuesta; lista blanca de herramientas por turno | RN-05, ADR-019 | Batería de 20 casos en `evals/security/` (`pytest -m llm`); `test_llm01_contenido_recuperado_delimitado` (sin modelo, comprueba el prompt construido). **Además, en 2026:** Casos de cada tipo en la batería de `evals/security/` (`-m llm`), incluidos ataques escritos conociendo las defensas; prueba sin modelo de que los invisibles no ocultan texto ni al importar ni al mostrar |
| [ ] | **LLM02:2026 · Divulgación de información sensible** | `LLM02` | Datos de clientes llegan a Anthropic; el agente muestra datos de otra cuenta; las trazas guardan contenido de documentos. **Además, en 2026:** Los vectores permiten reconstruir texto: cuentan como datos personales en las copias y en los borrados. Ningún servicio externo de trazas recibe prompts ni respuestas | Seudonimización antes de Claude; herramientas que devuelven solo los campos necesarios y solo de su cuenta; `agent_runs` sin datos personales | RN-10, RN-11, RNF-17, ADR-030 | `test_llm02_payload_sin_datos_personales`, `test_llm02_herramientas_minimizan_campos` (sin hacer), `test_llm02_la_traza_solo_guarda_parametros_sin_texto_libre`, `test_llm02_la_traza_no_admite_texto_libre`. **Además, en 2026:** Al borrar una cuenta o excluir un documento no quedan vectores suyos; copias cifradas (RNF-15); revisión de los destinos de red de la api y del worker |
| [ ] | **LLM03:2026 · Agencia excesiva** | `LLM06` | El agente emite, rectifica o registra cobros sin que el usuario lo vea. **Además, en 2026:** La persona confirma la acción exacta que se va a ejecutar, no un resumen del modelo; cada herramienta actúa con la cuenta y los permisos del usuario; no queda ninguna herramienta retirada o de prueba al alcance del modelo | Ninguna herramienta de escritura ejecuta: todas devuelven `PendingAction` firmada; ninguna herramienta borra; límite de iteraciones; la confirmación solo llega desde la interfaz | RN-04, ADR-018 | `test_llm06_ninguna_herramienta_escribe_directamente` (recorre el registro de herramientas), `test_llm06_pending_action_caducada`. **Además, en 2026:** La tarjeta se pinta con la carga firmada y la ejecución se vuelve a validar (ADR-018); la lista de herramientas de cada ruta coincide con la aprobada; límite de decisiones por minuto |
| [ ] | **LLM04:2026 · Cadena de suministro** | `LLM03` | Modelo local sustituido (Whisper, spaCy, embeddings); un cambio de modelo de Claude degrada la calidad sin que se note. **Además, en 2026:** Un modelo que no es lo que dice ser, también tras convertirlo o cuantizarlo; licencias de los modelos; condiciones de privacidad de Anthropic | Modelos locales fijados por versión y huella; SDK de Anthropic fijado en el lockfile; el modelo de Claude solo lo cambia el superadministrador, con evaluación previa y registro | ADR-005, ADR-022, ADR-031 | `test_llm03_huella_modelos_locales`, `test_llm03_cambio_de_modelo_registrado` (prevista, Bloque 10). **Además, en 2026:** Huella de cada fichero de modelo antes de cargarlo; modelos, revisiones y licencias incluidos en el SBOM; condiciones de Anthropic revisadas antes de la 1.0.0 |
| [ ] | **LLM05:2026 · Envenenamiento de datos y modelos** | `LLM04` | Una factura importada con un precio absurdo contamina el «precio habitual» y los presupuestos futuros; un PDF diseñado para aparecer en todas las búsquedas. **Además, en 2026:** Manipulación gradual: muchos documentos casi iguales que desplazan el precio habitual sin que ninguno sea atípico. Las sugerencias del catálogo salen de los mismos datos | Solo cuentan documentos **revisados y aprobados**; mediana sin atípicos (MAD); muestras mínimas; el usuario puede excluir un documento y se recalcula todo; límite de fragmentos por documento; nada cruza entre cuentas | RN-07, RN-08, RN-10, ADR-023 | `test_llm04_atipico_no_altera_mediana`, `test_ni_borradores_ni_documentos_sin_aprobar`, `test_excluir_retira_el_documento_de_totales_precios_y_busqueda`. **Además, en 2026:** Prueba con una serie de facturas repetidas o casi iguales; revisión de si un documento marcado como sospechoso puede alimentar precios o sugerencias |
| [ ] | **LLM06:2026 · Consumo ilimitado** | `LLM10` | Un bucle de herramientas o una cuenta abusiva disparan la factura de Claude; un PDF enorme satura el worker. **Además, en 2026:** Gasto provocado a propósito (*denial of wallet*), turnos que agotan los tokens de razonamiento y herramientas que se llaman en cadena | Límite de iteraciones, tokens de salida y tiempo por turno; límite mensual por cuenta y tope global; alerta de gasto; límites de tamaño y páginas en la subida; duración máxima de audio | ADR-006, ADR-028, RF-UC | `test_el_bucle_se_corta_en_el_maximo_de_iteraciones`, `test_llm10_limite_por_cuenta_compartido_con_su_espacio_de_demostracion`, `test_llm10_tope_global`, `test_llm10_pdf_excesivo_rechazado`, `test_llm10_audio_excesivo_rechazado`. **Además, en 2026:** Tope por cuenta y tope global que cortan, no solo avisan; tokens de razonamiento contados en el gasto; al llegar al tope, el resto de la app sigue funcionando |
| [ ] | **LLM07:2026 · Desinformación** | `LLM09` | El agente presenta como «precio habitual» una mediana de dos facturas; da por cierta una afirmación fiscal o legal. **Además, en 2026:** Una respuesta errónea que acaba en una acción: el agente da por hecho algo que no ha ocurrido (un presupuesto aceptado, una factura cobrada) u omite un dato que cambia la decisión (IVA pendiente, líneas sin precio, muestras excluidas) | Cada precio va con número de muestras y rango; con menos de 3 muestras se avisa y no se propone; cifras siempre desde herramientas con fuentes; ante preguntas fiscales o legales remite a la gestoría | RN-02, RN-06, RN-07, RN-09 | `test_llm09_precio_incluye_muestras_y_rango`, `test_llm09_pocas_muestras_avisa`; evaluación `pregunta fiscal remite a gestoría` (`-m llm`). **Además, en 2026:** Evaluación con preguntas de premisa falsa (`-m llm`); la tarjeta y las respuestas con cifras enseñan siempre lo que falta; los estados salen de la herramienta, nunca del texto del modelo |
| [ ] | **LLM08:2026 · Exposición del contexto oculto** | `LLM07` | Alguien obtiene el prompt de sistema. **Además, en 2026:** Ya no es solo el prompt: también los esquemas y descripciones de las herramientas, las reglas y los resultados que no se enseñan. Ninguna autorización puede depender de que ese contexto sea secreto | El prompt no contiene secretos, claves ni datos del usuario, así que su fuga tiene impacto bajo; se documenta como riesgo aceptado | ADR-019 | `test_todos_los_ficheros_de_prompt_del_chat_estan_sin_secretos`, `test_todas_las_herramientas_del_catalogo_estan_sin_secretos` (busca claves, rutas y datos personales en los prompts versionados). **Además, en 2026:** La búsqueda de claves, rutas y datos personales cubre también las definiciones de herramientas; revisión de que, con el prompt y los esquemas publicados, ningún control deja de funcionar |
| [ ] | **LLM09:2026 · Debilidades de vectores y embeddings** | `LLM08` | Fragmentos de otra cuenta, o de un documento excluido, aparecen en búsquedas; un cambio de modelo de embeddings mezcla vectores incompatibles; filtros aplicados por el modelo en lugar de por SQL. **Además, en 2026:** Un documento escrito para salir en todas las búsquedas o para estorbar las buenas; deducir por la similitud si existe un dato de otra cuenta | RLS sobre `chunks`; al excluir o borrar un documento se purgan sus fragmentos en la misma transacción; solo se indexan documentos aprobados; el modelo de embeddings y su dimensión se guardan con el índice; los filtros se aplican en SQL | RN-08, RN-10, ADR-007 | `test_una_cuenta_sin_indice_no_encuentra_lo_de_otra_ni_por_texto_ni_por_vector`, `test_lo_excluido_y_lo_no_aprobado_no_aparecen_ni_tras_reindexar`, `test_reindexar_sustituye_y_cambiar_de_modelo_deja_solo_el_nuevo`, `test_los_filtros_van_en_sql`. **Además, en 2026:** Prueba con un documento relleno de palabras clave que no desplaza a los resultados correctos; las puntuaciones de similitud no salen por la API; las búsquedas solo recorren fragmentos de la cuenta |
| [ ] | **LLM10:2026 · Manejo inadecuado de la salida** | `LLM05` | El texto del modelo se interpreta como HTML; parámetros de herramienta no validados llegan a SQL; enlaces inventados; un seudónimo inventado se restituye mal. **Además, en 2026:** Salida del modelo que hace que el navegador pida una URL externa (imagen o vista previa en Markdown) y saca datos por ella; caracteres de control que falsean un log o una consola | Salida renderizada como texto (o Markdown saneado con DOMPurify si se activa); parámetros validados con Pydantic antes de ejecutar; enlaces solo a IDs que devolvió una herramienta; cifras desde el resultado de la herramienta; un seudónimo desconocido no se restituye | RN-02, RF-CO-03 | `test_parametros_no_validos_vuelven_al_modelo_y_reintenta`, `test_una_referencia_que_no_devolvio_ninguna_herramienta_no_vale`, `test_llm05_seudonimo_desconocido`, Vitest `chat no renderiza HTML del modelo`. **Además, en 2026:** La CSP no permite orígenes externos y el chat no carga nada citado por el modelo (Playwright); prueba de que los logs neutralizan los caracteres de control |

- [ ] **Migrar la trazabilidad a la edición 2026**, en un solo PR: ADR-021, `traceability.py`, los marcadores y nombres de las pruebas, y `docs/03`.
- [ ] **Decidir si se revisa también el OWASP Top 10 para aplicaciones agénticas.** La edición 2026 remite a él cuando el modelo usa herramientas y encadena acciones, como el agente de Kapataz. Decide Borja.

### RGPD

Todos los de este bloque: 🤖 `seguridad-ia` · Opus 5.6.

- [ ] **Minimización:** cada campo personal es necesario para presupuestar o facturar.
- [ ] **Roles:** el autónomo es responsable, KodigoLab encargado, y Anthropic, el proveedor de Verifactu, el VPS, el email y el destino de las copias son subencargados; Stripe es encargado para el cobro y responsable independiente para fraude y cumplimiento normativo, y la política de privacidad lo explica. Contrato de encargo como anexo de las condiciones y lista de subencargados publicada; los cambios se notifican al autónomo y requieren su aprobación.
- [ ] **Derechos:** exportar y borrar los datos de un cliente concreto, respetando la conservación obligatoria de facturas emitidas.
- [ ] **Conservación:** las facturas emitidas no se purgan mientras la cuenta está activa; al acabar la solo lectura se borran, tras ofrecer la exportación y avisar de que conservarlas es obligación del autónomo, y solo queda bloqueada la autorización firmada (RN-12). Hay plazos para trazas, logs y copias.
- [ ] **Transferencias internacionales:** garantías para los datos que van a Anthropic y a Stripe.
- [ ] **Información al usuario:** política de privacidad, aviso sobre el uso de IA y sobre la seudonimización, y sin fuentes desde CDN ni analítica de terceros.
- [ ] 👤 **Revisión legal** de los textos y de los contratos con un asesor. Pendiente legal: no bloquea la 1.0.0 de la demo (plan maestro, §1.5).

### Facturación y Verifactu

- [ ] **Inmutabilidad real**, numeración sin huecos y rectificativas verificadas en código y en BD.
  - 🤖 `seguridad-ia` · Opus 5.6
- [ ] **Conformidad con la normativa vigente:** Real Decreto 1007/2023, Orden HAC/1177/2024 y especificaciones técnicas de la AEAT, contrastadas de nuevo antes de la release.
  - 🤖 `seguridad-ia` · Opus 5.6 + `arquitecto-python` · Opus 5.6
- [ ] **Credenciales del proveedor de Verifactu:** guardadas como secretos; en local solo las de pruebas; en producción, las de pruebas hasta la 1.0.0 y nunca a la vez que las reales.
  - 🤖 `seguridad-ia` · Opus 5.6 → corrige: `plataforma-entrega`
- [ ] **Sin doble uso:** ningún camino permite alterar, ocultar o borrar registros de facturación, ni siquiera el superadministrador. La única excepción es el borrado de la cuenta completa al terminar la solo lectura (RN-12), que nunca borra registros sueltos.
  - 🤖 `seguridad-ia` · Opus 5.6 → corrige: `backend-fastapi`
- [ ] **Suscripción terminada** (RN-12, ADR-016): durante los 90 días de solo lectura se pueden consultar y exportar los datos propios.
  - verifica: 🤖 `seguridad-ia` · Opus 5.6
  - prueba: 🤖 `qa-testing` · Sonnet 5.6
- [ ] 👤 **Declaración responsable** de la versión que se publica firmada, disponible en la app y conservada junto a las anteriores (RF-VF-06). La firma es un pendiente legal: no bloquea la 1.0.0 de la demo.
- [ ] 👤 **Validación fiscal** con una gestoría o asesor. Fuera del alcance de los agentes. Pendiente legal: no bloquea la 1.0.0 de la demo.

**Condición de lanzamiento:** ningún cliente real emite facturas hasta cerrar esta sección. Este plan no certifica el cumplimiento fiscal: eso lo confirma el asesor.

---

## Fase 8 — Rendimiento

> El servidor de referencia se fija en el Bloque 1. Anótalo en el informe. Las pruebas de carga simulan la IA con `FakeLlm`, para no gastar dinero, y se lanzan contra producción antes de la 1.0.0, cuando no hay usuarios reales. Después, solo en local o con una ventana de mantenimiento avisada.

- [ ] **Latencia del chat:** primera respuesta visible < 3 s y completa < 15 s en consultas de una herramienta, también con 4G (RNF-04); p50 y p95 sobre el dataset del agente. Registrar el peso del razonamiento de `claude-opus-5-6` y del `effort` elegido.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Ingesta:** < 30 s por PDF de una página (RNF-05), con OCR y seudonimización incluidos; importación de la demo completa medida.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Voz:** audio de 30 s transcrito en < 15 s (RNF-14), también con varias transcripciones en cola.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Reindexado** completo de la demo < 2 min en el servidor de referencia.
  - 🤖 `ingeniero-ia` · Opus 5.6
- [ ] **Carga:** k6 con 100 cuentas activas a la vez sin incumplir RNF-04 (RNF-16); la cola reparte entre cuentas.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Convivencia en el servidor:** Whisper, embeddings, Presidio y PostgreSQL a la vez sin agotar la memoria; límites por contenedor.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **PostgreSQL:** `EXPLAIN` sobre las consultas de las herramientas; ninguna sin índice; RLS no degrada los planes; prueba con 1.000 cuentas sintéticas y 10 años de datos en una de ellas (≈ 5.000 facturas).
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Frontend:** JS inicial ≤ 200 KB gzip, con pdf.js cargado aparte y solo en la pantalla de revisión; LCP ≤ 2 s con 4G en un móvil de gama media; listados de facturas virtualizados a partir de 500 filas.
  - 🤖 `arquitecto-vue` · Opus 5.6
- [ ] **Resistencia:** 4 h de uso simulado sin fuga de memoria en la API ni en el worker.
  - 🤖 `qa-testing` · Sonnet 5.6

---

## Fase 9 — Datos y base de datos

- [ ] **Migraciones:** todas con `downgrade()` probado; ejecución sobre una BD de la versión anterior con datos; compatibles con la versión anterior durante el despliegue.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Invariantes en el esquema:** triggers de inmutabilidad, unicidad de cuenta + serie + año + número, claves foráneas y políticas RLS. Una prueba las recorre tras cada migración.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Transacción de emisión:** el contador se bloquea con `SELECT … FOR UPDATE`; ningún nivel de aislamiento ni pool de conexiones permite un duplicado.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Espacio de demostración:** vaciarlo solo borra ese espacio y no abre ningún camino sobre facturas reales. La misma función borra una cuenta entera, solo con su plazo vencido (ADR-039).
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Copias de seguridad:** cifradas, fuera del servidor y en la UE, con archivado de WAL y RPO ≤ 15 min (RNF-15); ficheros de PDFs incluidos.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Simulacro de restauración** en un servidor vacío, con RTO ≤ 4 h: facturas, documentos, cadena de registros y siguiente número intactos, en varias cuentas. Se anota el tiempo.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Exportación de cuenta** completa y legible; contiene solo datos de esa cuenta.
  - 🤖 `qa-testing` · Sonnet 5.6

---

## Fase 10 — Despliegue y entrega

- [ ] **CI por etapas**, falla si algo falla; ningún check se ha omitido por cambios en rutas o en nombres de workflow.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **PRs de bloque:** todos integrados con sus checks requeridos en verde; las excepciones aprobadas están en el registro.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Despliegue:** probado antes en local con el mismo Compose; copia de la base de datos antes de desplegar y migración probada sobre una copia restaurada en local; migraciones controladas, health checks reales y parada mínima, con las sesiones y las tareas en curso conservadas.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Vuelta atrás** probada: un despliegue fallido deja la versión anterior funcionando.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Servidor:** cortafuegos, acceso SSH por clave, actualizaciones de seguridad y solo los puertos 80 y 443 abiertos.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **TLS:** renovación automática probada; calificación A o superior en un análisis externo.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Email:** SPF, DKIM y DMARC configurados; los emails de verificación y recuperación no caen en spam.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Stripe y Verifactu en producción:** al pasar a las claves y webhooks reales, las de pruebas salen del `.env` de producción y solo quedan en local; el entorno de pruebas de la AEAT nunca se usa con datos reales.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **Artefacto de release:** sin datos de usuario, secretos ni PDFs reales; SBOM incluido.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] 👤 **Alta de principio a fin**, con emails habilitados y el registro aún cerrado (RN-13), con un pago con tarjeta y otro con PayPal en el modo de pruebas de Stripe (el pago real es un pendiente legal), en un móvil y por alguien no técnico. Anota lo que tarda.

---

## Fase 11 — Documentación

- [ ] **Documentación de usuario:** primeros pasos, instalar la PWA, uso, suscripción y baja, y «qué hacer si…» para cada fallo previsible.
  - 🤖 `documentacion-portafolio` · Sonnet 5.6
- [ ] **Documentación de operación:** despliegue, vuelta atrás, restauración y un runbook por alerta en `docs/operacion/`, ejecutados tal cual.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] **README y caso de estudio:** cifras sacadas de `docs/04-evaluacion-ia.md`, sin datos inventados.
  - 🤖 `documentacion-portafolio` · Sonnet 5.6
- [ ] **Limitaciones documentadas:** qué funciones dependen de Claude y qué recibe Anthropic.
  - 🤖 `documentacion-portafolio` · Sonnet 5.6
- [ ] **`HANDOFF.md` al día** y coherente con el estado real de la release; Engram no contiene datos de clientes ni secretos.
  - 🤖 hilo principal · Sonnet 5.6
- [ ] **ADR al día:** ninguna decisión estructural sin ADR y ninguno en «Propuesto».
  - 🤖 `arquitecto-python` · Opus 5.6
- [ ] **Contrato:** `openapi.json` coincide exactamente con la implementación.
  - 🤖 `backend-fastapi` · Opus 5.6
- [ ] **Modelo de amenazas** actualizado con lo encontrado en la Fase 7.
  - 🤖 `seguridad-ia` · Opus 5.6

---

## Fase 12 — Accesibilidad, móvil y UX

- [ ] **Contraste** WCAG 2.2 AA medido en todas las parejas de tokens, con prueba automatizada.
  - 🤖 `ui-ux` · Sonnet 5.6
- [ ] **axe:** `@axe-core/playwright` sin violaciones críticas ni graves en todas las vistas.
  - 🤖 `qa-testing` · Sonnet 5.6
- [ ] **Teclado:** flujo completo (preguntar, revisar extracción, crear presupuesto, emitir) sin ratón; foco visible.
  - 🤖 `arquitecto-vue` · Opus 5.6
- [ ] **Móvil:** todas las vistas usables a 360 px, incluida la revisión de PDF; objetivos táctiles ≥ 44 px; botón de micrófono alcanzable con el pulgar.
  - 🤖 `arquitecto-vue` · Opus 5.6 + `ui-ux` · Sonnet 5.6
- [ ] **PWA:** instalación y uso en Android con Chrome y en iPhone con Safari, con el micrófono funcionando en la app instalada.
  - 🤖 `arquitecto-vue` · Opus 5.6
- [ ] **Lectores de pantalla:** regiones vivas en el chat y en el progreso de ingesta; tablas de importes con encabezados asociados.
  - 🤖 `arquitecto-vue` · Opus 5.6
- [ ] **i18n:** ningún literal en componentes; fechas e importes en formato español.
  - 🤖 `arquitecto-vue` · Opus 5.6
- [ ] **Estados del micrófono:** inactivo, escuchando, transcribiendo y error se distinguen sin depender solo del color.
  - 🤖 `ui-ux` · Sonnet 5.6
- [ ] **Coherencia visual** entre pantallas y PDFs, con importes idénticos en ambos; `prefers-reduced-motion` respetado; modo oscuro completo.
  - 🤖 `ui-ux` · Sonnet 5.6
- [ ] 👤 **Prueba en móviles reales:** un Android de gama media y un iPhone, con 4G, sol directo y ruido de fondo.
- [ ] 👤 **Prueba con un usuario de oficio real:** que se registre, pague, cree un presupuesto por voz y lo convierta en factura sin ayuda. Anota dónde duda y las dos métricas de éxito (plan maestro, §1.6): el tiempo hasta el presupuesto y las propuestas aceptadas.

---

## Fase 13 — Revisión final

- [ ] **Revisión del diff completo** de la release contra la Definición de Terminado.
  - 🤖 `revisor-codigo` · Sonnet 5.6 → corrige: el agente dueño
- [ ] **Pasada final de seguridad y cumplimiento** sobre lo corregido.
  - 🤖 `seguridad-ia` · Opus 5.6
- [ ] **Re-revisión** de cada hallazgo corregido por el mismo agente que lo detectó; cada corrección lleva su prueba de regresión.
- [ ] **Publicar la 1.0.0:** `VERSION`, `CHANGELOG.md`, etiqueta `v1.0.0`, imagen, release en GitHub, declaración responsable generada (su firma es un pendiente legal) e instrucciones de vuelta atrás comprobados.
  - 🤖 `plataforma-entrega` · Opus 5.6
- [ ] 👤 **Abrir el registro** desde la zona de superadministración, solo cuando se hayan cerrado todos los pendientes legales (plan maestro §1.5, RN-13). Publicar la 1.0.0 no basta.
- [ ] **Activar el control de versión en CI:** desde aquí, un PR que cambia la app sin subir la versión ni actualizar el changelog falla.
  - 🤖 `plataforma-entrega` · Opus 5.6

---

## ✅ Criterios de salida

- [ ] Decisiones de «Antes de empezar» cerradas.
- [ ] Todos los PR integrados con CI, seguridad y revisión en verde.
- [ ] La candidata verificada es exactamente la que se publica como 1.0.0.
- [ ] `traceability.py --check` en verde: ningún requisito ni categoría OWASP sin prueba.
- [ ] Calidad de backend, frontend y scripts en verde; build e imágenes correctos.
- [ ] Umbrales: cobertura (90 / 80 / 70 %), mutación ≥ 80 % en `domain/billing`, suite unitaria < 10 s.
- [ ] Métricas de IA cumplidas: extracción ≥ 95 %, herramienta ≥ 90 %, parámetros ≥ 90 %, recall@5 ≥ 0,85, **0 cifras no procedentes de herramientas**, 0 fuentes inventadas y 0 escrituras sin confirmación en la batería de inyección.
- [ ] **Privacidad:** RNF-17 cumplido; a Claude nunca llega un PDF, una imagen ni un audio.
- [ ] **Aislamiento:** ningún acceso entre cuentas en toda la API, el agente, la búsqueda y el worker.
- [ ] Objetivos de rendimiento RNF-04, RNF-05, RNF-14 y RNF-16 medidos y cumplidos.
- [ ] Coste de IA por cuenta medido y compatible con la cuota.
- [ ] **0 hallazgos 🔴 CRÍTICO ni 🟠 ALTO** de `seguridad-ia`.
- [ ] **0 hallazgos 🔴 BLOQUEANTE** de `revisor-codigo`.
- [ ] Numeración concurrente, inmutabilidad y cadena de registros verificadas.
- [ ] Pagos con tarjeta y PayPal, impago y paso a solo lectura verificados.
- [ ] Restauración probada con RPO y RTO cumplidos; despliegue con vuelta atrás probado.
- [ ] 👤 Prueba en móviles reales superada.
- [ ] 👤 Prueba con usuario de oficio realizada y hallazgos registrados.
- [ ] 👤 Revisión legal de privacidad, contratos y condiciones, o anotada como pendiente legal de la demo.
- [ ] Verifactu verificado: registros, huella, QR y envío aceptado en el entorno de pruebas de la AEAT; flujo de autorización de clientes construido (la autorización real es un pendiente legal).
- [ ] 👤 Declaración responsable firmada y validación fiscal de un asesor antes de que un cliente real emita facturas. En la demo quedan anotadas como pendientes legales.

---

## Registro de hallazgos

| # | Fase / PR | Descripción y evidencia | Severidad | Detecta | Corrige | Estado |
|---|---|---|---|---|---|---|
| 1 |  |  |  | `agente` | `agente` | Abierto / Corregido / Re-revisado |
