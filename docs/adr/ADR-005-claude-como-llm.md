# ADR-005 — Claude como LLM

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-09 (cierre parcial). Borja aplaza todo lo que gasta dinero (09/12/2026). El Bloque 6 cierra lo que no necesita la evaluación con Claude real; el `effort` de cada ruta y los umbrales esperan a la campaña de evaluación de pago. Ver «Cierre en el Bloque 6».
- **Modificado:** 2026-12-09 (aceptado). Borja lo acepta; la campaña de evaluación de pago lo confirma con datos (`docs/adr/README.md`). Ver «Cierre en el Bloque 6».
- **Modificado:** 2026-12-28. El modelo pasa a `claude-opus-5-6` y se avisa de cada Opus nuevo (aprobado por Borja). Ver «Último Opus, con aviso».
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-SA-02, RF-SA-06, RF-UC-01, RF-UC-02, RN-02, RN-11, RNF-01, RNF-04, RNF-06, RNF-07, RNF-08
- **Se cierra en:** Bloque 6, en lo que no necesita Claude real (cierre parcial y aceptación el 09/12/2026, ver «Cierre en el Bloque 6»). Se confirma con datos en la campaña de evaluación de pago (fase 6 del Bloque 4 y fase 3 del Bloque 6), antes de la 1.0.0: el `effort` y los umbrales.

## Contexto

Kapataz usa un LLM en tres rutas: el chat con herramientas, la clasificación de documentos y la extracción estructurada. Las exigencias son altas:

- Extracción con precisión ≥ 95 % en campos críticos (RNF-06) y selección de herramienta ≥ 90 % (RNF-07).
- Primera respuesta visible en menos de 3 s (RNF-04).
- El coste de la IA va incluido en la cuota, con un límite por cuenta (RF-UC-01, ADR-028).
- Al modelo solo llega texto seudonimizado (RN-11, ADR-030); el tratamiento con Anthropic se regula en ADR-029.
- Si la API no responde, lo que no usa IA sigue funcionando (RNF-08).

El modelo no calcula importes (RN-02), no transcribe audio (ADR-011) y no genera embeddings (ADR-007).

## Opciones consideradas

1. **API de Claude con clave de KodigoLab y un solo modelo para toda la plataforma** (`claude-opus-5-5`), que solo cambia el superadministrador, con `effort` por ruta.
   - Ventajas: calidad en tool use y extracción; una sola configuración que evaluar; coste controlado desde un sitio; la clave solo está en el servidor.
   - Inconvenientes: coste por consulta más alto que con un modelo menor; dependencia de un proveedor que almacena los datos en Estados Unidos (ADR-029).
2. **Un modelo distinto por ruta** (por ejemplo, uno menor para clasificar).
   - Ventajas: menos coste en las rutas sencillas.
   - Inconvenientes: más combinaciones que evaluar y mantener; el `effort` por ruta ya da un margen de ajuste del coste con un solo modelo.
3. **Cada cliente elige su modelo o aporta su propia clave.**
   - Ventajas: el coste pasa al cliente.
   - Inconvenientes: contradice RF-SA-02 y la regla de que la clave solo existe en el servidor; cada combinación necesitaría su evaluación; complica el soporte.
4. **Otro proveedor o un modelo abierto en nuestro servidor.**
   - Ventajas: los datos podrían quedarse en la UE.
   - Inconvenientes: el plan elige Claude por su calidad en tool use y extracción; un modelo capaz en local exige un hardware que el servidor de ADR-014 no prevé. `LlmPort` deja la puerta abierta.

## Decisión

Opción 1.

- Todas las cuentas y todas las rutas usan `claude-opus-5-6` (hasta el 28/12/2026, `claude-opus-5-5`). Los clientes no tienen ningún ajuste de modelo.
- El modelo y el `effort` por ruta se leen de `platform_settings`; nunca se fijan en el código. Solo el superadministrador los cambia, para toda la plataforma (RF-SA-02), y el cambio queda registrado (RF-SA-06).
- Se usa el SDK oficial `anthropic`, solo dentro del adaptador `ClaudeLlm`. La clave solo existe en el servidor.
- Según el plan, este modelo no admite `temperature` ni forzar una herramienta con `tool_choice`: se usa `auto`, `strict: true` en las herramientas y un `effort` explícito. Antes de usar un parámetro se comprueba en la documentación oficial vigente.
- Se comprueba `stop_reason` antes de leer la respuesta y se gestionan `refusal`, `max_tokens` y los errores 429 y 5xx.
- El prompt de sistema y las herramientas forman un prefijo estable para el prompt caching.

