# ADR-011 — Voz con faster-whisper en nuestro servidor

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-22. Borja aprueba la propuesta 03 del Bloque 9 (D1 a D13): Whisper en un contenedor propio, WAV convertido en el navegador, audio en memoria, límites y cómo se elige el modelo. Ver «Precisiones del Bloque 9». Sigue aceptado; se cierra con el modelo elegido y sus cifras en el Bloque 9.
- **Modificado:** 2026-12-23. Cierre del Bloque 9 sin la medida con grabaciones ni la prueba en móvil (excepción aprobada por Borja, `docs/pendientes.md`): `base` queda como modelo provisional y el ADR se cierra con la medida, antes de la 1.0.0. Se añaden los arreglos de la revisión de seguridad: rol propio de la base de datos, tope diario con la demostración, huecos de subida y tmpfs lleno. Sigue aceptado.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-VO-01, RF-VO-02, RF-VO-03, RF-VO-04, RF-MO-02, RN-11, RNF-01, RNF-14

## Contexto

El autónomo dicta presupuestos y preguntas desde el móvil, en la obra o al salir de ella (HU-01). Claude no transcribe audio, así que hace falta otra pieza.

Fuerzas:

- La voz y lo que se dice (nombres, direcciones) son datos personales. El audio no se conserva ni se envía a terceros (RF-VO-03), y a Claude nunca llega un audio (RN-11).
- Vocabulario de oficio: diferencial, magnetotérmico, rozas, alicatado, solera (RF-VO-04).
- Un audio de 30 s se transcribe en menos de 15 s en el servidor de referencia (RNF-14).
- El servidor es un VPS que comparte CPU entre la API, el OCR y los embeddings (ADR-014).
- Debe funcionar en Chrome, Edge y Safari, en Android y en iOS (RF-MO-02).

## Opciones consideradas

1. **faster-whisper en nuestro servidor**, en el worker y con concurrencia limitada.
   - Ventajas: el audio no sale del servidor; prompt inicial con vocabulario de oficio; mismo resultado en todos los navegadores.
   - Inconvenientes: consume CPU; el modelo aumenta el tamaño de la imagen o necesita un volumen.
2. **API de transcripción de un tercero**
   - Ventajas: rápida y sin CPU propia.
   - Inconvenientes: el audio sale hacia otro proveedor, en contra de RF-VO-03; un subencargado más.
3. **Reconocimiento de voz del navegador (Web Speech API)**
   - Ventajas: sin coste de servidor.
   - Inconvenientes: soporte desigual entre navegadores; en algunos el audio lo procesan servidores del fabricante, fuera de nuestro control; sin prompt de vocabulario.

## Decisión

Opción 1.

- `TranscriptionPort` → `FasterWhisper`, ejecutado en su propio contenedor, `kapataz-voz`, con una tarea a la vez (ADR-026). Hasta el Bloque 9 decía «en el worker»; ver «Precisiones del Bloque 9».
- El cliente graba con MediaRecorder en los formatos de Chrome, Edge y Safari, lo convierte en el navegador a WAV de 16 kHz y un canal, y lo envía al endpoint de transcripción.
- La transcripción se muestra editable antes de enviarse al chat (RF-VO-02).
- El audio se borra al terminar la transcripción, también si falla (RF-VO-03).
- El prompt inicial con vocabulario de oficio es configurable (RF-VO-04).
- El modelo va incluido en la imagen, fijado con su huella (ADR-022); nunca se descarga en ejecución.
- El tamaño del modelo se elige con WER y RNF-14 medidos. La medida no se pudo hacer en el Bloque 9 (sin grabaciones) y va antes de la 1.0.0; hasta entonces, `base` (ver «Precisiones del Bloque 9»).

## Consecuencias

- **Positivas**
  - El audio no sale del servidor ni se conserva.
  - El texto transcrito sigue el mismo camino que el escrito: seudonimización antes de Claude.
- **Negativas y mitigación**
  - Competencia por la CPU → contenedor propio con su límite de CPU y memoria y una tarea a la vez, más límites por usuario y por cuenta (ver «Precisiones del Bloque 9»).
  - Latencia frente a RNF-14 → se mide con las grabaciones, antes de la 1.0.0; si no se cumple, modelo menor o más CPU.
  - Errores de transcripción → texto editable antes de enviar y WER medido sobre 30–50 grabaciones reales con frases de oficio.
- **Qué haría reconsiderarla**
  - No cumplir RNF-14 en el servidor de referencia con ningún tamaño de modelo aceptable en WER.
  - Que Claude acepte audio con garantías equivalentes; aun así, RN-11 lo impide mientras siga vigente.

## Verificación

- **import-linter:** `faster_whisper` solo se importa desde `kapataz.infrastructure.speech`.
- `tests/integration/speech/test_borrado_audio.py`: tras transcribir, y tras forzar un fallo, el fichero de audio no existe. `@pytest.mark.req("RF-VO-03")`.
- `tests/integration/speech/test_transcripcion_editable.py`: el endpoint devuelve el texto y no envía nada al chat hasta que el usuario lo manda. `@pytest.mark.req("RF-VO-02")`.
- `tests/integration/speech/test_prompt_inicial.py`: el prompt de vocabulario configurado llega al adaptador. `@pytest.mark.req("RF-VO-04")`.
- **Arranque sin red:** `kapataz-voz` arranca y transcribe sin acceso a internet, lo que prueba que el modelo no se descarga.
- **Medición** antes de la 1.0.0 (excepción del Bloque 9, `docs/pendientes.md`): WER anotado y RNF-14 en el portátil con los límites del contenedor, y en el servidor de referencia en el Bloque 12; escenario de presupuesto por voz de extremo a extremo en Android y en iOS.

