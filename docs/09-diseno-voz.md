# Diseño de la voz en el chat (Bloque 9, fase 2.0)

> Amplía §Diseño de [`02-arquitectura.md`](./02-arquitectura.md), que sigue mandando en paleta, tipografía, componentes y accesibilidad general, y el diseño del chat de [`06-diseno-chat.md`](./06-diseno-chat.md): aquí solo se escribe lo que añade el micrófono. Alcance y decisiones D1 a D13, en la [propuesta 03](./propuestas/03-bloque-9-voz.md). Requisitos: RF-VO-01 a RF-VO-04, RF-MO-02, RNF-14, RN-11. Fuera de alcance: transcripción en directo, dictado en los formularios, respuestas habladas y otros idiomas.

Sustituye a lo que dicen `docs/02` §Diseño y su boceto del chat donde difieran: no hay «mantener pulsado», y el campo se cambia por una franja de grabación mientras se dicta.

## 1. Decisiones que conviene conocer

1. **El micrófono es otra forma de escribir, no otro canal.** El texto cae en la caja del chat y se envía con «Enviar», como lo escrito. El micrófono nunca envía nada (RF-VO-02).
2. **Pulsar para empezar y pulsar para parar (D6).** Con guantes, con una mano ocupada o con la pantalla sucia es más fácil que mantener el dedo, y no choca con el desplazamiento de la página. «Cancelar» es un botón aparte.
3. **Se añade, no se sustituye (D5).** El texto transcrito va detrás del que hubiera en la caja, separado por un espacio. Se dicta en tandas de hasta 60 s.
4. **Se ve en todo momento lo que pasa.** Grabando, con el tiempo; en los 10 últimos segundos, cuenta atrás; «Enviando el audio…», «En cola…» y «Transcribiendo…». La grabación se para sola a los 60 s.
5. **Sin chat no hay micrófono (D7).** Si el campo está deshabilitado (límite de IA alcanzado, asistente en pausa o suscripción terminada), el botón no se pinta: el texto no se podría enviar. Tampoco se pinta si el navegador no puede grabar (sin `getUserMedia`, sin `MediaRecorder` o fuera de HTTPS): no se ofrece un botón que no funciona.
6. **Un fallo nunca toca lo escrito.** Sin conexión, con un error del servidor o con «no se ha entendido», la caja queda como estaba.
7. **El audio no sale del teléfono más que una vez.** Se convierte a WAV en el navegador, se sube y se olvida. Solo se guarda en memoria mientras se puede reintentar una subida que falló por la red (apartado 6), y se suelta al terminar, al cancelar o al salir del chat.
8. **Textos por código.** Como en 05 a 08, la SPA decide el texto por el código del error; el `detail` del servidor solo se usa con un código desconocido.

## 2. Qué necesita cada pieza del servidor

No fija la forma del JSON; es la información que hace falta. Los tipos de los errores sí se fijan aquí (`/problemas/<código>`, RFC 9457).

| Pieza | Información |
|---|---|
| Subir el audio | `POST` con el cuerpo `audio/wav`, como mucho 2 MiB. Responde 202 con el `id` de la transcripción y su estado (`queued`) |
| Estado | `GET` por id, cada segundo: `queued`, `running`, `done` con el `text`, o `failed` con su `code`. El texto se entrega una sola vez: después, la transcripción responde 404, igual que a los 15 minutos o desde otra cuenta |
| Cancelar | `DELETE` por id. Si aún estaba en cola, no se transcribe; si ya estaba en curso, el resultado se descarta. Deja libre el hueco de «una en curso por usuario» y borra el audio en el momento (S9-02) |
| Disponibilidad | Ninguna pieza nueva: la SPA usa el estado del chat que ya tiene (`chat.blocked`). Si el servidor rechaza la subida por el límite de IA, la SPA pasa al estado de límite del chat |

