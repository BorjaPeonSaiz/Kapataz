# ADR-030 — Seudonimización antes de Claude

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-04. Borja aprueba, en la fase 1 del Bloque 6, la excepción de los bloques del propio modelo dentro del turno y la tabla de equivalencias del chat por petición. Ver «Precisiones del Bloque 6 (Borja, 04/12/2026)».
- **Modificado:** 2026-12-09 (cierre parcial). La seudonimización del chat está construida y probada sin modelo. Las medidas con Claude real (RNF-17 en el chat y RNF-06 con y sin seudónimos) esperan a la campaña de evaluación de pago (Borja, 09/12/2026). Ver «Cierre en el Bloque 6».
- **Modificado:** 2026-12-09 (aceptado). Borja lo acepta; la campaña de evaluación de pago lo confirma con datos (`docs/adr/README.md`). S4-05 pasa a la evaluación con Claude real del Bloque 4 y SL2-03 se arregla en el Bloque 6. Ver «Cierre en el Bloque 6».
- **Modificado:** 2026-12-23. Bloque 9b, fase 1: los proveedores entran en el diccionario de la cuenta y RNF-17 se amplía a ellos. Ver «Precisiones del Bloque 9b». La decisión no cambia.
- **Modificado:** 2027-01-02. Los datos anteriores de clientes, proveedores y del propio profesional siguen en el diccionario (S10-54; Borja, 02/01/2027). Ver «Precisiones de S10-54». La decisión no cambia.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RN-11, RNF-01, RNF-17, RNF-06, RF-AC-05, RF-VO-03, RF-IN-03
- **Se cierra en:** Bloque 6, en lo que no necesita Claude real (cierre parcial y aceptación el 09/12/2026, ver «Cierre en el Bloque 6»). Se confirma con datos en la campaña de evaluación de pago (fase 6 del Bloque 4 y fase 3 del Bloque 6), antes de la 1.0.0: RNF-17 en el chat y RNF-06 con y sin seudónimos.

## Contexto

Kapataz envía texto a la API de Claude para clasificar y extraer documentos y para responder en el chat. Ese texto contiene nombres, NIF, direcciones, emails y teléfonos de los clientes y proveedores del autónomo, y sus propios datos. Anthropic almacena los datos en Estados Unidos y no hay tratamiento solo en la UE (ADR-029).

RN-11 exige que el servidor sustituya esos datos por seudónimos antes de enviar nada, que a Claude nunca llegue un PDF, una imagen ni un audio, y que si la seudonimización falla la petición no se envíe. RNF-17 fija el objetivo: 0 NIF, emails, teléfonos, IBAN o nombres de clientes registrados en lo enviado, y al menos el 98 % de los nombres no registrados detectados.

Los datos seudonimizados siguen siendo datos personales (considerando 26 del RGPD): esto reduce el riesgo, no cambia los papeles de RGPD (ADR-029). Además, la extracción tiene que seguir alcanzando RNF-06 sobre texto seudonimizado.

## Opciones consideradas

1. **Enviar el texto en claro y confiar en el contrato con Anthropic.**
   - Ventajas: máxima calidad y ninguna pieza extra.
   - Inconvenientes: incumple RN-11 y RNF-01; todo dato de cliente sale de la UE.
2. **Anonimización irreversible.**
   - Ventajas: menos riesgo si el texto se filtra.
   - Inconvenientes: el usuario necesita ver «Marta López García» en la respuesta; sin restitución, el chat y la extracción no sirven.
3. **Solo patrones** (NIF, IBAN, email, teléfono).
   - Ventajas: determinista y rápido.
   - Inconvenientes: no detecta nombres ni direcciones; incumple RNF-17.
4. **Diccionario de la cuenta, patrones y Presidio con spaCy `es_core_news_md`, con restitución en el servidor.**
   - Ventajas: los datos conocidos se sustituyen siempre; los patrones cubren identificadores; Presidio detecta nombres y direcciones no registrados; todo corre en nuestro servidor.
   - Inconvenientes: el reconocimiento de nombres no es perfecto; cuesta algo de calidad en la extracción.
5. **Modelo de lenguaje propio en nuestro servidor, sin enviar nada fuera.**
   - Ventajas: ningún dato sale.
   - Inconvenientes: un servidor con GPU fuera del presupuesto de un VPS; calidad inferior en tool use y extracción (ADR-005).

