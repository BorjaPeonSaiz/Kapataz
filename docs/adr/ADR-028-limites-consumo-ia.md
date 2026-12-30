# ADR-028 — Límites de consumo de IA

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-11-29. Reserva con la entrada estimada y topes de entrada y de tiempo de la ingesta (S4-02).
- **Modificado:** 2026-12-08. Borja aprueba, en la fase 2.3 del Bloque 6, el valor provisional del tope global, el mensaje del chat al alcanzarlo, que el tope no bloquee entre cuentas y el límite compartido de la cuenta de demostración. Ver «Precisiones del Bloque 6 (Borja, 08/12/2026)». Sigue propuesto: se cierra en la fase 4 del Bloque 6, con los datos de la evaluación de pago.
- **Modificado:** 2026-12-09 (cierre parcial). Borja aplaza todo lo que gasta dinero (09/12/2026), así que el Bloque 6 se cierra sin el coste medido. Se cierra lo que no depende de él; los valores definitivos esperan a la campaña de evaluación de pago. Ver «Cierre en el Bloque 6».
- **Modificado:** 2026-12-09 (aceptado). Borja lo acepta; la campaña de evaluación de pago lo confirma con datos (`docs/adr/README.md`). Ver «Cierre en el Bloque 6».
- **Modificado:** 2026-12-25. Los nombres de las pruebas citadas pasan a ser los reales. La decisión no cambia.
- **Modificado:** 2026-12-27. El periodo sigue siendo el mes natural y se fija qué ve el usuario (D5 de la propuesta 04, aprobada por Borja). Ver «Precisiones del Bloque 10».
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-UC-01, RF-UC-02, RF-SA-03, RNF-08, RN-12
- **Se cierra en:** Bloque 6, en lo que no necesita el coste medido (cierre parcial y aceptación el 09/12/2026, ver «Cierre en el Bloque 6»). Se confirma con datos en la campaña de evaluación de pago (fase 6 del Bloque 4 y fase 3 del Bloque 6), antes de la 1.0.0: los valores del límite por cuenta y del tope global.

## Contexto

Claude va incluido en la cuota mensual y la clave de la API es de KodigoLab (ADR-005). Cada consulta, clasificación y extracción cuesta dinero, y todas usan `claude-opus-5-6`. Una cuenta abusiva, un bucle de herramientas o un error de programación pueden disparar la factura de Anthropic por encima de lo que se cobra (OWASP LLM10).

RF-UC-01 exige un límite mensual de uso de IA por cuenta, incluido en la cuota, y que el usuario vea su consumo. RF-UC-02 dice que al alcanzarlo la IA se pausa con un aviso y el resto de la app sigue funcionando. RF-SA-03 da al superadministrador el control de los límites por cuenta y del tope global de gasto. El primer paso del flujo del agente es comprobar el límite (§4.6).

## Opciones consideradas

1. **Sin límites, solo alertas de gasto.**
   - Ventajas: ninguna fricción para el usuario.
   - Inconvenientes: el coste no tiene techo; una sola cuenta puede consumir el margen de todas.
2. **Límite de peticiones por cuenta.**
   - Ventajas: fácil de explicar y de contar.
   - Inconvenientes: una extracción de un PDF largo y una pregunta corta cuentan igual; no refleja el coste real.
3. **Contabilidad por petición (tokens y coste), límite mensual por cuenta y tope global de gasto.**
   - Ventajas: refleja el coste real; protege a la plataforma aunque fallen los límites por cuenta.
   - Inconvenientes: hay que contabilizar bien cada petición, incluido el prompt caching, y elegir valores con datos.
4. **Pago por uso por encima de lo incluido.**
   - Ventajas: el uso intensivo se paga.
   - Inconvenientes: sorpresas en la factura del cliente, contrarias a HU-17; más complejidad de cobro.

## Decisión

Opción 3.