| Código | HTTP | Cuándo |
|---|---|---|
| `audio-no-admitido` | 415 | No es WAV PCM de 16 bits, 16 kHz y un canal |
| `audio-demasiado-grande` | 413 | El cuerpo pasa de 2 MiB |
| `audio-demasiado-largo` / `audio-demasiado-corto` | 422 | Más de 60 s o menos de 0,5 s |
| `transcripcion-en-curso` | 409 | El usuario ya tiene una en cola o en curso (otra pestaña) |
| `demasiadas-peticiones` | 429 | Ritmo por minuto superado; con `Retry-After`. Es el tipo que ya existe |
| `limite-de-voz-alcanzado` | 429 | Tope diario de minutos de audio de la cuenta (D7); con la hora a la que se renueva |
| `asistente-no-disponible` | 409 | Límite de IA alcanzado, tope global o suscripción terminada: sin chat, no se transcribe |
| `transcripcion-no-encontrada` | 404 | Id de otra cuenta, ya entregada o caducada |
| `voz-ocupada` | 503 | No queda sitio para más audio en cola, en todo el servidor (S9-02); con `Retry-After` |
| `no-se-ha-entendido` | — | Estado `failed`: el resultado está vacío o era una alucinación conocida |
| `fallo-de-transcripcion` | — | Estado `failed`: cualquier otro fallo, también el tiempo agotado |

## 3. Estados del micrófono

| Estado | Botón (56 px) | Franja | Anuncio (`role="status"`) |
|---|---|---|---|
| Inactivo | Micrófono, «Dictar» | — (se ve el campo) | — |
| Pidiendo permiso | Micrófono con `aria-busy`, sin acción | — | — |
| Grabando | Cuadrado de parar, «Parar y transcribir»; con anillo que late | Punto, «Grabando» y el tiempo (`0:12`); «Cancelar» | «Grabando. Pulsa otra vez para parar.» Una vez |
| Últimos 10 s | Igual | «Quedan 9 s» en lugar del tiempo | «Quedan 10 segundos.» Una vez |
| Preparando y enviando | Rueda, sin acción | «Enviando el audio…»; «Cancelar» | — |
| En cola | Rueda, sin acción | «En cola…»; «Cancelar» | «En cola.» Una vez |
| Transcribiendo | Rueda, sin acción | «Transcribiendo…»; «Cancelar» | — |
| Terminado | Vuelve a inactivo | Desaparece; vuelve el campo con el texto añadido | «Texto añadido. Revísalo antes de enviarlo.» |

- **Mientras se graba o se transcribe**, la franja ocupa el sitio del campo y de «Enviar»: no se escribe ni se envía a medias. El texto que hubiera en el campo no se pierde; vuelve con lo dictado detrás.
- **«Está tardando más de lo normal…»** se añade a la franja si pasan 20 s sin salir de «En cola…» o de «Transcribiendo…». No se rinde: el servidor da el fallo si se agota el tiempo.
- **A los 60 s** la grabación se para sola y sigue como si se hubiera pulsado «Parar».
- **Menos de 0,5 s grabados:** no se sube nada; aviso «La grabación es demasiado corta.».
- **Al salir del chat** (otra ruta, cerrar sesión) se cancela todo: se suelta el micrófono y, si hay una transcripción en curso, se pide su `DELETE`.
- **Si la pestaña se oculta o se bloquea la pantalla** mientras se graba, la grabación se para y se transcribe lo grabado. Si el navegador ya cortó la pista sin datos, aviso «Se ha cortado la grabación.».
- **Al parar, cancelar o fallar** se cierran las pistas del micrófono (el indicador del sistema se apaga) y se cierra el `AudioContext`.

## 4. Estructura visual

```
Inactivo                                   360 px
+--------------------------------------+
| [Mic]  Tu mensaje            [Enviar] |
+--------------------------------------+

Grabando
+--------------------------------------+
| [■]   ● Grabando 0:12     [Cancelar] |
+--------------------------------------+

Últimos 10 s
+--------------------------------------+
| [■]   ● Quedan 8 s        [Cancelar] |
+--------------------------------------+

Transcribiendo
+--------------------------------------+
| [◌]   Transcribiendo…     [Cancelar] |
+--------------------------------------+
```

