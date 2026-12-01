"""Objeto de valor PhoneNumber: teléfono de contacto en formato internacional (E.164).

Se guarda siempre con prefijo de país (``+34612345678``), así un mismo número
escrito de varias formas es el mismo dato. Sin prefijo se entiende un número
español de nueve cifras. La comprobación es de forma, no de que el número exista
ni de a qué operador pertenece: se admite cualquier número nacional que empiece
por 4 a 9, también el segmento 4, sin atribuir, que usan los datos sintéticos
(ADR-020).
"""

import re
from dataclasses import dataclass
from typing import Final, Self

from kapataz.domain.errors import DomainError
from kapataz.domain.redaction import redacted

SPAIN_PREFIX: Final = "+34"
# E.164: hasta 15 cifras con el prefijo de país; el número más corto en uso tiene 8.
MAX_PHONE_LENGTH: Final = 16

_E164 = re.compile(r"^\+[1-9]\d{7,14}$")
_SPANISH_NATIONAL = re.compile(r"^[4-9]\d{8}$")
# Lo visible en ``repr``: el «+» con las dos primeras cifras (el prefijo de
# España entero) y las dos últimas.
_VISIBLE_HEAD: Final = 3
_VISIBLE_TAIL: Final = 2
# Separadores que la gente escribe y que no forman parte del número.
_SEPARATORS = re.compile(r"[\s.\-()/]")


class InvalidPhoneNumberError(DomainError):
    slug = "telefono-no-valido"


@dataclass(frozen=True, slots=True)
class PhoneNumber:
    """Teléfono normalizado en E.164; los españoles, con nueve cifras tras el +34."""

    value: str

    def __post_init__(self) -> None:
        if not is_valid_phone_number(self.value):
            raise InvalidPhoneNumberError("Teléfono no válido o sin normalizar.")

    @classmethod
    def parse(cls, raw: str) -> Self:
        compact = _SEPARATORS.sub("", raw)
        if compact.startswith("00"):
            compact = "+" + compact[2:]
        elif not compact.startswith("+"):
            compact = SPAIN_PREFIX + compact
        return cls(compact)

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        # Política común de ``domain.redaction``.
        return f"PhoneNumber('{redacted(self.value, head=_VISIBLE_HEAD, tail=_VISIBLE_TAIL)}')"


def is_valid_phone_number(value: str) -> bool:
    """E.164 y, si es español, nueve cifras que empiezan por 4 a 9."""
    if not value.isascii() or _E164.fullmatch(value) is None:
        return False
    if value.startswith(SPAIN_PREFIX):
        return _SPANISH_NATIONAL.fullmatch(value.removeprefix(SPAIN_PREFIX)) is not None
    return True