## Pendiente para cerrar

Se cierra en el Bloque 6 con datos de `evals/` (desde el 09/12/2026, lo que necesita Claude real se confirma en la campaña de evaluación de pago; ver «Cierre en el Bloque 6»):

- **`effort` de cada ruta** (chat, clasificación y extracción). Datos: precisión de herramienta, exactitud de parámetros, latencia y coste por pregunta sobre el dataset del agente (80–120 preguntas), con el coste de la evaluación aprobado antes.
- **Cumplimiento de umbrales** con el `effort` elegido: RNF-04 y RNF-07 en el Bloque 6; RNF-06, medido ya en el Bloque 4 con un `effort` provisional para la extracción.
- **Coste medio por consulta**, que alimenta los límites de ADR-028.
- **Dependencia externa:** las condiciones de ADR-029 (retención, aviso de subencargados, evaluación de impacto de la transferencia) deben estar resueltas antes de usar datos reales.

## Consecuencias

- **Positivas**
  - Una sola configuración que evaluar, documentar y vigilar.
  - El superadministrador cambia de modelo sin desplegar.
- **Negativas y mitigación**
  - Coste → límites por cuenta y tope global (ADR-028), prompt caching y `effort` por ruta.
  - Latencia de un modelo grande → streaming por SSE y `effort` ajustado por ruta.
  - Caídas de la API → el resto de la app no depende de ella (RNF-08).
  - Datos fuera de la UE → seudonimización (ADR-030) y condiciones de ADR-029.
- **Qué haría reconsiderarla**
  - Que la evaluación no alcance RNF-06 o RNF-07 tras dos iteraciones.
  - Que el coste por consulta no quepa en la cuota.
  - Un cambio en las condiciones de tratamiento de Anthropic o la retirada del modelo.
  - Que se quiera pasar a Claude Fable o Claude Mythos: son «Covered Models», exigen 30 días de retención y no admiten retención cero salvo autorización expresa de Anthropic (ADR-029). `claude-opus-5-6` exige lo mismo, y Borja lo aceptó el 28/12/2026.

## Verificación

- **import-linter:** contrato `forbidden` por el que solo `kapataz.infrastructure.llm` importa `anthropic`.
- **Escenario «Zona de superadministración»:** un cliente recibe 404 y no existe ningún ajuste de modelo en su cuenta. `@pytest.mark.req("RF-SA-02")`.
- **Escenario «Claude no responde»** con `FakeLlm` configurado para fallar: listados y emisión funcionan y el chat lo explica. `@pytest.mark.req("RNF-08")`.
- **Prueba de configuración:** `ClaudeLlm` usa el modelo de `platform_settings` y un cambio queda en el registro de cambios. `@pytest.mark.req("RF-SA-06")`.
- **Evaluaciones** con `pytest -m llm`, fuera de CI (ADR-008), con informe en `docs/04-evaluacion-ia.md`: modelo, `effort`, métricas, coste y fecha.
- **CI:** gitleaks comprueba que ninguna clave de API entra en el repositorio.

## Cierre en el Bloque 6 (09/12/2026)

**Decisión de Borja (09/12/2026): aceptado.** La campaña de evaluación de pago lo confirma con datos, como cualquier ADR aceptado con un bloque posterior (`docs/adr/README.md`).

Cierre parcial en la fase 4 del Bloque 6. Borja decidió el 04/12/2026 cerrar este ADR a medias, con los datos del chat. El 09/12/2026 aplazó la fase 3 (evaluación de pago) a una campaña común con la fase 6 del Bloque 4, así que tampoco hay datos del chat: ni `effort` medido, ni latencia, ni coste por consulta. La opción 1 está construida en las dos rutas que llaman a Claude.

### Decidido y hecho