## Decisión

Opción 4.

- **Tres capas** en `PseudonymizerPort` (`PresidioPseudonymizer`):
  1. diccionario de la cuenta: clientes, proveedores y datos del profesional registrados;
  2. patrones: NIF, IBAN, email y teléfono;
  3. Presidio con spaCy `es_core_news_md` para nombres y direcciones no registrados.
- **Puerta única:** `LlmPort` solo acepta `SanitizedPrompt`. Solo `PseudonymizerPort` puede construirlo. No hay otro camino hacia el SDK de Anthropic.
- **Fallo cerrado:** cualquier error de la seudonimización impide el envío.
- **Restitución en el servidor:** Claude ve `[CLIENTE_1]`; la tabla de equivalencias (`Alias`) se queda en el servidor y se restituye antes de responder, también durante el streaming y cuando un seudónimo llega partido entre dos fragmentos. Un seudónimo desconocido no se restituye.
- **Todo lo que va a Claude pasa por aquí:** mensajes, transcripciones, fragmentos recuperados, resultados de herramientas, reintentos y errores.
- **Nunca se envía** un PDF, una imagen ni un audio: el texto se obtiene en nuestro servidor (ADR-010, ADR-011).
- La tabla de equivalencias no se guarda en logs ni en `agent_runs`.
- **Custodia en la ingesta** (Borja, 24/11/2026): la tabla es de cada documento y vive solo en memoria mientras dura la tarea. No se guarda en ningún sitio; si la tarea falla, se rehace al reintentar.
- El usuario sabe, antes de usar la IA, que Anthropic recibe solo texto seudonimizado (RNF-01).

## Consecuencias

- **Positivas:**
  - Los datos registrados nunca salen en claro.
  - Una sola puerta hacia Claude, fácil de revisar y de probar.
  - El riesgo residual se mide, no se supone.
- **Negativas y mitigación:**
  - Un nombre no registrado en texto libre puede escaparse. Se mide con RNF-17 y se documenta como riesgo residual.
  - La extracción puede perder precisión. Se mide comparando con y sin seudónimos sobre datos sintéticos (Fase 4).
  - Presidio y spaCy añaden latencia y memoria. Se miden contra RNF-04 y RNF-05.
- **Qué haría reconsiderarla:** que RNF-17 o RNF-06 no se alcancen con esta combinación, o que Anthropic ofrezca tratamiento solo en la UE con garantías que cambien el análisis de ADR-029.

## Pendiente para cerrar

Se mide por primera vez en el Bloque 4, con la evaluación de extracción con Claude real sobre los datos sintéticos del Bloque 3. Se cierra en el Bloque 6, al cubrir también el chat (desde el 09/12/2026, las medidas con Claude real se confirman en la campaña de evaluación de pago; ver «Cierre en el Bloque 6»):

- **RNF-17 medido:** fugas de NIF, emails, teléfonos, IBAN y nombres registrados, y porcentaje de nombres no registrados detectados, incluidos nombres en conceptos de línea, direcciones de obra y mensajes dictados.
- **RNF-06 medido** sobre texto seudonimizado y diferencia frente al texto en claro (coste de la privacidad).
- **Modelo de spaCy:** si `es_core_news_md` basta o hace falta otro.
- **Alcance de los seudónimos:** si `[CLIENTE_1]` es estable por conversación, por documento o por cuenta, y cómo afecta al prompt caching sin mezclar cuentas.
- **Seudonimización del chat** (Bloque 6): mensajes, resultados de herramientas y fragmentos recuperados, con los nombres reales restituidos también durante el streaming. RNF-17 se vuelve a medir con lo que capturan las evaluaciones del agente.
- ~~Qué datos del profesional se seudonimizan.~~ **Resuelto:** RNF-01 y RN-11 incluyen los nombres, NIF, direcciones y datos de contacto del propio profesional.
- ~~Si el cierre en el Bloque 4 cubre el chat.~~ **Resuelto:** el Bloque 4 hace la primera medición y el ADR se cierra en el Bloque 6.

## Verificación