- Cada petición a Claude registra en `ai_usage` los tokens y el coste, por cuenta.
- Antes de cada petición se comprueba el límite mensual de la cuenta y el tope global.
- Al alcanzar cualquiera de los dos, la IA se pausa con un aviso que muestra el consumo. Formularios, listados y PDF siguen funcionando (RF-UC-02, RNF-08).
- El usuario ve su consumo en su cuenta (RF-UC-01).
- El superadministrador ve el coste por cuenta y fija el límite por cuenta y el tope global (RF-SA-03). Los valores viven en `platform_settings`.
- Límites por turno del agente: iteraciones (por defecto 6), tokens de salida y tiempo.
- **Reserva de una petición en curso** (Bloque 4, S4-02): al comprobar el límite, cada petición reserva su **entrada estimada más su tope de salida** (`reserved_tokens`, en `application/ai_usage/metering.py`), y lo consumido más lo reservado por las peticiones en curso de la cuenta tiene que quedar por debajo del límite. La entrada se estima por caracteres, antes de enviar nada: prompt de sistema, documento delimitado, tarea y esquema de salida, entre **1,5 caracteres por token**, redondeado hacia arriba, más 500 tokens por lo que añade la API (el prompt de la salida estructurada). El factor es prudente a propósito: queda por debajo del 1,7 del escenario pesimista de la estimación de la evaluación (docs/04 §4.1), porque una reserva corta deja pasar una petición que no cabe y una larga solo adelanta un poco el límite. Se revisa con el uso real (`usage` de la API) de la primera ejecución de pago. Una clasificación típica del dataset reserva unos 8.000 tokens; una extracción, unos 26.000.
- **Topes de entrada y de tiempo de la ingesta** (Bloque 4, S4-02, ADR-010): el documento que se envía a Claude tiene como mucho 60.000 caracteres (unos 40.000 tokens con el factor de la reserva), y la tarea entera del worker, 15 minutos. Si un documento supera el tope de caracteres, falla con `too_large` sin llamar a Claude; si la tarea agota su tiempo, falla con el motivo interno sin reintento automático. Un 400 de la API (petición mal hecha) acaba en `invalid_extraction`, que tampoco se reintenta solo: la cola no vuelve a pagar llamadas que fallarían igual. Si la tarea se corta a mitad de una llamada, su reserva sigue contando hasta que caduca (10 minutos).
- Prompt caching con un prefijo estable (sistema y herramientas) para bajar el coste.
- Alerta de gasto de IA con su runbook. Como segunda barrera, la clave tiene su propio espacio de trabajo y límite de gasto en la consola de Anthropic.
- Con la cuenta en solo lectura no se usa la IA (RN-12).

## Consecuencias

- **Positivas:**
  - El coste de la plataforma tiene techo.
  - Una cuenta no puede agotar el margen de las demás.
  - El usuario sabe cuánto ha consumido y que el resto de la app sigue funcionando.
- **Negativas y mitigación:**
  - Un usuario puede quedarse sin IA a mitad de mes. Se mitiga mostrando el consumo antes de llegar al límite y dejando intacto lo que no usa IA.
  - Un error en la contabilidad deja pasar coste. Se mitiga comparando `ai_usage` con los tokens que informa la API y con el límite de la consola de Anthropic.
- **Qué haría reconsiderarla:** que el coste medio por cuenta resulte muy inferior a la cuota (los límites sobran) o muy superior (hay que cambiar el precio o el modelo).

## Pendiente para cerrar

Se decide en el Bloque 6 (desde el 09/12/2026, los valores se confirman en la campaña de evaluación de pago; ver «Cierre en el Bloque 6») con el coste medido en la evaluación de `claude-opus-5-6` (coste por consulta, por documento y por cuenta típica al mes, frente al precio de la cuota):

- **Unidad del límite:** tokens, coste en euros o una unidad propia que vea el usuario.
- **Valores:** límite mensual por cuenta y tope global de gasto. El plan no da cifras.
- **Qué cuenta:** si la clasificación y la extracción de la ingesta cuentan contra el mismo límite que el chat, y qué pasa con una ingesta a medias cuando se alcanza.
- **Petición en curso:** si una respuesta que cruza el límite se termina o se corta.
- **Inicio del mes:** mes natural o periodo de la suscripción.
- **Avisos previos:** si se avisa antes de llegar al límite y a partir de qué consumo.
- **Coste del caché:** cómo se contabilizan la escritura y la lectura del prompt caching.
- **Cuentas de cortesía y de demostración:** qué límite tienen (RF-SA-04, RN-13).

## Verificación

- Escenario «Límite de uso de IA»: con el límite agotado, el aviso muestra el consumo y se pueden crear facturas por formulario (`@pytest.mark.req("RF-UC-02")`).
- `test_llm10_limite_por_cuenta_compartido_con_su_espacio_de_demostracion` y `test_llm10_tope_global` (`req("RF-UC-01")`).
- `test_el_bucle_se_corta_en_el_maximo_de_iteraciones` y `test_con_el_limite_agotado_no_se_llama_al_modelo`.
- Prueba de contabilidad: `ai_usage` coincide con los tokens que informa la API (con `FakeLlm` en CI y comprobado en la Fase 4).
- Escenario «Claude no responde» (`req("RNF-08")`).
- Alerta de gasto disparada al menos una vez a propósito (Fase 6).

