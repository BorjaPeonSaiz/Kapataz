"""Cajas de las palabras en puntos PDF enteros, para la capa de texto y para el OCR (RF-IN-06)."""

import math

from kapataz.application.ports.pdf import TextWord


def word_box(text: str, x0: float, top: float, x1: float, bottom: float) -> TextWord | None:
    """Caja entera en puntos, redondeada hacia fuera y recortada al origen; None si no tiene área.

    La usan la capa de texto y el OCR (con los píxeles ya pasados a puntos).
    """
    if not text.strip() or not all(math.isfinite(v) for v in (x0, top, x1, bottom)):
        return None
    left, upper = max(0, math.floor(x0)), max(0, math.floor(top))
    right, lower = math.ceil(x1), math.ceil(bottom)
    if right <= left or lower <= upper:
        return None
    return TextWord(text, left, upper, right, lower)