- **El botón va a la izquierda del campo**, como en el boceto de `docs/02`, lejos de «Enviar»: un toque equivocado no envía el mensaje.
- **Botón:** `--radius-full`, 56 px. Inactivo, `secondary` con el icono del micrófono; grabando, fondo `danger` con el cuadrado de parar y un anillo que late (con `prefers-reduced-motion`, anillo fijo); ocupado, rueda (con `prefers-reduced-motion`, reloj de arena fijo). El estado nunca depende solo del color: cambian el icono y el texto.
- **Franja:** misma altura que el campo, fondo `surface-alt`, texto `text`; el punto de «Grabando» es `danger` y va acompañado de la palabra. El tiempo usa cifras tabulares para que no baile. «Cancelar» es `ghost`, de 44 px.
- **Avisos:** en la zona de avisos del chat (06 §5), uno a la vez. Prioridad: suscripción terminada, límite alcanzado, fallo del chat, aviso de la voz, uso al 80 %. El aviso de la voz se retira al volver a dictar, al escribir o al enviar.
- **Móvil:** la franja respeta el área segura, igual que el campo. A 320 px y zoom 200 % el texto de la franja se parte en dos líneas antes que desbordar; «Cancelar» no se esconde.
- **Portátil:** el mismo diseño dentro de la columna `max-w-chat`.

## 5. Permiso del micrófono

- **La primera vez**, al pulsar «Dictar» el navegador pide permiso. Kapataz no lo pide antes ni muestra una pantalla previa: el botón ya dice lo que va a pasar.
- **Denegado** (`NotAllowedError`): aviso `warning`, «Kapataz no puede usar el micrófono», con «Actívalo en los ajustes del navegador o escribe el mensaje.». El botón sigue visible: si el usuario cambia el permiso, vuelve a funcionar sin recargar.
- **Sin micrófono** (`NotFoundError`): «No hay ningún micrófono disponible. Puedes escribir el mensaje.».
- **Micrófono ocupado** (`NotReadableError`): «Otra aplicación está usando el micrófono. Ciérrala o escribe el mensaje.».
- En todos los casos el chat sigue funcionando por escrito, y el foco vuelve al botón.

## 6. Errores y avisos

| Situación | Tono | Texto | Acción |
|---|---|---|---|
| Sin conexión o la subida falla por la red | `warning` | No hay conexión. El audio no se ha enviado. | «Volver a intentarlo», que sube el mismo audio, guardado solo en memoria. Al cancelar o salir, se descarta |
| `no-se-ha-entendido` | `info` | No he entendido el audio. Puedes repetirlo o escribirlo. | — |
| `fallo-de-transcripcion` u otro 5xx | `warning` | No se ha podido transcribir. Inténtalo otra vez o escríbelo. | — |
| `transcripcion-en-curso` | `info` | Ya estás dictando en otra ventana. Termina allí o espera un momento. | — |
| `demasiadas-peticiones` | `info` | Has dictado muchas veces seguidas. Espera {n} s y vuelve a intentarlo. | — |
| `limite-de-voz-alcanzado` | `warning` | Has llegado al límite de dictado de hoy. Puedes seguir escribiendo; mañana vuelve a estar disponible. | — |
| `voz-ocupada` | `info` | Ahora no se puede dictar. Espera {n} s y vuelve a intentarlo, o escríbelo. | — |
| `asistente-no-disponible` | — | El de límite alcanzado o suscripción terminada del chat (06 §5). El botón desaparece | — |
| `transcripcion-no-encontrada` | `info` | La transcripción ya no está disponible. Vuelve a dictar. | — |
| 415, 413 o 422 del audio | `warning` | No se ha podido preparar el audio. Inténtalo otra vez o escríbelo. | — |
| La conversión falla en el navegador | `warning` | El mismo | — |

- Los 415, 413 y 422 solo pueden salir de un fallo de la propia SPA: el usuario no elige el formato. Por eso comparten texto.
- Si la red cae después de que el servidor entregara el texto, ese texto se pierde (se entrega una sola vez, D4) y el usuario vuelve a dictar. Es raro y no cuesta nada más que repetir; guardar el texto hasta que la SPA confirme lo dejaría más tiempo en el servidor.

## 7. Grabación y conversión en el navegador (D2)

- `getUserMedia` con un canal y, si el navegador lo admite, cancelación de eco y supresión de ruido; `MediaRecorder` con el primer formato que admita de esta lista: `audio/webm;codecs=opus`, `audio/mp4`. Chrome y Edge graban WebM; Safari, MP4 con AAC.
- Al parar: `decodeAudioData` del fichero grabado y remuestreo a 16 kHz y un canal con `OfflineAudioContext`; después, PCM de 16 bits con su cabecera WAV de 44 bytes. Si pasa de 60 s por el retraso del `MediaRecorder`, se recorta a 60 s antes de subirlo.
- Tamaño: 60 s son 1.920.044 bytes, por debajo de los 2 MiB del servidor.
- Sin dependencias nuevas. El código de la voz se carga cuando se pulsa «Dictar» por primera vez (`import()` dinámico) para no sumar al JS inicial (≤ 200 KB en gzip).
- El codificador WAV es una función pura con sus pruebas unitarias: cabecera, longitud, recorte y saturación de las muestras.
- El service worker no guarda nada de `/api/transcriptions` (como el resto de la API).