- Escenario «Claude no ve los datos del cliente» (`@pytest.mark.req("RN-11")`).
- `test_llm02_payload_sin_datos_personales`: captura en `LlmPort` de toda la suite; ningún dato personal de los datos sintéticos (`req("RNF-17")`).
- `test_a10_seudonimizacion_falla_cerrada` (`req("RN-11")`, `owasp("A10")`).
- `test_llm05_seudonimo_desconocido` y prueba de restitución con el seudónimo partido entre dos fragmentos.
- Prueba de que a `LlmPort` nunca llega un PDF, una imagen ni un audio.
- Prueba de que la tabla de equivalencias no aparece en logs ni en `agent_runs`.
- Regla de import-linter: solo `infrastructure/llm` importa el SDK `anthropic`; `domain` y `application` no lo importan.
- Evaluación de fugas de la Fase 4 (`pytest -m llm`, fuera de CI).

## Precisiones del Bloque 6 (Borja, 04/12/2026)

Aprobadas en la fase 1 del Bloque 6. Concretan la propuesta para el chat sin cambiar las tres capas, la puerta única ni el fallo cerrado.

- **Excepción explícita a «solo `SanitizedPrompt`»:** los bloques que produjo el propio modelo dentro del mismo turno, el pensamiento firmado y los `tool_use`, se le devuelven tal cual en las iteraciones siguientes del bucle, porque la API lo exige. No son texto nuestro: salieron de Claude, que ya ve solo seudónimos. Solo los construye el adaptador (`infrastructure/llm`) a partir de la respuesta que recibió; el resto del código no puede crearlos ni meterles texto. Todo lo demás que va a Claude, incluidos los resultados de herramientas, sigue pasando por `SanitizedPrompt`.
- **Tabla de equivalencias del chat, por petición:** se reconstruye en cada turno desde la conversación guardada y el diccionario de la cuenta, y **nunca se guarda**: ni en la base de datos, ni en `agent_runs` o `agent_steps`, ni en logs. Lo que se guarda de la conversación es el texto real, en la base de datos, con RLS y durante 90 días.

## Cierre en el Bloque 6 (09/12/2026)

**Decisión de Borja (09/12/2026): aceptado.** La campaña de evaluación de pago lo confirma con datos, como cualquier ADR aceptado con un bloque posterior (`docs/adr/README.md`).

Cierre parcial en la fase 4 del Bloque 6. Borja decidió el 04/12/2026 cerrar este ADR a medias, con los datos del chat. La extracción y la clasificación esperan a la fase 6 del Bloque 4. El 09/12/2026 aplazó también la parte de pago del chat, así que lo que necesita Claude real queda para una sola campaña antes de la 1.0.0. Las tres capas, la puerta única y el fallo cerrado no cambian.

### Decidido y hecho

- **Seudonimización del chat** (`application/agent/privacy.py`, `ChatPrivacy`): una tabla de equivalencias por petición, que nace con el turno y no se guarda nunca. Se reconstruye desde la conversación guardada y el diccionario de la cuenta, en el mismo orden cada vez, así que el mismo cliente tiene el mismo seudónimo en todo el turno. Pasan por ella el historial (los 10 últimos mensajes), el mensaje con la fecha de hoy y cada resultado de herramienta; todo sale como `SanitizedPrompt`. El prompt de sistema no pasa (Borja, 04/12/2026): no lleva datos de la cuenta.
- **Restitución** con dos caras (P-06):
  - lo que lee el usuario, con todos los seudónimos de la tabla, mientras llega el texto y también cuando un seudónimo llega partido (`StreamRestorer`);
  - lo que el modelo manda a una herramienta, solo con los tipos que admite cada campo (`application/agent/tool_specs.py`): en un campo de nombre, solo cliente, proveedor, profesional, persona u organización; en uno de lugar, solo lugar o dirección; en los demás, nada. Un `[NIF_1]` en un campo de nombre se queda como está.
