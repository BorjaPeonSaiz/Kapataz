"""Objeto de valor EmailAddress, siempre normalizado."""

import re
from dataclasses import dataclass
from typing import Self

from kapataz.domain.accounts.errors import InvalidEmailError
from kapataz.domain.redaction import redacted_email

MAX_EMAIL_LENGTH = 254

# Comprobación deliberadamente sencilla: la prueba real de que el email existe
# es el enlace de verificación (RF-AC-01), no una expresión regular. Sin los signos
# de la cabecera de un correo: «a<ana@example.com>» llegaría a Ana con otro valor, y
# se saltaría su cupo de emails (S10-30).
_CHAR = r"[^@\s<>()\[\],;:\\\"]"
_EMAIL_PATTERN = re.compile(rf"^{_CHAR}+@{_CHAR}+\.(?:(?!\.){_CHAR})+$")


@dataclass(frozen=True, slots=True)
class EmailAddress:
    """Email normalizado (sin espacios y en minúsculas).

    La normalización hace que ``Ana@Example.com`` y ``ana@example.com`` sean la
    misma cuenta: la columna ``users.email`` es única sobre el valor normalizado.
    """

    value: str

    def __post_init__(self) -> None:
        if self.value != self.normalize(self.value) or not _is_valid(self.value):
            raise InvalidEmailError("Email no válido o sin normalizar.")

    @staticmethod
    def normalize(raw: str) -> str:
        """Sin comprobar que sea válido: el límite de intentos cuenta cualquier texto."""
        return raw.strip().lower()

    @classmethod
    def parse(cls, raw: str) -> Self:
        normalized = cls.normalize(raw)
        if not _is_valid(normalized):
            raise InvalidEmailError("Email no válido.")
        return cls(normalized)

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        # Política común de ``domain.redaction``, la misma que el email de ``User``.
        return f"EmailAddress('{redacted_email(self.value)}')"


def _is_valid(value: str) -> bool:
    return (
        0 < len(value) <= MAX_EMAIL_LENGTH
        and value.isprintable()
        and _EMAIL_PATTERN.fullmatch(value) is not None
    )