## 8. Accesibilidad (WCAG 2.2 AA) específica

- **Nombre del botón según el estado:** «Dictar», «Parar y transcribir»; ocupado, `aria-busy="true"` con «Transcribiendo». Sin `aria-pressed`: el nombre ya dice qué hace.
- **Foco.** Al empezar a grabar se queda en el botón, que pasa a «Parar y transcribir»: Intro o Espacio paran. Al terminar, va al campo, con el cursor al final del texto. Al cancelar o con un error, vuelve al botón. Nunca queda en un elemento que desaparece.
- **Teclado.** Todo con Tab, Intro y Espacio. Escape cancela mientras se graba o se transcribe. Sin atajos de una tecla.
- **Anuncios.** Solo los del apartado 3, por la región `role="status"` del chat, una vez cada uno. El tiempo de la franja va con `aria-hidden`: no se anuncia cada segundo. Con lector de pantalla y altavoz, el anuncio de «Grabando» puede quedar en el audio; el filtro de silencios y la revisión del texto lo cubren, y con auriculares no pasa.
- **Movimiento.** Con `prefers-reduced-motion`, ni el anillo late ni la rueda gira. Ninguna información depende de la animación.
- **Objetivos:** botón de 56 px, «Cancelar» y «Volver a intentarlo» de 44 px, con 8 px de separación.
- **Alternativa.** Todo lo que se dicta se puede escribir: la voz nunca es el único camino (1.1, 2.5.1).
- **Entrada redundante (3.3.7).** Ningún fallo de la voz borra lo que hubiera en el campo.

## 9. Microcopias (claves i18n propuestas)

Convención: `chat.voice.*`. Tuteo, frases cortas, sin exclamaciones y sin «Whisper», «audio WAV» ni «transcripción automática».

| Clave | Texto |
|---|---|
| `dictate` | Dictar |
| `stop` | Parar y transcribir |
| `busyLabel` | Transcribiendo (nombre del botón ocupado, §8) |
| `cancel` | Cancelar |
| `recording` | Grabando |
| `remaining` | Quedan {seconds} s |
| `uploading` | Enviando el audio… |
| `queued` | En cola… |
| `transcribing` | Transcribiendo… |
| `slow` | Está tardando más de lo normal… |
| `announceRecording` | Grabando. Pulsa otra vez para parar. |
| `announceRemaining` | Quedan 10 segundos. |
| `announceQueued` | En cola. |
| `announceDone` | Texto añadido. Revísalo antes de enviarlo. |
| `tooShort` | La grabación es demasiado corta. |
| `cut` | Se ha cortado la grabación. |
| `permissionTitle` | Kapataz no puede usar el micrófono |
| `permissionBody` | Actívalo en los ajustes del navegador o escribe el mensaje. |
| `noDevice` | No hay ningún micrófono disponible. Puedes escribir el mensaje. |
| `busyDevice` | Otra aplicación está usando el micrófono. Ciérrala o escribe el mensaje. |
| `offline` | No hay conexión. El audio no se ha enviado. |
| `notUnderstood` | No he entendido el audio. Puedes repetirlo o escribirlo. |
| `failed` | No se ha podido transcribir. Inténtalo otra vez o escríbelo. |
| `prepareFailed` | No se ha podido preparar el audio. Inténtalo otra vez o escríbelo. |
| `inProgress` | Ya estás dictando en otra ventana. Termina allí o espera un momento. |
| `tooMany` | Has dictado muchas veces seguidas. Espera {seconds} s y vuelve a intentarlo. |
| `dailyLimit` | Has llegado al límite de dictado de hoy. Puedes seguir escribiendo; mañana vuelve a estar disponible. |
| `gone` | La transcripción ya no está disponible. Vuelve a dictar. |

`chat.retry` («Volver a intentarlo») se reutiliza.