- **Seudónimos y etiquetas que trae el texto:** `neutralize_aliases` (`infrastructure/privacy/rules.py`) busca también en la vista compatible: un `[CLIENTE_1]` con un invisible dentro o con letras de ancho completo se lee como un seudónimo. Cambia solo el primer y el último carácter, y la longitud no varía. Las etiquetas de datos se neutralizan igual (`neutralize_tags`, ADR-019).
- **Fallo cerrado con tiempo máximo** (S6-04): `PresidioPseudonymizer` calcula en un hilo propio y, en el chat, espera como mucho 10 s contando la cola (60 s la primera vez, que carga spaCy). Si se agota, `PseudonymizationError`: no se envía nada y el turno acaba en `unavailable`. La admisión del turno (ADR-028) va antes, así que una cuenta sin cupo no llega a seudonimizar.
- **Bloques del propio modelo** (precisión del 04/12/2026): `ModelTurn` (`application/ports/model_turn.py`) solo lo acuña `infrastructure/llm`.
- **Fragmentos y resultados:** el texto de terceros va como `UntrustedText`, seudonimizado y delimitado (ADR-019). Los fragmentos de las trampas del generador pasan por el seudonimizador con fallo cerrado (`tests/security/test_s5_07_trampas_en_resultados.py`).
- **Custodia:** la tabla no está en la base de datos, ni en `agent_runs` o `agent_steps`, ni en los logs. Las conversaciones se borran a los 90 días con una tarea periódica del worker (`SqlConversationRetention`).

### Puntos de «Pendiente para cerrar» que quedan resueltos

- **Alcance de los seudónimos:** por documento en la ingesta (Borja, 24/11/2026) y por petición en el chat (04/12/2026). Nunca por cuenta. El prefijo que se cachea (herramientas y prompt de sistema) no lleva seudónimos ni datos de la cuenta, y la fecha va en el mensaje. Así el prefijo es el mismo para todas las cuentas y el caché no las mezcla.
- **Modelo de spaCy:** `es_core_news_md` basta. En la parte sin Claude de RNF-17 (ejecución `rnf17-2026-11-25`, `docs/04-evaluacion-ia.md` §7.2) dio 0 fugas de datos registrados y un 98,51 % y un 98,74 % de nombres no registrados detectados, sobre un umbral del 98 %. Su memoria en la api, junto con jina, se está midiendo (`docs/pendientes.md`, «Memoria de la api con jina y spaCy juntos»).
- **Seudonimización del chat:** hecha (arriba). Falta volver a medir RNF-17 con lo que capture la campaña (abajo).
- **Riesgo residual de S4-14**, aceptado por Borja el 29/11/2026: anotado en `docs/03-modelo-amenazas.md` §7.1 (R-17).

### Queda abierto, con la campaña de evaluación de pago

- **RNF-17 en el chat,** con lo que capture `RecordingChatLlm` en la evaluación del agente (`docs/04-evaluacion-ia.md` §4.2, parte con Claude). **Criterio:** 0 NIF, emails, teléfonos, IBAN y nombres registrados en lo enviado, y al menos un 98 % de nombres no registrados detectados.
- **RNF-06 con y sin seudónimos** (coste de la privacidad en la extracción), en el tramo 2 de la fase 6 del Bloque 4. **Criterio:** RNF-06 se cumple sobre texto seudonimizado. Si no, se aplica «Qué haría reconsiderarla».

Decididos por Borja el 09/12/2026:

- **S4-05** (identificadores de clientes no registrados deformados por el OCR): pasa a la «Excepción aprobada: evaluación con Claude real del Bloque 4 (fase 6)» de `docs/pendientes.md`, que es la que mide la extracción de las páginas de OCR.
- **SL2-03** (invisibles que no son de formato en la vista compatible): se arregla en el Bloque 6 (`ingeniero-ia`).

**Estado:** aceptado (Borja, 09/12/2026). Se confirma con datos en la campaña de evaluación de pago: RNF-17 en el chat y RNF-06 con y sin seudónimos.

## Precisiones del Bloque 7 (revisión de seguridad, 15/12/2026)

No cambian la decisión: corrigen dos caminos por los que un dato que había que tapar llegaba en claro en el resultado de una herramienta (hallazgo S7-01).