## Precisiones del Bloque 9 (Borja, 22/12/2026)

Propuesta 03 del Bloque 9, decisiones D1 a D13 ([`docs/propuestas/03-bloque-9-voz.md`](../propuestas/03-bloque-9-voz.md)). La decisión no cambia: faster-whisper en nuestro servidor. Cambian dónde corre y en qué formato llega el audio.

- **Contenedor propio (D1).** Whisper no corre en el worker general, sino en `kapataz-voz`: la misma imagen, solo la cola `transcripcion` (ADR-026) y una tarea a la vez. No tiene salida a internet y no recibe la clave de Claude ni la del SMTP: si un audio explotara algo, no habría nada que robar ni adónde mandarlo. Se conecta a la base de datos con su propio rol, `kapataz_voice` (S9-01, migración 0027), que no lee el texto de las transcripciones ni encola tareas, con su riesgo residual (ADR-024, «Precisiones del Bloque 9»). En el worker general, una transcripción esperaría detrás de la lectura de un PDF con OCR, y ese worker ya usa hasta 1,7 GB de sus 2 GiB (ADR-007).
- **WAV desde el navegador (D2).** El navegador graba en el formato que admita (WebM con Opus o MP4 con AAC), lo decodifica con Web Audio y sube WAV PCM de 16 bits, 16 kHz y un canal. El servidor solo admite eso: comprueba la cabecera RIFF/WAVE con la biblioteca estándar, un cuerpo de como mucho unos 2 MiB y una duración de 0,5 a 60 s, antes de encolar; cualquier otra cosa recibe un 415 o un 422. Ningún decodificador abre audio de fuera, así que no hace falta el proceso aislado de la propuesta P-05 (T-44, `docs/03-modelo-amenazas.md`).
- **Audio en memoria (D3).** El audio espera en un tmpfs que comparten la api y `kapataz-voz`, nunca en `kapataz-uploads` ni en la base de datos: ni un fallo ni un reinicio dejan voz en disco, en el WAL ni en las copias (T-45). Se borra en un `finally`, y una tarea de mantenimiento barre lo que deje un contenedor que muera a mitad.
- **Entrega del texto (D4).** La subida responde 202 con un id, y el navegador pregunta cada segundo hasta tener el texto; sin SSE. El texto se borra del servidor al entregarlo o, como mucho, a los 15 minutos. La tabla `transcriptions`, con RLS, guarda el estado, la duración y el código de error.
- **Límites (D5 y D7).** 60 s por grabación. Una transcripción en curso por usuario, un ritmo máximo por minuto y un tope diario de 30 minutos de audio por cuenta, en una variable del servidor (T-43). El tope suma la cuenta que paga y su espacio de demostración, y se comprueba bajo un cerrojo consultivo para que dos subidas a la vez no lo pasen (S9-03). La lectura del cuerpo tiene huecos: 4 subidas a la vez y 2 por cuenta (S9-07). Con el tmpfs lleno, la subida responde 503 `voz-ocupada` con `Retry-After`, y cancelar borra el audio al momento (S9-02). Sin chat disponible (cuenta en solo lectura o asistente en pausa), la SPA no ofrece el micrófono y el servidor rechaza la subida.
- **Vocabulario de oficio (D8).** Un fichero versionado en el repositorio, común a todas las cuentas, que cabe en los 224 tokens del prompt inicial de Whisper. Es la forma de «configurable» de RF-VO-04 en la v1; el vocabulario de cada cuenta (nombres de su catálogo) queda fuera.
- **Idioma (D9).** Solo español, fijado en la llamada, sin detección automática.
- **Modelo (D10).** Se miden `base`, `small` y `large-v3-turbo` en int8, con 1 y 2 CPU, sobre las 40 frases de `evals/speech/` (D11, `docs/04-evaluacion-ia.md` §4.6). Borja elige con las cifras: el de menor error que cumpla RNF-14. RNF-14 se mide en el portátil con los límites del contenedor y se repite en el servidor de referencia en el Bloque 12, como el reindexado. Borja cerró el Bloque 9 sin la medida, porque no hay grabaciones (23/12/2026): la imagen lleva `base` como provisional, el que menos memoria y tamaño de imagen pide. La memoria de los tres sí está medida, con voz sintética (`docs/operacion/despliegue.md` §13.5).
- **Ajustes de Whisper.** Filtro de silencios (VAD, con el `onnxruntime` que ya trae fastembed), sin condicionar cada trozo en el anterior, tantos hilos como CPU tenga el contenedor y el modelo cargado al arrancar. Se descartan las alucinaciones conocidas con silencio o ruido («Subtítulos realizados por la comunidad de Amara.org»), y un resultado vacío responde «no se ha entendido».
- **Logs.** Duración, modelo y tiempos; nunca el texto (ADR-015).

Verificación que se añade:

- `test_llm10_audio_excesivo_rechazado`: un WAV de más de 60 s, uno que no sea PCM de 16 kHz y un canal, otro formato (WebM, MP3) y un cuerpo de más de 2 MiB se rechazan antes de encolar, sin crear fichero ni fila. `@pytest.mark.req("RF-VO-02")`.
- Borrado del texto: tras entregarlo, la fila queda sin texto; sin recoger, a los 15 minutos (reloj parado). `@pytest.mark.req("RF-VO-03")`.
- Límites: una segunda transcripción en curso del mismo usuario, el ritmo por minuto y el tope diario de la cuenta. `@pytest.mark.req("RF-VO-01")`.
- Acceso desde otra cuenta: el id de una transcripción ajena responde 404.
- `kapataz-voz` no tiene la clave de Claude ni la del SMTP en su entorno ni ruta de salida a internet (fase 2.3).