- **Un modelo para toda la plataforma, leído en cada petición.** `SqlAiSettings` (`infrastructure/persistence/platform_settings.py`) lee de `platform_settings` el modelo y el `effort` de la ruta (chat, clasificación o extracción). El cambio vale desde la petición siguiente, sin reiniciar. Ni el código ni la configuración del despliegue tienen un modelo por defecto. Sin modelo o sin `effort`, la petición no sale ni reserva uso (`LlmNotConfiguredError`), y la app responde «IA no disponible»: el chat con `unavailable` y la ingesta con `ai_unavailable`.
- **`ClaudeLlm`** (chat, `infrastructure/llm/claude_chat.py`), comprobado el 04/12/2026 contra la documentación oficial y el SDK `anthropic` 2.13.0 de `uv.lock`:
  - streaming;
  - pensamiento adaptativo con `display: omitted`, enviado explícito;
  - `effort` en `output_config`, sin `temperature` ni `tool_choice`, y herramientas con `strict: true`;
  - `cache_control` en el último bloque del sistema: el prefijo cacheado (herramientas y sistema) es igual para todas las cuentas;
  - `stop_reason` comprobado antes de entregar nada que no sea texto (`refusal`, `max_tokens` y los demás, con su error);
  - sin el fallback de modelo del servidor, porque el modelo solo lo elige el superadministrador.

  `ClaudeStructuredLlm` (ingesta, Bloque 4) sigue las mismas reglas, con salida estructurada (`output_config.format`) en lugar de herramientas y sin enviar `thinking`.
- **Fallos de la API en el chat** (RNF-08): 20 s hasta el primer evento y 60 s en total, y dos reintentos del SDK antes de abrir el flujo. Un corte a mitad no se reintenta. Tras 5 fallos seguidos, el interruptor deja de llamar a Claude durante 60 s (ADR-028). El resto de la app no depende de Claude.
- **Fronteras:** solo `kapataz.infrastructure.llm` importa `anthropic` (import-linter). CI usa siempre `FakeLlm` (ADR-008). Las evaluaciones de pago usan una clave propia de un espacio de trabajo de evaluación, que solo entra por `KAPATAZ_EVAL_ANTHROPIC_API_KEY` y nunca en el `.env` de la app (ADR-028).
- **Cuenta típica** para el coste de `docs/04-evaluacion-ia.md` §4.5 (Borja, 04/12/2026): 150 consultas y 20 documentos al mes, frente a una cuota de referencia de 29 €/mes.

Pruebas: `test_sin_ajustes_del_superadministrador_no_hay_modelo` y `test_el_modelo_y_el_effort_de_cada_ruta_salen_de_la_tabla` (`tests/integration/persistence/test_ajustes_de_plataforma.py`), `test_la_peticion_usa_la_configuracion_el_pensamiento_la_cache_y_herramientas_estrictas` y `test_sin_modelo_configurado_no_se_envia_nada` (`tests/unit/infrastructure/test_claude_chat.py`), y el escenario «Claude no responde» en `tests/e2e_api/test_chat_sse.py`.

### Estado de hoy

`platform_settings` no tiene modelo ni `effort` en ninguna ruta. Con `LLM_BACKEND=claude` y la API real, el chat y la ingesta responden «IA no disponible». Es lo que pide la decisión mientras nadie los fije: no hay un valor por defecto que valga sin evaluar.

### Queda abierto, con la campaña de evaluación de pago

Todo está en `docs/pendientes.md`, en las dos excepciones aprobadas de evaluación:

- **`effort` de cada ruta,** con la regla de `docs/04-evaluacion-ia.md` §4.5:
  1. se descartan los niveles que no cumplen todos los umbrales de la ruta;
  2. entre los que quedan, el de menor coste que cumpla RNF-04 en el chat;
  3. si ninguno cumple, se aplica §8.

  La clasificación y la extracción, con el barrido del tramo 1 de la fase 6 del Bloque 4; el chat, con el piloto y la ejecución de `tools/measure_agent.py`. El `effort` elegido se escribe en `platform_settings`.
