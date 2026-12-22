"""El vocabulario de oficio, prompt inicial de Whisper (RF-VO-04, D8).

Un fichero versionado junto a este módulo, común a todas las cuentas. Una
frase corta en español con los términos, que Whisper toma como contexto
previo. Tiene que caber en los 224 tokens del prompt inicial: el tokenizador
de Whisper llega con el adaptador en la fase 2.2, que lo comprueba; mientras,
se acota por caracteres (unos 4 por token en español).
"""

from importlib.resources import files
from typing import Final

VOCABULARY_RESOURCE: Final = "vocabulario_de_oficio.txt"
# Cota provisional hasta contar tokens con el tokenizador de Whisper (fase 2.2).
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
