# Propuesta 03 — Bloque 9: voz

- **Estado:** aprobada por Borja el 22/12/2026, con las recomendaciones D1 a D13, incluida la dependencia `faster-whisper` (D12). Los cambios de §5 están aplicados desde la fase 2.0 (22/12/2026), junto con el diseño `docs/09-diseno-voz.md` y las frases de `evals/speech/`.
- **Fecha:** 22/12/2026
- **Qué es:** fase 1 del Bloque 9. Alcance, decisiones y reparto en fases, sin código. Parte del plan maestro («Bloque 9 — Voz»), de ADR-011, de ADR-026, del modelo de amenazas (T-43 a T-45, P-05) y de `docs/pendientes.md`.

## 1. Resumen

El autónomo dicta en el chat en lugar de escribir (HU-01). El audio se transcribe en nuestro servidor con faster-whisper, el texto aparece editable en la caja del chat y desde ahí sigue el camino de siempre: seudonimización, agente y, si propone algo, la tarjeta que hay que confirmar.

ADR-011 ya decide lo principal: Whisper en nuestro servidor, el audio no sale de él y se borra al terminar. Al bajarlo al código actual salen tres problemas que el plan no resuelve:

1. **El worker no tiene sitio.** Procesa las tareas de una en una: una transcripción esperaría detrás de la lectura de un PDF con OCR, que puede durar minutos, y RNF-14 pide 15 s. Además, ya usa hasta 1,7 GB de sus 2 GiB con jina, spaCy y el OCR (D1).
2. **Abrir audio hostil es otra superficie de ataque.** El navegador sube audio comprimido (WebM u MP4) y descomprimirlo en el servidor es tarea de FFmpeg, con el mismo riesgo que un PDF hostil (T-44). Se puede evitar (D2).
3. **No sabemos qué modelo cabe en RNF-14.** Depende de la CPU que le demos, y la del servidor de referencia no está fijada (D10).

## 2. Decisiones

| # | Pregunta | Recomendación |
|---|---|---|
| D1 | ¿Dónde corre Whisper? | En un contenedor propio, `kapataz-voz`, con la misma imagen, solo la cola `transcripcion` y una tarea a la vez. Sin red de salida y sin la clave de Claude ni la del SMTP. |
| D2 | ¿En qué formato llega el audio? | El navegador lo convierte a WAV PCM de 16 kHz y un canal antes de subirlo. El servidor solo admite eso y comprueba la cabecera con la biblioteca estándar. Ningún decodificador abre audio de fuera. |
| D3 | ¿Dónde espera el audio? | En un volumen en memoria (tmpfs) compartido por la api y `kapataz-voz`: nunca toca el disco ni entra en las copias. Se borra al terminar, también si falla, y una tarea de mantenimiento barre lo que deje un reinicio. |
| D4 | ¿Cómo recibe el texto el navegador? | La subida devuelve un id (202) y el navegador pregunta cada segundo hasta tener el texto. Sin SSE. El texto se borra del servidor al entregarlo o, como mucho, a los 15 minutos. |
| D5 | ¿Cuánto se puede dictar? | 60 s por grabación, con cuenta atrás en los últimos 10 y parada automática. El texto se añade al que ya hay en la caja, así que se dicta en varias tandas. |
| D6 | ¿Cómo se usa el botón? | Pulsar para empezar y pulsar para parar, con opción de cancelar. Sin «mantener pulsado». Nunca envía solo (RF-VO-02). |
| D7 | ¿Qué límites tiene? | Una transcripción en curso por usuario, un ritmo máximo por minuto y un tope diario de 30 minutos de audio por cuenta, en una variable del servidor. Sin chat disponible (cuenta en solo lectura o IA pausada), el micrófono no se ofrece. |
| D8 | ¿De dónde sale el vocabulario de oficio (RF-VO-04)? | De un fichero versionado en el repositorio, común a todas las cuentas, dentro de los 224 tokens que admite Whisper. El vocabulario por cuenta (nombres del catálogo) no entra. |
| D9 | ¿En qué idiomas? | Solo español, fijado en la llamada, sin detección automática. |
| D10 | ¿Qué modelo? | Se miden `base`, `small` y `large-v3-turbo` en int8, con 1 y 2 CPU. Borja elige con las cifras: el de menor error que cumpla RNF-14. Va dentro de la imagen, fijado con su huella como los embeddings. RNF-14 se mide en el portátil con los límites del contenedor y se repite en el servidor de referencia en el Bloque 12, como el reindexado. |
| D11 | ¿Cómo se mide el error? | 40 frases de oficio escritas por nosotros, sin datos reales, que Borja graba con su móvil. Las grabaciones no entran en git. Se anotan el WER y el acierto en los términos de oficio, con un script propio. |
| D12 | ¿Qué dependencias entran? | `faster-whisper`, **dependencia nueva**, que trae `ctranslate2` y `av` (PyAV, con FFmpeg dentro). `onnxruntime`, `tokenizers` y `huggingface-hub` ya están por fastembed. Para el WER, ninguna. |
| D13 | ¿Se prueba en un móvil real? | Sí, en este bloque, con el móvil de Borja por el HTTPS local, y con la prueba del Bloque 1 que sigue pendiente. El sistema que no se pueda probar (Android o iOS) sigue en la excepción de antes de la 1.0.0. |

