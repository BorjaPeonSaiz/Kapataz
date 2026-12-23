"""El vocabulario de oficio, prompt inicial de Whisper (RF-VO-04, D8).

Un fichero versionado junto a este módulo, común a todas las cuentas. Una
frase corta en español con los términos, que Whisper toma como contexto
previo. Tiene que caber entero en el prompt inicial: ``FasterWhisper`` lo
cuenta con el tokenizador del modelo al arrancar y se niega si pasa de 223
tokens (hoy, 109 con ``base`` y 103 con ``large-v3-turbo``). Aquí solo se acota
por caracteres, como freno barato también con ``FakeTranscription``.
"""

from importlib.resources import files
from typing import Final

VOCABULARY_RESOURCE: Final = "vocabulario_de_oficio.txt"
# Freno por caracteres; la cuenta exacta, en tokens, la hace FasterWhisper.
MAX_VOCABULARY_CHARACTERS: Final = 700


def load_trade_vocabulary() -> str:
    """El texto del fichero, en una línea. ``ValueError`` si está vacío o es demasiado largo."""
    raw = files(__package__ or __name__).joinpath(VOCABULARY_RESOURCE).read_text("utf-8")
    lines = [line.strip() for line in raw.splitlines()]
    text = " ".join(line for line in lines if line and not line.startswith("#"))
    if not text or len(text) > MAX_VOCABULARY_CHARACTERS:
        msg = "El vocabulario de oficio está vacío o no cabe en el prompt inicial."
        raise ValueError(msg)
    return text
