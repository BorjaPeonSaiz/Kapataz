"""Etiquetas de datos del prompt: ningún texto de terceros puede imitarlas (RN-05, ADR-019).

El contenido que no es nuestro (un documento importado, un resultado de
herramienta, un mensaje del usuario o una respuesta anterior del modelo) va
delimitado por etiquetas como ``<documento_importado>`` o
``<resultado_herramienta>``. Si ese texto trae algo que se lee como una de
ellas, abierta o cerrada, podría cerrar el bloque de datos y abrir otro.
Se neutraliza cambiando su «<» por «‹»: se lee igual y ya no es una etiqueta.

Se busca también en la **vista compatible** (``compatible_view``, la misma de
la seudonimización; hallazgo S6-09): una etiqueta con el «<» o las letras de
ancho completo, o con un invisible dentro (un espacio de anchura cero entre
dos letras), la lee el modelo como la normal, pero una expresión
regular sobre el original no la ve. Lo encontrado en la vista se lleva a su
carácter del original, que es el que se cambia; la longitud no cambia.
"""

import re
from collections.abc import Iterable
from typing import Final

from kapataz.domain.compatible_text import compatible_view

NEUTRAL_OPENING: Final = "\N{SINGLE LEFT-POINTING ANGLE QUOTATION MARK}"


def tag_lookalike(tags: Iterable[str]) -> re.Pattern[str]:
    """Lo que se lee como una de ``tags``, abierta o cerrada, con espacios o mayúsculas."""
    names = "|".join(re.escape(tag) for tag in tags)
    return re.compile(rf"<\s*/?\s*(?:{names})", re.IGNORECASE)


def neutralize_tags(text: str, lookalike: re.Pattern[str]) -> str:
    """``text`` con el «<» de cada etiqueta que imita las nuestras cambiado por «‹»."""
    view, positions = compatible_view(text)
    starts = {positions[match.start()] for match in lookalike.finditer(view)}
    if not starts:
        return text
    return "".join(NEUTRAL_OPENING if index in starts else char for index, char in enumerate(text))
