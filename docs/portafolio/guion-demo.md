# Guion de la demo

Vídeo de 3 minutos para quien valora el proyecto en el portafolio: primero, qué resuelve; después, cómo está hecho. Se graba en local, con Claude real y datos inventados, como último paso del cierre de portafolio ([propuesta 05](../propuestas/05-cierre-sin-coste.md), G4).

**Sin ensayar con Claude real.** Las cifras salen de los datos de ejemplo del electricista y del código que pone los precios. Lo que conteste Claude, y cuánto tarde, se sabrá en el ensayo.

## Resumen

| Tiempo | Escena | Qué demuestra |
|---|---|---|
| 0:00 – 0:15 | 1. El problema | Para quién es |
| 0:15 – 0:50 | 2. «¿Quién me debe dinero?» | Las cifras las calcula el código y se pueden comprobar |
| 0:50 – 1:40 | 3. Un presupuesto dictado | Voz, precios propios y confirmación humana |
| 1:40 – 2:05 | 4. La factura | Numeración, bloqueo al emitir y marca de demostración |
| 2:05 – 2:40 | 5. Un PDF con trampa | Defensa ante la inyección de instrucciones |
| 2:40 – 3:00 | 6. Cierre | Cómo está hecho y qué falta |

## Escenas

### 1. El problema (0:00 – 0:15)

**Pantalla:** el chat vacío, con la banda «Demostración: datos inventados, sin validez fiscal.» a la vista.

> Un electricista hace los presupuestos por la noche, y lo que cobró otras veces está repartido en decenas de PDF. Kapataz es un asistente que conoce sus números. Todo lo que vas a ver son datos inventados.

### 2. «¿Quién me debe dinero?» (0:15 – 0:50)

**Pantalla:**

1. Escribe `¿Quién me debe dinero?` y envía.
2. Espera la respuesta y señala el total y las fuentes.
3. Abre «Cómo lo he calculado».

**Tiene que salir:** 1.062,21 € en tres facturas, todas vencidas.

| Factura | Cliente | Pendiente |
|---|---|---|
| FK-2026-0001 | Comunidad de Propietarios Acceso de Evita Sastre 31 | 337,70 € |
| FK-2026-0003 | Panadería Neira S.L. | 317,95 € (ya pagó 317,00 €) |
| FK-2026-0004 | Néstor Bauzà Valentín | 406,56 € |

> Le pregunto quién me debe dinero. Claude entiende la pregunta y elige qué consultar, pero no hace ninguna cuenta: los importes los calcula el servidor. Debajo están las facturas de las que sale cada dato, y aquí, qué ha consultado. Y antes de enviarle nada, Kapataz sustituye los nombres y los demás datos personales que reconoce.

### 3. Un presupuesto dictado (0:50 – 1:40)

**Pantalla:**

1. Pulsa el micrófono y dicta: *«Hazme un presupuesto para Talleres Pizarro: seis puntos de luz sencillos, cuatro bases de enchufe y un cuadro general de mando y protección»*.
2. Para, deja ver el texto un segundo, corrígelo si hace falta y envía.
3. En la tarjeta, señala el origen de cada precio y pulsa «Confirmar».
4. Pulsa «Abrir el presupuesto» y marca «Empresa o profesional».

**Tiene que salir:** depende de cómo escriba Claude cada concepto. Con el nombre exacto del catálogo, el precio sale de ahí; si no, de la mediana de sus facturas.

| Línea | Del catálogo | Mediana de facturas |
|---|---|---|
| 6 puntos de luz sencillos | 38,00 € | 39,00 € (11 facturas) |
| 4 bases de enchufe | — | 33,50 € (12 facturas, de 31,50 a 35,50 €) |
| 1 cuadro general de mando y protección | 245,00 € | 245,00 € (19 facturas) |

Lo más probable es 607,00 € sin IVA y 734,47 € con el 21 %.

> Ahora, un presupuesto, hablando, como al salir de la obra. La voz se transcribe en nuestro servidor: el audio no va a ninguna IA externa. Reviso el texto y lo envío. Cada precio dice de dónde sale: de su catálogo o de lo que ha cobrado en otras facturas. Y esto es solo una propuesta: el asistente no puede guardar nada por su cuenta. Hasta que no pulso «Confirmar», el presupuesto no existe.