- **Lo que ya se ha tapado en el turno se tapa siempre.** El nombre de un cliente nuevo, que el mensaje lleva como `[PERSONA_1]`, vuelve restituido en el resultado de `proponer_presupuesto`, y spaCy no suele reconocerlo dentro de un JSON: en 71 de 97 casos con nombres sintéticos salía en claro. `ChatPrivacy` pide ahora `reuse_aliases`: los nombres y lugares de la tabla se buscan como una capa más, por detrás del diccionario y los patrones, con su mismo seudónimo, y la comprobación final los incluye. Con el arreglo, 0 de 97.
  - Una sola palabra se busca con sus mayúsculas («Luz» no tapa «punto de luz») y con o sin tildes. No se busca un resto con menos de tres letras o sin ninguna mayúscula.
  - La forma corta de un nombre (nombre y primer apellido, o los dos apellidos) se tapa con un seudónimo propio, porque puede ser de otra persona.
  - Nunca toca lo que escribe la aplicación: etiquetas, claves de JSON y marcadores (S7-R-02).
  - Queda un hueco: un mensaje del historial no se repasa si el nombre se reconoce por primera vez en uno posterior (S7-R-03, `docs/pendientes.md`).
  - La ingesta no lo usa: su medida de RNF-17 y las evaluaciones de la extracción se hicieron sin esta capa.
- **Los textos de un resultado van en una sola línea.** JSON escribe un salto como `\n`, y con la «n» pegada ni el diccionario ni los patrones veían el dato que empezaba la línea: ni un cliente registrado ni un NIF, un teléfono o un IBAN. Venía del Bloque 6 y afectaba a los conceptos de varias líneas; los fragmentos de la búsqueda ya iban en una sola.
- **Las comillas escapadas** (`\"`) de un nombre registrado, como `Bar "El Puerto"`, ya no impiden encontrarlo. El patrón lleva cada forma entera como alternativa: un escape opcional por carácter tenía un retroceso exponencial que paraba la api (S7-R-01, corregido antes de integrar).
- **Un nombre se busca con cualquier tilde del alfabeto latino**, no solo con las del español (S7-R-05). Con «ă», «ę», «ő» o «å», un nombre no casaba consigo mismo, tampoco uno registrado, y la comprobación final usaba el mismo patrón. Venía del Bloque 4 y afectaba también a la ingesta. Con 14 nombres rumanos, polacos, checos y de otros países y Presidio real, 0 fugas.
- **Un nombre pegado a otro dato** se busca otra vez en la salida antes de fallar (S7-R-04): un documento preparado para ello dejaba el chat sin respuesta.
- El 98 % de nombres no registrados de RNF-17 se midió sobre documentos, no sobre resultados de herramientas. La campaña de pago tiene que medirlo también ahí.

Pruebas: `test_lo_tapado_en_el_mensaje_no_vuelve_en_claro_en_el_resultado` (con Presidio real), `test_un_dato_tras_un_salto_o_un_control_no_se_esconde_en_el_escape_de_json`, `test_un_cliente_con_comillas_o_barra_en_el_nombre_se_tapa_dentro_del_json` y, en `test_rules.py`, las de «lo que ya está en la tabla» y `test_un_nombre_con_cualquier_tilde_casa_consigo_mismo`.

## Precisiones del Bloque 9b (fase 1, 23/12/2026)

La decisión no cambia. Lo que añade el bloque:

- **Proveedores en el diccionario de la cuenta.** `AccountDictionary` incluye los proveedores confirmados (`suppliers`, ADR-036) con su nombre, su NIF y su dirección, como `[PROVEEDOR_n]` (`AliasKind.SUPPLIER`, que ya existe). Vale para la ingesta y para el chat, incluidos los resultados de `buscar_proveedores`, `total_comprado` y `precio_de_coste`.
- **Un proveedor nuevo aún no está registrado** cuando se lee su primer documento: lo tapan los patrones (su NIF) y Presidio (su nombre), como un nombre no registrado. Muchos proveedores son autónomos con nombre de persona, así que pesan en el 98 % de RNF-17.
- **RNF-17 se amplía:** 0 NIF y 0 nombres de proveedores registrados en lo enviado, medido también sobre el dataset de compras (ADR-020).
- **NIF-IVA (fase 4, 26/12/2026):** los patrones tapan también el NIF con el prefijo «ES» y los NIF-IVA de los demás países de la UE, estén registrados o no. La medida sobre el dataset de compras los encontró en claro (`docs/04-evaluacion-ia.md` §7.12). Valen igual para el índice de búsqueda y los logs, que usan la misma forma del dominio (`TAX_ID_SHAPE`).
- **Fotos:** a Claude solo llega el texto del OCR, nunca la imagen ni el PDF generado (RN-11, ADR-010).
- Verificación: el diccionario de la cuenta incluye los proveedores y no los de otra cuenta (`req("RN-10")`); en el dataset de compras, lo que captura `FakeLlm` no contiene ningún NIF ni nombre de proveedor registrado (`req("RNF-17")`).

