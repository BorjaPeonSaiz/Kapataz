"""Frases que Whisper inventa con silencio o ruido (ADR-011, «Ajustes de Whisper»).

Con un audio sin voz, Whisper en español suele devolver créditos de subtítulos
o despedidas de vídeo que aprendió de YouTube. Un resultado que solo es una de
ellas, o que está vacío, es «no se ha entendido»: nunca llega a la caja del
chat. Se compara sin mayúsculas, sin tildes, sin signos y con los espacios
juntados. Una frase así dentro de un dictado real no se toca: el usuario
revisa el texto antes de enviarlo.
"""

import re
import unicodedata
from typing import Final

KNOWN_HALLUCINATIONS: Final = frozenset(
    {
        "subtitulos realizados por la comunidad de amara org",
        "subtitulos por la comunidad de amara org",
        "subtitulado por la comunidad de amara org",
        "gracias por ver el video",
        "gracias por ver",
        "suscribete al canal",
        "no olvides suscribirte",
        "musica",
    }
)

_NOT_WORD: Final = re.compile(r"[\W_]+")


def normalized(text: str) -> str:
    """Minúsculas, sin tildes ni signos y con un espacio entre palabras."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    letters = "".join(char for char in decomposed if not unicodedata.combining(char))
    return _NOT_WORD.sub(" ", letters).strip()


def is_not_understood(text: str) -> bool:
    """Vacío, solo signos o una alucinación conocida (``no-se-ha-entendido``)."""
    plain = normalized(text)
    return not plain or plain in KNOWN_HALLUCINATIONS