## 10. Componentes

Ninguno base nuevo y ningún token nuevo. En `features/chat/voice` (fase 2.4: los dos composables previstos, `useVoiceRecorder` y `useTranscription`, quedaron en uno solo, `useVoice`, más los módulos que se cargan al pulsar «Dictar»):

| Pieza | Qué hace |
|---|---|
| `VoiceButton.vue` | El botón de 56 px con sus estados (apartado 3) |
| `VoiceStrip.vue` | La franja que sustituye al campo: tiempo o cuenta atrás, texto del estado y «Cancelar» |
| `VoiceNotice.vue` | El aviso de la voz en la zona de avisos del chat, con «Volver a intentarlo» tras un fallo de red |
| `useVoice.ts` | Estados, tiempo, parada a los 60 s, pestaña oculta, subida, consulta cada segundo, cancelación y reintento. Al salir o cerrar sesión, `dispose` devuelve el `DELETE` (con un tope de 2 s) para que el cierre de sesión lo espere. Solo importa los tipos de lo que sigue |
| `limits.ts` | Los 60 s, los 50 s de la cuenta atrás, los 0,5 s mínimos y los formatos de `MediaRecorder`, comunes a `useVoice`, `recorder.ts`, `wav.ts` y las pruebas |
| `engine.ts` | Lo que se carga con `import()` al pulsar «Dictar» la primera vez: `recorder.ts`, `wav.ts` y `transcription.ts` |
| `recorder.ts` | Permiso, `MediaRecorder` y soltar el micrófono |
| `wav.ts` | Conversión a WAV de 16 kHz y un canal; `encodeWav` y `mixToMono` son funciones puras |
| `transcription.ts` | Llamadas a `/api/transcriptions` sobre `settle` de `api/result.ts` y traducción de cada código a su motivo |

## 11. Criterios de aceptación

Comprobables con pruebas de componente, de la vista y E2E. Se citan con el prefijo CA-VO.

**Botón y disponibilidad**

- CA-VO-01. Con el chat disponible y un navegador que puede grabar, el botón «Dictar» está a la izquierda del campo y mide 56 × 56 px.
- CA-VO-02. Con `chat.blocked` (límite o suscripción) no hay botón; al volver a estar disponible, aparece.
- CA-VO-03. Sin `navigator.mediaDevices.getUserMedia`, sin `MediaRecorder` o fuera de un contexto seguro, no hay botón y el chat funciona igual.

**Grabación**

- CA-VO-04. Pulsar «Dictar» pide el micrófono con un canal; con permiso, el botón pasa a «Parar y transcribir», aparece la franja con «Grabando» y el tiempo, y se anuncia «Grabando. Pulsa otra vez para parar.» una sola vez.
- CA-VO-05. Mientras se graba no se ven el campo ni «Enviar», y el texto que había en el campo sigue en el estado.
- CA-VO-06. A los 50 s (reloj simulado) la franja dice «Quedan 10 s» y se anuncia una vez; a los 60 s la grabación se para sola y se sube.
- CA-VO-07. «Cancelar» y Escape, mientras se graba, paran sin subir nada, sueltan las pistas (`track.stop()`) y devuelven el foco al botón; el campo conserva su texto.
- CA-VO-08. Una grabación de menos de 0,5 s no se sube y muestra «La grabación es demasiado corta.».
- CA-VO-09. Ocultar la pestaña mientras se graba para la grabación y sube lo grabado.
- CA-VO-10. Salir del chat con una grabación o una transcripción en curso suelta las pistas y pide el `DELETE` de la transcripción.

**Conversión**

- CA-VO-11. `wav.ts` produce una cabecera RIFF/WAVE válida con PCM de 16 bits, 16 kHz y un canal, con las longitudes correctas; recorta a 60 s exactos y satura las muestras fuera de [-1, 1].
- CA-VO-12. La SPA sube `audio/wav`; nunca WebM ni MP4.
- CA-VO-13. El código de la voz no está en el JS inicial: se carga al pulsar «Dictar».

**Transcripción**