### Por qué, en las que más pesan

**D1.** Hay dos alternativas:

- **En el worker actual.** Es lo que dice ADR-011, pero con una tarea a la vez el usuario esperaría al PDF de otro, y subir la concurrencia haría competir a Whisper con el OCR dentro del mismo límite de CPU y memoria.
- **En la api.** Comparte CPU con el chat y ya carga jina y spaCy.

Un contenedor aparte se dimensiona y se mide por separado y no cambia lo ya medido del worker; además resuelve el pendiente de memoria del Bloque 9. Como solo transcribe, no recibe secretos que no necesita y no tiene salida a internet: si un audio explotara algo, no hay nada que robar ni adónde mandarlo. El coste es un servicio más en Compose, con la misma imagen y el mismo latido.

**D2.** Mandar el audio comprimido sube menos datos (unos 0,5 MB por minuto, frente a unos 1,9 MB en WAV), pero obliga a descomprimirlo en el servidor con FFmpeg dentro de un proceso aislado, como los PDF (P-05). Convertirlo en el navegador con Web Audio aprovecha que cada navegador sabe leer lo que él mismo graba, y el servidor solo valida una cabecera de 44 bytes y una duración. P-05 deja de hacer falta y T-44 se cierra sin proceso aislado. 1,9 MB por minuto se sube en pocos segundos con 4G; con mala cobertura en la obra es lo más débil de esta opción, y por eso el límite de D5 es corto.

**D3.** La alternativa es guardar el audio en `kapataz-uploads`, que está en disco y entra en las copias del Bloque 10. Con un tmpfs, un fallo o un reinicio nunca dejan voz en disco (T-45). Guardarlo en la base de datos lo dejaría en el WAL y en sus copias.

**D10.** Las cifras públicas son de máquinas con muchos núcleos y en inglés. Con 1 CPU, `small` puede quedarse justo en RNF-14 y `large-v3-turbo` probablemente no llegue. Medir tres tamaños cuesta poco y evita elegir a ciegas. El modelo pesa en la imagen de unos 150 MB (`base`) a unos 1,6 GB (`turbo`).

## 3. Alcance

### Entra

- **Endpoint de transcripción** (RF-VO-02), puerto `TranscriptionPort`, `FakeTranscription` para las pruebas y el CI, y adaptador `FasterWhisper`.
- **Contenedor `kapataz-voz`** con su cola, sus límites y su latido; modelo fijado dentro de la imagen; arranque sin red.
- **Borrado del audio** al terminar, al fallar y tras un reinicio, y del texto al entregarlo (RF-VO-03).
- **Vocabulario de oficio** configurable (RF-VO-04).
- **Botón de micrófono** en el chat: grabación, conversión a WAV, estados visibles, accesibilidad y texto editable (RF-VO-01, RF-MO-02).
- **Límites** de D5 y D7.
- **Evaluación:** WER, acierto de términos de oficio y RNF-14 con cada modelo candidato.
- **Prueba en móvil real** y escenario «presupuesto por voz» de extremo a extremo, con el LLM falso.

