"""Objeto de valor Iban: cuenta bancaria según ISO 13616, con su control mod 97 (ISO 7064).

Es la cuenta que el profesional da a sus clientes para cobrar por transferencia
(RF-CF-01). Se normaliza como el NIF (``TaxId``): mayúsculas, sin espacios ni
guiones. Además del control se comprueba la longitud del país en los países
SEPA, que es donde cobra un autónomo de oficio español; del resto solo se exige
el formato general.
"""

import re
from dataclasses import dataclass
from typing import Final, Self

from kapataz.domain.errors import DomainError
from kapataz.domain.redaction import redacted

MIN_IBAN_LENGTH: Final = 15
MAX_IBAN_LENGTH: Final = 34
_MODULUS: Final = 97
# Con el control bien calculado, los dígitos van de 02 a 98 (ISO 7064 MOD 97-10).
# 00, 01 y 99 pueden dar resto 1, pero ningún IBAN emitido los lleva.
_MIN_CHECK_DIGITS: Final = 2
_MAX_CHECK_DIGITS: Final = 98

# Longitud del IBAN en los países SEPA (registro IBAN de SWIFT).
_SEPA_LENGTHS: Final[dict[str, int]] = {
    "AD": 24, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24, "DE": 22,
    "DK": 18, "EE": 20, "ES": 24, "FI": 18, "FR": 27, "GB": 22, "GI": 23, "GR": 27,
    "HR": 21, "HU": 28, "IE": 22, "IS": 26, "IT": 27, "LI": 21, "LT": 20, "LU": 20,
    "LV": 21, "MC": 27, "MT": 31, "NL": 18, "NO": 15, "PL": 28, "PT": 25, "RO": 24,
    "SE": 24, "SI": 19, "SK": 24, "SM": 27, "VA": 22,
}  # fmt: skip

_PATTERN = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]+$")
# Separadores que la gente escribe al copiar la cuenta («ES91 2100 0418 …»).
_SEPARATORS = re.compile(r"[\s\-]")
# Lo visible en ``repr``: el país y cuatro cifras bastan para reconocer la cuenta.
_VISIBLE_HEAD: Final = 2
_VISIBLE_TAIL: Final = 4


class InvalidIbanError(DomainError):
    """El IBAN no tiene el formato, la longitud de su país o el control mod 97 correctos."""

    slug = "iban-no-valido"


@dataclass(frozen=True, slots=True)
class Iban:
    """IBAN normalizado (mayúsculas, sin espacios ni guiones) y con el control correcto."""

    value: str

    def __post_init__(self) -> None:
        if not is_valid_iban(self.value):
            raise InvalidIbanError("IBAN no válido o sin normalizar.")

    @classmethod
    def parse(cls, raw: str) -> Self:
        return cls(_SEPARATORS.sub("", raw).upper())

    @property
    def country(self) -> str:
        return self.value[:2]

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        # Política común de ``domain.redaction``: el país y las últimas cifras.
        return f"Iban('{redacted(self.value, head=_VISIBLE_HEAD, tail=_VISIBLE_TAIL)}')"


def is_valid_iban(value: str) -> bool:
    """Formato, longitud del país (SEPA) y control mod 97 de un IBAN ya normalizado."""
    if not (MIN_IBAN_LENGTH <= len(value) <= MAX_IBAN_LENGTH) or not value.isascii():
        return False
    if _PATTERN.fullmatch(value) is None:
        return False
    expected = _SEPA_LENGTHS.get(value[:2])
    if expected is not None and len(value) != expected:
        return False
    if not _MIN_CHECK_DIGITS <= int(value[2:4]) <= _MAX_CHECK_DIGITS:
        return False
    return _mod97(value[4:] + value[:4]) == 1


def _mod97(rearranged: str) -> int:
    # Cada letra vale su posición más 9 (A = 10 … Z = 35), como en ISO 13616.
    return int("".join(str(int(char, 36)) for char in rearranged)) % _MODULUS