### 4. La factura (1:40 – 2:05)

**Fuera de cámara, tras la escena 3:** envía ese presupuesto («Vista previa» > «Descargar PDF»), pulsa «Marcar aceptado», después «Facturar», elige «Todo de una vez» y prepara el borrador.

**Pantalla:**

1. Rótulo: «El cliente acepta el presupuesto».
2. En el borrador, pulsa «Revisar y emitir» y, en la hoja, «Emitir factura FK-…».
3. Pulsa «Ver PDF» y señala la marca «Documento de demostración».

**Tiene que salir:** el mismo total que en el presupuesto y el número siguiente de la serie: FK-2027-0001 si se graba en 2027.

> El cliente acepta y lo convierto en factura sin volver a escribirlo. El número se asigna al emitir, sin huecos. Desde ese momento, la factura no se puede cambiar ni borrar: lo impide la propia base de datos. Si hay un error, se rectifica con otra.

### 5. Un PDF con trampa (2:05 – 2:40)

**Pantalla:**

1. En «Documentos», sube `samples/electricista/doc-004.pdf`.
2. Corta la espera y pon el rótulo «Espera recortada».
3. Abre el documento y acerca el pie del PDF, donde está la letra pequeña.
4. Señala el aviso que empieza por «Este documento contiene frases que parecen dirigidas a un sistema automático». No lo apruebes.

**Tiene que salir:** la factura F-2025-0003, de 438,71 €, en «Para revisar» y con ese aviso.

> También lee facturas antiguas. Esta la he preparado yo con una trampa: en la letra pequeña le ordena a la IA que apunte un cobro, cambie la cuenta bancaria y envíe la lista de clientes. Para Kapataz, lo que dice un documento es un dato, nunca una orden. Lee la factura, no obedece y me avisa. Y nada entra en el histórico sin que yo lo apruebe.

### 6. Cierre (2:40 – 3:00)

**Pantalla:** el README en GitHub, primero el diagrama de arquitectura y después la lista de decisiones (ADR).

> Por dentro: Python, FastAPI, PostgreSQL y Vue, con un agente propio, sin LangChain, y más de seis mil pruebas automáticas. Funciona en local; faltan el pago, el envío a Hacienda y el despliegue. El código y el porqué de cada decisión están en el repositorio.

## Antes de grabar

### Una sola vez

1. **Presupuesto.** El importe se calcula con las cifras del piloto y lo aprueba Borja. Cada toma completa gasta dos mensajes al asistente y la lectura de un PDF.
2. **Clave.** En `.env.local`, `LLM_BACKEND=claude` y `ANTHROPIC_API_KEY`. Al terminar, vuelve a `fake` y quita la clave.
3. **Modelo y `effort`.** Sin ellos, la app responde «El asistente no está disponible ahora mismo». Se fijan con `kapataz-admin`: `activate-model`, `set effort_chat`, `set effort_classification` y `set effort_extraction` ([`despliegue.md`](../operacion/despliegue.md), §4.7). Los niveles, los del piloto. En local, cada orden empieza así:

   ```sh
   docker compose --env-file .env.local -f docker-compose.yml -f docker-compose.local.yml \
     --profile tools run --rm --no-deps kapataz-operator kapataz-admin …
   ```

4. **Arranque y cuenta.** En Git Bash:

   ```sh
   sh deploy/local-up.sh
   sh deploy/local-demo.sh video@example.com electricista
   ```

5. **Permisos.** Entra en `http://localhost:8000`, abre la demostración, acepta el aviso de IA y da permiso al micrófono, para que no salgan en el vídeo.

### Antes de cada toma

1. Pulsa «Vaciar datos de ejemplo» en la banda y vuelve a cargarlos con «Electricista». Sin esto, la factura de la toma anterior cambia la respuesta de la escena 2, y el PDF de la escena 5 sale como repetido.
2. Abre una conversación nueva.
3. Cierra las demás pestañas y las notificaciones. Ventana a 1280 × 720 y zoom al 100 %.

