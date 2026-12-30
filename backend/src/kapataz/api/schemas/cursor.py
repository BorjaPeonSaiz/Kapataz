"""Cursor de los listados paginados: documentos, presupuestos, facturas y compras.

Es opaco para el cliente: base64 de los campos por los que se ordena.
"""

import base64
import binascii
from collections.abc import Callable
from datetime import UTC, datetime

from kapataz.application.errors import ApplicationError

_SEPARATOR = "|"


class InvalidCursorError(ApplicationError):
    slug = "cursor-no-valido"


def encode_cursor(*parts: str) -> str:
    raw = _SEPARATOR.join(parts)
    return base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii").rstrip("=")


def decode_cursor[T](text: str, build: Callable[[list[str]], T]) -> T:
    """El cursor que hace ``build`` con sus campos; si falla con ``ValueError``, no es válido."""
    try:
        padded = text + "=" * (-len(text) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
        return build(raw.split(_SEPARATOR))
    except (ValueError, UnicodeError, binascii.Error) as error:
        raise InvalidCursorError("El cursor no es válido.") from error


def cursor_instant(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    if at.tzinfo is None:
        msg = "El instante de un cursor lleva zona horaria."
        raise ValueError(msg)
    try:
        return at.astimezone(UTC)
    except OverflowError as error:
        msg = "El instante de un cursor no cabe en UTC."
        raise ValueError(msg) from error