## Precisiones del Bloque 6 (Borja, 08/12/2026)

Aprobadas en la fase 2.3 del Bloque 6. Concretan la decisión sin cerrarla: los valores definitivos se fijan en la fase 4, con el coste medido en la evaluación de pago.

- **Tope global, valor provisional:** 25 millones de tokens de entrada equivalentes al mes (la unidad ponderada del límite de cada cuenta), unos 100 $ al precio de entrada de `claude-opus-5-6`. Vive en `platform_settings` desde el Bloque 10, con el límite de cada cuenta (RF-SA-03); hasta entonces, en la configuración.
- **Qué ve el usuario con el tope global alcanzado:** el chat responde con el error `unavailable` («El asistente no está disponible ahora. Inténtalo más tarde.»), no con `limit_reached`, porque el usuario no ha gastado su límite. El evento `usage` tampoco lo da por alcanzado: `limit_reached` es solo el de la cuenta. No cambian el contrato SSE ni el OpenAPI. Por dentro es `GlobalLimitReachedError`, una clase de límite alcanzado: no se llama al modelo, el interruptor no lo cuenta como fallo y la traza del turno queda en `limite`. Se registra como alerta de la plataforma, sin la cuenta ni cifras.
- **Lo mismo en la ingesta:** con el tope global alcanzado, el documento queda en `ai_unavailable` («la IA no está disponible ahora mismo») y no en `ai_limit_reached`. Se trata como una caída del modelo: la cola lo repite con espera hasta su número máximo de intentos, sin llamar a Claude ni contar uso, y después el usuario puede reintentarlo a mano. El límite de la cuenta se comprueba antes y, si también se ha alcanzado, manda.
- **El tope global no bloquea entre cuentas:** cada petición suma lo consumido y lo reservado por todas las cuentas, pero no espera a las demás, porque eso pondría en fila todas las peticiones de la plataforma. Dos cuentas a la vez cerca del tope pueden pasar las dos; el exceso queda acotado por lo que reservan las peticiones simultáneas. La segunda barrera es el límite de gasto del espacio de trabajo en la consola de Anthropic, que se fija antes del despliegue (Bloque 12).
- **Cuenta de demostración:** comparte el límite de su cuenta padre en los dos sentidos. Lo que gasta el espacio cuenta contra la cuenta y lo que gasta la cuenta, contra el espacio; los dos ven el mismo porcentaje y se bloquea la fila de la cuenta padre, así que sus peticiones se esperan entre sí. El espacio no tiene límite propio: si lo tuviera, la demostración duplicaría lo que incluye la cuota (RF-CF-04, RN-13).

## Cierre en el Bloque 6 (09/12/2026)

**Decisión de Borja (09/12/2026): aceptado.** La campaña de evaluación de pago lo confirma con datos, como cualquier ADR aceptado con un bloque posterior (`docs/adr/README.md`).

Cierre parcial en la fase 4 del Bloque 6. Borja decidió el 04/12/2026 cerrar este ADR a medias, con los datos del chat. El 09/12/2026 aplazó todo lo que gasta dinero: la fase 3 sale del bloque como excepción aprobada y se junta con la fase 6 del Bloque 4. Por eso no hay coste medido del chat. El mecanismo (opción 3) está construido y en uso; los valores siguen siendo provisionales.

### «Pendiente para cerrar», punto por punto

