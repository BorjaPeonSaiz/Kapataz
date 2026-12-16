"""Búsqueda con LIKE sobre texto del usuario: sus ``%`` y ``_`` son letras, no comodines."""

from typing import Final

LIKE_ESCAPE: Final = "\\"


def escape_like(raw: str) -> str:
    """``raw`` con los comodines de LIKE escapados con ``LIKE_ESCAPE``."""
    return (
        raw.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", f"{LIKE_ESCAPE}%")
        .replace("_", f"{LIKE_ESCAPE}_")
    )