### No entra

| Qué | Dónde |
|---|---|
| Transcripción mientras se habla, en directo | Fuera de la v1 |
| Vocabulario por cuenta (nombres del catálogo en el prompt) | Fuera de la v1; se reconsidera con el WER medido |
| Catalán, gallego y euskera | Fuera de la v1 |
| Dictar en los formularios (presupuesto, factura) | Fuera de la v1: la voz entra por el chat |
| Respuestas habladas | Fuera de la v1 |
| El escenario de presupuesto por voz con Claude real | Campaña de evaluación de pago, antes de la 1.0.0 |
| RNF-14 en el servidor de referencia | Bloque 12 (D10) |

### De `docs/pendientes.md`

- **Se resuelve aquí:** la memoria del worker con Whisper (D1).
- **Se puede resolver aquí:** la prueba del Bloque 1 con un móvil real, con el menú de compartir del PDF (D13).

## 4. Cómo funciona para el usuario

1. En el chat, junto a la caja de texto, hay un botón de micrófono.
2. La primera vez, el navegador pide permiso. Si se deniega, la app explica cómo darlo y el chat sigue funcionando por escrito.
3. Pulsa y habla. Ve que está grabando y el tiempo que lleva; en los últimos 10 segundos, una cuenta atrás. Puede cancelar.
4. Pulsa otra vez para parar. La app dice «Transcribiendo…» y, si hay cola, «En cola…».
5. El texto aparece en la caja, detrás de lo que hubiera. Lo corrige si hace falta y lo envía, o vuelve a pulsar para seguir dictando.
6. Si no se ha entendido nada, la app lo dice y la caja no cambia.

Si el agente prepara un presupuesto con lo dictado, las cantidades y los precios se ven en la tarjeta antes de confirmar, igual que si se hubiera escrito.

## 5. Cambios en la especificación

| ID | Cambio propuesto |
|---|---|
| RF-VO-01 | Pulsar para empezar y para parar, con cancelación; 60 s por grabación; el texto se añade al de la caja; sin chat disponible, no hay micrófono |
| RF-VO-02 | El navegador sube WAV PCM de 16 kHz y un canal; solo español |
| RF-VO-03 | El audio espera en memoria, nunca en disco; el texto transcrito se borra al entregarlo o a los 15 minutos |
| Glosario | «Transcripción» |

| Documento | Cambio |
|---|---|
| ADR-011 | Contenedor propio (D1), WAV desde el navegador (D2), tmpfs (D3), límites (D7) y modelo elegido con sus cifras (D10) |
| ADR-026 | Cola `transcripcion` en un worker aparte |
| ADR-022 | `faster-whisper` y el modelo fijado con su huella |
| `docs/02-arquitectura.md` | El contenedor nuevo y sus redes |
| `docs/03-modelo-amenazas.md` | A-06 en memoria; T-44 se cierra con D2 y P-05 se retira; T-43 con D7 |
| Plan maestro, Bloque 9 | Las fases de §7 y el criterio de terminado con D10 y D13 |

## 6. Solución técnica