| Punto | Queda así | Dónde |
|---|---|---|
| Unidad del límite | **Tokens de entrada equivalentes:** límite por coste ponderado (Borja, 04/12/2026). Cada partida cuenta según su precio respecto a la entrada: la salida ×5, la escritura de la caché ×1,25 y su lectura ×0,05, en enteros y con redondeo hacia arriba. El usuario no ve tokens: ve el porcentaje del límite (`percent_used` del evento `usage`). | `CostWeights` y `MonthlyTokenLimit` (`domain/ai_usage/model.py`) |
| Valores | **Provisionales:** 2.000.000 por cuenta y 25.000.000 de tope global (Borja, 08/12/2026). Abierto: ver abajo. | `platform_settings` (desde el Bloque 10) |
| Qué cuenta | **La ingesta y el chat cuentan contra el mismo límite** (Borja, 04/12/2026). Una ingesta que lo alcanza deja el documento en `ai_limit_reached`, sin llamar a Claude, y se reintenta a mano cuando se renueva el límite. | `MeteredStructuredLlm` y `MeteredLlm` (`application/ai_usage/metering.py`) |
| Petición en curso | **Se termina.** Entra si lo consumido más lo reservado no llega al límite; al acabar puede pasarse, y la reserva (entrada estimada más tope de salida) acota cuánto. | `MonthlyTokenLimit.admits` |
| Inicio del mes | **Mes natural en la hora de España**, porque aún no hay suscripciones. `global_ai_usage` solo admite el inicio de un mes (`KZU28`; Borja, 04/12/2026). Se revisa en el Bloque 10, con las suscripciones. | `SPAIN_TIMEZONE` (`domain/spain_time.py`), migración 0017 |
| Avisos previos | **Al 80 %** (Borja, 08/12/2026), en el flujo de cada turno del chat (`near_limit`). Fuera del chat, con `GET /api/usage`, en el Bloque 10. | `USAGE_WARNING_PERCENT` |
| Coste del caché | **Ponderado por su precio** (fila «Unidad»). La reserva no sabe qué saldrá de la caché y lo cuenta todo como entrada: es prudente. | `CostWeights`, `reserved_tokens` |
| Cortesía y demostración | **Demostración:** comparte el límite de su cuenta padre en los dos sentidos (precisión del 08/12/2026). **Cortesía:** hoy, el mismo límite que cualquier cuenta, porque se guarda como `standard`. Un límite propio llega con el límite por cuenta del superadministrador (RF-SA-03, RF-SA-04), en el Bloque 10. | `metering.py`, `demo_tenant_id` |

### Hecho además en el Bloque 6

- **Tope global:** `global_ai_usage` (migración 0017, la primera función `SECURITY DEFINER`) suma todas las cuentas sin devolver ninguna. Alcanzado el tope, `GlobalLimitReachedError`: el chat responde `unavailable` y la ingesta deja el documento en `ai_unavailable`. No bloquea entre cuentas (precisiones del 08/12/2026).
- **Interruptor del modelo** (`LlmCircuitBreaker`, `application/agent/circuit_breaker.py`): tras 5 fallos seguidos de Claude, 60 s sin llamarlo; cada turno responde `unavailable` al momento. Va por fuera de la contabilidad (`GuardedBinder`): abierto, no reserva nada. El límite de la cuenta, la ruta sin modelo y el plazo total de una respuesta que ya llegaba no cuentan como fallo.
- **Admisión del turno** (S6-04, S6-R-07): `ChatAdmissionGate` (`application/ai_usage/chat_admission.py`) comprueba, solo con lecturas, el interruptor, la ruta con modelo, el límite de la cuenta y el tope global (`AiUsageMeter.check_admission`). Lo hace antes de guardar el mensaje, de abrir la traza y de seudonimizar. Una cuenta sin cupo no gasta CPU de spaCy ni escribe nada. La reserva de cada petición sigue siendo la barrera.
- **Límites del chat por cuenta** (S6-04; Borja, 09/12/2026): `ChatLimitsMiddleware` (`api/middleware.py`) admite 1 turno en curso y 10 por minuto por cuenta. El siguiente recibe un 429 con `Retry-After` antes de leer el cuerpo, y la SPA lo avisa como `busy`. Sin tope global de turnos. Los valores se comprueban en la prueba de carga de RNF-16, en el Bloque 10 (`docs/pendientes.md`).
- **Límites del turno:** `AgentLimits` (6 iteraciones, 4.000 tokens de salida por petición; ADR-019) y, en `ClaudeLlm`, 20 s hasta el primer evento y 60 s en total. La seudonimización del chat tiene 10 s (ADR-030).
- **Solo lectura sin IA (RN-12):** sin suscripción activa, el chat responde 403 `suscripcion-inactiva` antes de abrir el flujo (`StreamChatReply`; `test_chat_sin_suscripcion_activa_responde_403`).
- **Gasto de las evaluaciones de pago** (S6-01, S6-R-01; fuera de la app):
  - `tools/eval_spend.py` lleva el registro acumulado `backend/runs/gasto-evaluaciones.jsonl`, versionado, que solo se amplía y se une con `merge=union`. Sin el fichero no se lanza nada.
  - Lo usan las evaluaciones del Bloque 6 (`measure_agent.py`) y las del Bloque 4, cada una con su presupuesto y las dos contra un tope duro común (`HARD_CAP_USD`, 70 $).
  - La clave de evaluación entra solo por `KAPATAZ_EVAL_ANTHROPIC_API_KEY`, y las comprobaciones de Compose la rechazan en el `.env` y en cualquier servicio.