## Precisiones de S10-54 (02/01/2027, migraciones 0042 y 0043)

La decisión no cambia. Al corregir un cliente o un proveedor, o al fusionar dos proveedores, lo que dejaba de estar en la ficha salía del diccionario, aunque siguiera en una conversación o en un documento. Borja decidió el 02/01/2027 guardarlo.

- **Qué se guarda:** el nombre, el NIF y la dirección que ya no están en la ficha, en `former_party_data`, en la misma transacción que los cambia. Al fusionar, los del absorbido, actuales y anteriores, pasan al que se queda.
- **Del propio profesional** (migración 0043): lo que cambia o quita en «Mis datos», que son su nombre, nombre comercial, NIF, domicilio, teléfono, email e IBAN, en la misma transacción que lo guarda. Si el nombre comercial pasa a ser la razón social, o al revés, no es anterior.
- **Para qué:** solo para el diccionario de la cuenta. No salen en ninguna pantalla ni en ninguna respuesta de la API. Cada uno tiene su propio seudónimo, así que Claude no sabe que `[CLIENTE_1]` y `[CLIENTE_2]` son la misma persona, y al restituirlo sale como estaba escrito. Si vuelve a coincidir con el de la ficha salvo en mayúsculas, tildes o separadores, comparten seudónimo y sale como está ahora.
- **Qué no se guarda:** un valor con menos de tres letras o cifras («-», «x», «s/n») ni un NIF sin cifras («NIF», un rótulo leído como valor), porque taparlos en todos los textos solo estorbaría; tampoco lo que solo cambia en mayúsculas, tildes o espacios, que ya tapa el dato de la ficha. Un «-» o un NIF sin cifras en una ficha de ahora tampoco entra ya en el diccionario: la comprobación final lo encontraba en casi cualquier texto y la cuenta se quedaba sin IA.
- **En un escaneado,** si el OCR repite una mala lectura que el usuario ya corrigió, se restituye el dato corregido: uno de la ficha mal leído va antes que uno anterior igual.
- **Cuánto duran:** lo que dure su cliente o proveedor, y los del profesional, lo que dure la cuenta; se borran con ellos. Uno suelto se quita con `kapataz-admin forget-former-data` (`docs/operacion/despliegue.md` §4.9), si alguien pide que se suprima. Si sigue en una ficha o en «Mis datos», no quita nada y lo dice. Desde entonces solo lo tapan los patrones y el reconocimiento de nombres.
- **Formas impresas** (revisión de la 0043): un teléfono registrado, de ahora o anterior, se reconoce también con paréntesis, con barra, con «34» sin «+» y, si es extranjero, con «00»; y una cuenta española registrada, también sin el «ESxx». Antes salían en claro. Los patrones de los no registrados no cambian, porque taparían fechas y números de documento.
- **Límites:**
  - no se rellena lo corregido antes de la migración 0042 ni lo que el profesional cambió antes de la 0043. Las facturas emitidas y los presupuestos enviados llevan copia de parte, pero aún no hay cuentas con datos reales;
  - un nombre mal leído que sea una expresión corriente («Factura simplificada»), o un nombre comercial genérico («Fontanería»), se sigue tapando en todos los documentos después de corregirlo, y puede estorbar a la extracción. Se quita con la misma orden;
  - entran los 10.000 más recientes de clientes, otros tantos de proveedores y otros tantos del profesional;
  - los prompts dicen que `[PROFESIONAL_1]` es el autónomo. Si un texto lleva también un nombre anterior o el comercial, hay `[PROFESIONAL_2]`, y no lo explican: se mide en la campaña de pago (`docs/pendientes.md`).
- **Verificación:** `tests/integration/documents/test_datos_anteriores.py` (`req("RN-11")`, `req("RNF-17")`, `req("RN-10")`), con un NIF británico, que ningún patrón reconoce.