- **Migración:** tabla de transcripciones con RLS: cuenta, usuario, estado, duración, texto (vacío tras entregarlo), código de error y fechas. Sirve para D4 y para contar los minutos de D7.
- **Subida:** cuerpo máximo de unos 2 MiB (60 s de WAV y la cabecera). Cabecera RIFF/WAVE con PCM de 16 bits, un canal y 16 kHz, y duración entre 0,5 y 60 s. Cualquier otra cosa, 415 o 422 antes de encolar.
- **Tarea:** lleva solo identificadores y fija la cuenta como las demás (ADR-026). El audio se borra en un `finally`; si el contenedor muere a mitad, la tarea de mantenimiento lo barre.
- **Whisper:** idioma `es`; vocabulario como prompt inicial; filtro de silencios (VAD, con el `onnxruntime` que ya está); sin condicionar cada trozo en el anterior; tantos hilos como CPU tenga el contenedor, porque con más se frena solo. Modelo cargado al arrancar para no pagarlo en la primera petición.
- **Alucinaciones:** con silencio o ruido, Whisper inventa frases como «Subtítulos realizados por la comunidad de Amara.org». Se descartan las conocidas, y un resultado vacío devuelve «no se ha entendido».
- **Navegador:** MediaRecorder con el formato que admita cada uno (WebM con Opus o MP4 con AAC), `decodeAudioData` y remuestreo a 16 kHz con `OfflineAudioContext`. Se suelta el micrófono al parar, también si se cambia de pantalla.
- **Logs:** duración, modelo y tiempos; nunca el texto.
- **Pruebas:** con `FakeTranscription` en el CI; las de ADR-011 (borrado, texto editable, vocabulario, arranque sin red) y las de LLM10 con audio excesivo. El E2E graba con el audio falso de Chromium (un WAV fijo). WebKit no tiene micrófono falso en Playwright: iOS se cubre con D13.

### Riesgos

| Riesgo | Cómo se trata |
|---|---|
| Ningún modelo cumple RNF-14 con un WER aceptable | D10 lo dice con cifras; las salidas son más CPU para `kapataz-voz` o un modelo menor, y lo decide Borja |
| Una cifra o un precio mal transcritos | Texto editable antes de enviar, y la tarjeta de la propuesta enseña cantidades y precios antes de confirmar. El LLM no calcula importes |
| Safari en iOS cambia su comportamiento con el micrófono en la PWA instalada | D13 y la prueba de antes de la 1.0.0 |
| Subida lenta con mala cobertura | D5; el error de red no pierde el texto que ya había en la caja |
| `kapataz-voz` sin memoria | Límite propio medido con el modelo elegido en la fase 2.3 |

## 7. Fases

Una por sesión, en la rama `bloque-09-voz` y con un solo PR al final.

| Fase | Contenido |
|---|---|
| 2.0 | Especificación, ADR, modelo de amenazas, diseño de la pantalla (`docs/09-diseno-voz.md`) y las 40 frases de la evaluación |
| 2.1 | Backend con `FakeTranscription`: migración, puerto, endpoint, cola, validación del WAV, borrado y límites |
| 2.2 | Adaptador `FasterWhisper` y herramienta de evaluación; WER, términos de oficio y tiempos de cada modelo. Borja elige el modelo |
| 2.3 | Imagen y Compose: modelo fijado, `kapataz-voz`, tmpfs, arranque sin red y memoria medida |
| 2.4 | SPA: botón, grabación, conversión, estados, accesibilidad y E2E con audio falso |
| 2.5 | Móvil real y escenario de presupuesto por voz de extremo a extremo |
| 3 | Revisión de seguridad y sus arreglos |
| 4 | Revisión de cierre y documentación |

👤 **Borja:** grabar las 40 frases con el móvil entre la fase 2.0 y la 2.2, y decir qué móviles hay para la 2.5.

**Criterio de terminado:** el del plan maestro (WER anotado, RNF-14 medido y presupuesto por voz de extremo a extremo en el móvil), con RNF-14 medido en el portátil con los límites del contenedor (D10) y el móvil de Borja (D13).

**Sin coste de IA:** todo se prueba con el LLM falso. Whisper corre en local y no cuesta dinero.

## 8. Siguiente paso

Con la propuesta aprobada, la fase 2.0 aplica los cambios de §5 en el plan, la especificación y los ADR, y pasa a `HANDOFF.md` lo que se resuelve de `docs/pendientes.md`.