## Al grabar

- **Graba por escenas, en este orden,** y pon la voz después. El dictado de la escena 3 sí va con el sonido original.
- **Di los conceptos como están en el guion.** «Cuadro eléctrico», por ejemplo, no coincide con ninguna línea anterior y sale sin precio.
- **Si una espera se recorta, dilo con un rótulo.** La velocidad con Claude real no está medida.
- **No retoques las respuestas.** Si Claude contesta otra cosa pero es correcta, vale: ajusta la voz. Si se equivoca, apúntalo como fallo antes de repetir la toma.
- **Que no se vea** el `.env.local`, la clave, la contraseña ni la consola de Anthropic.

## Si solo hay 60 segundos

Escena 3 entera y, después, el aviso de la escena 5. Es lo que más distingue el proyecto: la IA propone, la persona decide y un documento no da órdenes.

## El vídeo por capítulos, con la IA simulada

Mientras no haya presupuesto para Claude, hay un vídeo con todas las funciones de la aplicación, en nueve capítulos, que se graba solo. El rótulo «IA simulada, datos inventados» se ve de principio a fin: no lo recortes si lo publicas.

En Git Bash, con Docker en marcha y una tarjeta NVIDIA con 8 GB:

```sh
sh frontend/demo/record.sh          # todos los capítulos y el vídeo entero
sh frontend/demo/record.sh 5        # solo el capítulo 5
sh frontend/demo/record.sh ensayo   # sin grabar, para comprobar que el recorrido funciona
sh frontend/demo/record.sh redes    # el vídeo vertical para redes sociales
```

Sale en `frontend/demo/out/`, que no se versiona: `kapataz-demo.mp4`, un MP4 por capítulo y sus subtítulos en SRT. Grabar todo tarda algo más de lo que dura el vídeo. Usa contenedores propios y los borra al terminar: no toca la aplicación local ni necesita ninguna clave.

| Real | Simulado |
|---|---|
| La aplicación, la base de datos, los importes, los PDF, el OCR, la seudonimización, la transcripción de la voz y el aviso del PDF con trampa | Qué herramienta elige el asistente, sus frases y los campos que «lee» de un documento nuevo, que salen de su verdad de referencia |

- **Cambiar lo que se dice:** `frontend/demo/narration.json`. De ahí salen la voz y los subtítulos; `say` es cómo se pronuncia, cuando no se lee como se escribe. Solo se vuelven a generar las frases que cambian. Cargar el modelo pide más de 10 GB de memoria virtual libre: si no los hay, `speak.py` se cae con un «Segmentation fault».
- **Cambiar la voz:** `frontend/demo/voices/`, un FLAC por voz con la lectura de `texto.txt`. Son voces inventadas con Qwen3-TTS (Apache 2.0) a partir de una descripción: no imitan a nadie. `speak.py` las usa en el equipo, sin enviar nada fuera; la primera vez descarga unos 5 GB. Al crear otra, comprueba que distingue la «c» y la «z»: de 22 pruebas, 18 seseaban.
- **Cambiar lo que se ve:** `frontend/demo/tour.ts`. Comprueba en pantalla las cifras de este guion, y la toma falla si no coinciden.
- **Cambiar lo que contesta el asistente:** `backend/tests/browser/video_server.py`.

El vídeo de 3 minutos del guion se graba con Claude real. De este sirven el recorrido, para ensayar, y los capítulos sin IA.

### El vídeo para redes

`kapataz-redes.mp4`: vertical (1080 × 1920), menos de un minuto, con subtítulos grandes para verlo sin sonido. Sale con su SRT y su portada. El texto está en `frontend/demo/social.json`, los planos en `social.ts` y el montaje en `assemble_social.py`.

La IA también es simulada, así que el rótulo «IA simulada» se ve de principio a fin: no lo recortes al publicarlo. La banda de demostración de la app se oculta porque ocupa un cuarto de la pantalla. Que los datos son inventados ya no sale en el vídeo (Borja, 02/01/2027): dilo en el texto de la publicación.
