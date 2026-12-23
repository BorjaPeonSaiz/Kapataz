# evals/speech/

Referencias de la evaluación de la voz (Bloque 9). La metodología está en [docs/04-evaluacion-ia.md §4.6](../../docs/04-evaluacion-ia.md) y las decisiones, en la [propuesta 03](../../docs/propuestas/03-bloque-9-voz.md) (D10 y D11).

Como todo lo de `evals/`, es dato de prueba no confiable (ver el [README de evals/](../README.md)).

## Contenido

| Ruta | Qué es |
|---|---|
| `references.json` | Las 40 frases: id, oficio, clase (presupuesto o consulta), longitud, condición de la grabación, texto y términos de oficio que contiene |
| `manifest.json` | SHA-256 de `references.json`, que comprueba la evaluación antes de empezar |
| `audio/` | Las grabaciones. **Solo en local:** git las ignora, porque son la voz de Borja |
| `results/` | El registro de cada medida de `tools/measure_speech.py`: textos transcritos, métricas y tiempos |

- Frases inventadas, sin datos reales: los nombres de clientes y la calle son ficticios.
- 20 de electricista y 20 de albañil, con los conceptos de los catálogos sintéticos (ADR-020). 34 dictan un presupuesto y 6 son consultas.
- 36 cortas y 4 largas, de unas 70 palabras, para medir RNF-14 con unos 30 s de audio.
- Los números van en letra, como se dicen. La evaluación pasa a letra las cifras y los símbolos que escriba Whisper antes de comparar (§4.6).

## Cómo grabarlas

Para Borja, antes de la medida (excepción del Bloque 9, en `docs/pendientes.md`: antes de la 1.0.0).

1. Con la grabadora de voz del móvil, en el formato que use (M4A, por ejemplo). La evaluación lo convierte a WAV de 16 kHz y un canal, como el navegador.
2. Un fichero por frase, con su id: `frase-01.m4a`, `frase-02.m4a`… Se dejan en `evals/speech/audio/`.
3. Se lee la frase entera, a ritmo normal, como se dictaría en la obra. Si te trabas, se repite la grabación entera: la referencia tiene que coincidir con lo que se dice.
4. Cada frase, en su condición:
   - **silencio:** en casa, sin ruido de fondo (26 frases).
   - **ruido:** con la tele, la radio o una máquina de fondo (9).
   - **exterior:** en la calle o en el coche parado (5).
5. Las cuatro largas (37 a 40) deberían durar unos 30 s. Si alguna sale de menos de 25 s, se graba otra vez más despacio.
6. Al terminar, anota el modelo del móvil y cualquier incidencia (una frase con un ruido fuerte, por ejemplo) en `audio/notas.txt`, que tampoco va a git.

Ninguna grabación sale del portátil: la evaluación corre en local, con Whisper en nuestro contenedor.

## Cómo medir

Con las 40 grabaciones en `audio/` y los modelos en `models/speech/<directory>/` (los de `pinned_models.toml`), desde `backend/`:

```bash
uv run python tools/measure_speech.py --model base --model small --model large-v3-turbo --threads 1 --threads 2
```

- Comprueba la huella de `references.json`, anota la de cada grabación y las convierte en memoria a WAV de 16 kHz y un canal. El audio no se copia a ningún sitio.
- Por cada modelo y número de hilos, transcribe todo con el vocabulario de oficio como prompt inicial y sin él, dos veces (`--repeat`), y da el WER (con y sin pasar las cifras a letra), el acierto en términos y los tiempos, también de las largas con 2 en cola.
- Deja el JSON en `results/`, con los textos transcritos. `--only frase-01` mide solo algunas.
- Los tiempos son del anfitrión: los de RNF-14 se miden en el contenedor, en la fase 2.3.