Pruebas: `test_llm10_limite_por_cuenta_compartido_con_su_espacio_de_demostracion` y `test_llm10_tope_global` (`tests/integration/persistence/test_uso_de_ia_sql.py`), `test_llm10_el_tope_global_suma_todas_las_cuentas_sin_ver_sus_filas` (`test_agente_sql.py`), el bucle cortado en `test_el_bucle_se_corta_en_el_maximo_de_iteraciones` (`test_orquestador.py`) y el escenario «Claude no responde» en `tests/e2e_api/test_chat_sse.py`.

### Queda abierto

**Con la campaña de evaluación de pago** (`docs/pendientes.md`, «Excepción aprobada: evaluaciones de pago del Bloque 6 (fase 3)»):

- **Valores definitivos del límite por cuenta y del tope global.** Datos: coste medio por consulta y por documento, desde `ai_usage`, con el precio del día. **Criterio:** la cuenta típica tiene que caber en su límite, y su coste en la cuota de referencia (29 €/mes, con 150 consultas y 20 documentos al mes; Borja, 04/12/2026). Si el coste de la cuenta típica no cabe en la cuota, se aplica «Qué haría reconsiderarla». El margen sobre la cuenta típica y el tope global los decide Borja con esos datos.
- **Revisar con el uso real** el factor de la reserva (1,5 caracteres por token), los pesos de `CostWeights` con los precios del día y que `ai_usage` coincide con los tokens que informa la API.
- **Tope común de las evaluaciones:** 70 $ frente a unos 132 $ de presupuestos aprobados. Se decide al preparar la campaña, con la segunda copia del registro fuera del repositorio (S6-R-01).

**En otros bloques** (`docs/pendientes.md`):

- Bloque 10:
  - los límites pasan a `platform_settings` y los fija el superadministrador (RF-SA-03), también el de las cuentas de cortesía;
  - `GET /api/usage` (RF-UC-01);
  - la alerta de gasto con su runbook;
  - la prueba de carga de los límites del chat (RNF-16) y la detección de un hilo de seudonimización colgado (S6-R-02).
- Bloque 12: el límite de gasto del espacio de trabajo de producción en la consola de Anthropic, la segunda barrera.

**Estado:** aceptado (Borja, 09/12/2026). Se confirma con datos en la campaña de evaluación de pago: los valores definitivos del límite por cuenta y del tope global.

## Precisiones del Bloque 10 (fase 1, 27/12/2026)

- **El periodo sigue siendo el mes natural** en la hora de España, también con suscripciones (D5). El tope global es mensual, `global_ai_usage` solo admite el inicio de un mes, y con dos calendarios el superadministrador no podría comparar el gasto de las cuentas con el tope. Quien se da de alta a mitad de mes tiene el límite entero.
- **Qué ve el usuario** (RF-UC-01): en Ajustes, el porcentaje usado, la fecha de renovación y, en pequeño, los tokens. Lo da `GET /api/usage` (fase 2).
- **Dónde viven los límites** (fase 5): el límite por defecto y el tope global, en `platform_settings`; el de una cuenta concreta, si es distinto, en la cuenta. Las variables de entorno se retiran. Una cuenta de cortesía usa el límite por defecto salvo que el superadministrador le ponga otro.
  - Hecho en la fase 5 (28/12/2026, migración 0036), con los mismos valores provisionales: `AI_MONTHLY_TOKEN_LIMIT` y `AI_GLOBAL_MONTHLY_TOKEN_LIMIT` ya no existen. El límite propio es `tenants.ai_token_limit`, y su espacio de demostración lo comparte.
  - Los pesos ya no están en el código: `ModelPrices.weights` los saca de los precios del modelo en uso. Con los de `claude-opus-5-6` son los mismos.
- **Alerta de gasto** (fase 19): al 80 % y al 100 % del tope global.

## Precisiones de la fase 15 del Bloque 10 (30/12/2026)

- **Una respuesta parada también cuenta** (S15-01, `seguridad-ia`). La API solo informa la salida al final. Hasta ahora, si el usuario se iba a mitad, la petición se cerraba a cero: con el botón «Parar» se podía gastar sin acercarse al límite. El adaptador informa ahora la entrada en cuanto la API responde, y `MeteredLlm` estima la salida por el texto emitido, a 1,5 caracteres por token, el factor de la reserva. El pensamiento del modelo se paga y no se ve, y ese factor prudente lo compensa en parte.
- **Queda sin contar** una petición cortada antes de que la API responda: no hay cifra, y cobrar la reserva entera saldría caro a quien para nada más enviar. La acotan el máximo de 10 mensajes por minuto y la consola de Anthropic. Se revisa con el uso real, en la campaña de evaluación de pago.