- **Umbrales con el `effort` elegido:** RNF-07 (selección de herramienta ≥ 90 %, y ≥ 90 % en las ambiguas, sin datos y fiscales por separado), RNF-04 (primera respuesta visible < 3 s y completa < 15 s) y RNF-06 en la extracción.
- **Coste medio por consulta y por documento,** que fija los valores de ADR-028.
- **Dependencia externa:** las condiciones de ADR-029 (retención en la política de privacidad, aviso de subencargados y evaluación de la transferencia) antes de usar datos reales. Es un pendiente de terceros, no de la campaña.

Requisitos previos de la campaña, sin datos de pago (Borja, 09/12/2026):

- **Percentil de RNF-04.** `docs/04-evaluacion-ia.md` §4.5 dejaba para el Bloque 6 qué percentil debe cumplir el umbral, y nadie lo ha fijado. Se decide antes de lanzar la campaña.
- **Escritura del modelo y el `effort` en `platform_settings`.** Los fija el superadministrador, y su zona y el registro de cambios (RF-SA-06) llegan en el Bloque 10. La orden de administración que los escribe llega con el Bloque 10, que también pasa los límites de ADR-028 a `platform_settings`; la campaña la usa en su base de datos de medida.

**Estado:** aceptado (Borja, 09/12/2026). Se confirma con datos en la campaña de evaluación de pago: el `effort` de cada ruta y los umbrales. Si no se alcanzan, se aplica «Qué haría reconsiderarla».

**Hecho en el Bloque 10 (fase 5, 28/12/2026):** `kapataz-admin set effort_chat …` y `activate-model` escriben el modelo y el `effort` con su registro. La campaña ya puede usarlos en su base de datos de medida.

## Último Opus, con aviso (28/12/2026)

Borja decidió el 28/12/2026 que la app use siempre el último Opus. No cambia la opción elegida ni RF-SA-02: el modelo lo sigue cambiando solo el superadministrador.

- **`claude-opus-5-6` sustituye a `claude-opus-5-5`,** con los mismos precios (4 $ y 20 $ por millón de tokens; 5 $ la escritura en caché de 5 minutos y 0,20 $ su lectura; página oficial, 28/12/2026). Los pesos de ADR-028 no cambian.
- **Retención de 30 días.** Este modelo la exige, salvo autorización expresa de Anthropic. Borja la aceptó el mismo día (ADR-029).
- **Lo que cambia en la API y ya cumple el adaptador:**
  - una salida que no sigue el esquema termina con un 200 y `stop_reason: schema_enforcement_failed`. No se lee ni se ejecuta: es `LlmInvalidOutputError`;
  - devuelve 400 si se edita lo ya enviado en una conversación con bloques de pensamiento. Dentro de un turno, el sistema, las herramientas y los mensajes no cambian, y los bloques de un turno no pasan al siguiente.
- **Un Opus nuevo se avisa, no se activa solo.** El servidor consulta una vez al día la lista de modelos de la API, que no gasta tokens, y la zona de superadministración avisa. El superadministrador lo activa con su código o vuelve al anterior. Se construye en las fases 5 y 6 del Bloque 10 (`docs/11` §12).
- **Por qué no se activa solo:** una versión puede cambiar el precio, la retención de datos o lo que admite la API, y nadie habría comprobado RNF-06 ni RNF-07. El paso a la 5.6 cambió la retención y añadió dos errores nuevos.
- **Antes de activar uno,** se miran su precio (la API no lo da), su retención y sus cambios. Si varía la proporción entre los precios, cambian los pesos de ADR-028. En producción se repite antes la evaluación (ADR-031).
- **Cómo queda en el servidor** (fase 5): `kapataz.check_newest_opus` lee la lista cada día y toma el Opus activo más reciente. Sin clave de API no hace nada. Activarlo guarda sus precios en `platform_settings.allowed_models`, y de ellos salen los pesos de ADR-028. Volver al anterior lo quita de los permitidos.

Pruebas: `test_un_final_inesperado_es_respuesta_no_valida` (`tests/unit/infrastructure/test_claude_chat.py`) y `test_una_respuesta_que_no_sirve_lleva_sus_tokens_para_contabilizarlos` (`tests/unit/infrastructure/test_claude_structured.py`).