- CA-VO-14. Tras subir, la franja dice «Enviando el audio…», después «En cola…» o «Transcribiendo…» según el estado, y consulta cada segundo.
- CA-VO-15. Con `done`, el texto se añade al final del campo, separado por un espacio si el campo no estaba vacío o no acababa en espacio; el foco va al campo con el cursor al final; se anuncia «Texto añadido. Revísalo antes de enviarlo.»; no se envía nada al chat.
- CA-VO-16. «Cancelar» durante «En cola…» o «Transcribiendo…» pide el `DELETE`, deja de consultar y no cambia el campo.
- CA-VO-17. A los 20 s en cola o transcribiendo aparece «Está tardando más de lo normal…».

**Errores**

- CA-VO-18. Permiso denegado, sin micrófono y micrófono ocupado muestran sus textos del apartado 5; el chat sigue funcionando y el botón sigue visible.
- CA-VO-19. Una subida que falla por la red muestra «No hay conexión. El audio no se ha enviado.» con «Volver a intentarlo», que sube el mismo audio sin grabar otra vez.
- CA-VO-20. Cada código del apartado 2 muestra su texto del apartado 6, y ninguno muestra el `detail` del servidor.
- CA-VO-21. `asistente-no-disponible` deja el chat en el estado de límite o de suscripción y el botón desaparece.
- CA-VO-22. Ningún fallo de la voz cambia el texto del campo.

**Accesibilidad y diseño**

- CA-VO-23. El foco nunca queda en un elemento que desaparece al cambiar de estado.
- CA-VO-24. El tiempo de la franja no está en ninguna región viva.
- CA-VO-25. Con `prefers-reduced-motion: reduce` no hay `animate-*` ni transiciones activas en el botón ni en la franja.
- CA-VO-26. A 320 px y zoom 200 % no hay desplazamiento horizontal en ningún estado.
- CA-VO-27. El estado de grabación se distingue sin color: icono de parar y la palabra «Grabando».

**De extremo a extremo**

- CA-VO-28. E2E en Chromium con el micrófono falso (`--use-fake-device-for-media-stream` y `--use-file-for-fake-audio-capture` con un WAV fijo) y `FakeTranscription`: dictar, ver el texto en el campo, editarlo y enviarlo; el chat responde con `FakeLlm`.
- CA-VO-29. En el móvil de Borja, por el HTTPS local (D13): presupuesto por voz de extremo a extremo con la tarjeta de la propuesta; se anotan móvil, sistema, navegador y resultado.

## 12. Lo que se ha decidido al escribir esto

La propuesta 03 no lo decía y hace falta para programar. Está escrito arriba con la opción recomendada. Borja confirmó V1 a V11 el 22/12/2026, tal como están.

| # | Decisión | Fase |
|---|---|---|
| V1 | El botón va a la izquierda del campo, lejos de «Enviar» (§4) | 2.4 |
| V2 | Mientras se graba o se transcribe, la franja sustituye al campo y a «Enviar»: no se envía a medias (§3) | 2.4 |
| V3 | Se enseña «Enviando el audio…»: con mala cobertura, la subida es lo que más tarda (§3) | 2.4 |
| V4 | Una subida que falla por la red se reintenta con el mismo audio, guardado solo en memoria (§6) | 2.4 |
| V5 | Al ocultar la pestaña se para y se transcribe lo grabado; al salir del chat se cancela todo (§3) | 2.4 |
| V6 | `DELETE` para cancelar una transcripción en cola o en curso (§2) | 2.1 |
| V7 | Tipos de error de la voz y sus códigos HTTP; con el límite de IA, el servidor rechaza la subida (§2) | 2.1 |
| V8 | La transcripción no se reintenta sola: el audio ya se ha borrado (ADR-026, «Precisiones del Bloque 9») | 2.1 |
| V9 | No comparte el cerrojo de la cuenta con la ingesta y el indexado (ADR-026) | 2.1 |
| V10 | Las referencias de la evaluación llevan los números en letra, como se dicen, y la normalización pasa a letra las cifras y los símbolos que escriba Whisper (`docs/04` §4.6) | 2.2 |
| V11 | RNF-14 se mide solo y con 2 transcripciones en cola (`docs/04` §4.6) | 2.2 |

**Qué documentos cambian después.** El modelo de datos de `docs/02` §5.3, con la migración de `transcriptions`, en la fase 2.1; el contrato de la API (`docs/api/openapi.json`), en la misma; la evaluación (`docs/04` §4.6), con las cifras, en la 2.2; Compose y el despliegue (`docs/operacion/`), en la 2.3.
