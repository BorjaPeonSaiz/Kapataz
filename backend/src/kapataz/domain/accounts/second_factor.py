"""Segundo factor con códigos TOTP y de recuperación (RF-AC-04, P-03, ADR-025).

Solo las reglas. El cálculo del código, el cifrado del secreto y los resúmenes
los pone ``application.ports.second_factor``.
"""

import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Final, Self
from uuid import UUID

from kapataz.domain.accounts.model import UserId

RECOVERY_CODE_COUNT: Final = 10
# La sesión a medias, entre la contraseña y el código.
LOGIN_CHALLENGE_TTL: Final = timedelta(minutes=5)
MAX_CHALLENGE_FAILURES: Final = 5
# Lo más largo que se admite escrito, con espacios y guiones.
MAX_CODE_LENGTH: Final = 32

_TOTP_CODE = re.compile(r"[0-9]{6}")
_SEPARATORS = re.compile(r"[\s-]+")


def normalize_code(raw: str) -> str:
    """Sin espacios ni guiones y en mayúsculas: «123 456» y «abcde-fghij» valen."""
    return _SEPARATORS.sub("", raw).upper()


def is_totp_code(code: str) -> bool:
    """Seis cifras. Un código de recuperación es más largo: no se confunden."""
    return _TOTP_CODE.fullmatch(code) is not None


@dataclass(frozen=True, slots=True)
class SecondFactor:
    """El segundo factor de un usuario. Preparado, no pide nada hasta que se activa."""

    # Cifrado con una clave que no está en la base de datos (K5). Ni así sale en el repr.
    encrypted_secret: bytes = field(repr=False)
    activated_at: datetime | None = None
    # El último paso de 30 segundos usado: su código y los anteriores ya no valen.
    last_used_step: int | None = None
    # Resúmenes de los que quedan sin usar.
    recovery_code_hashes: tuple[str, ...] = field(default=(), repr=False)

    @property
    def is_active(self) -> bool:
        return self.activated_at is not None

    def activate(self, step: int, recovery_code_hashes: tuple[str, ...], at: datetime) -> Self:
        """Con el código de ``step``, que queda gastado."""
        return replace(
            self,
            activated_at=at,
            last_used_step=step,
            recovery_code_hashes=recovery_code_hashes,
        )

    def with_recovery_codes(self, recovery_code_hashes: tuple[str, ...]) -> Self:
        return replace(self, recovery_code_hashes=recovery_code_hashes)

    def use_step(self, step: int) -> Self | None:
        """Gasta el código de ese paso, o ``None`` si ya se usó ese o uno posterior."""
        if self.last_used_step is not None and step <= self.last_used_step:
            return None
        return replace(self, last_used_step=step)

    def use_recovery_code(self, code_hash: str) -> Self | None:
        """Gasta ese código de recuperación, o ``None`` si no es uno de los que quedan."""
        if code_hash not in self.recovery_code_hashes:
            return None
        left = tuple(stored for stored in self.recovery_code_hashes if stored != code_hash)
        return replace(self, recovery_code_hashes=left)


@dataclass(frozen=True, slots=True)
class LoginChallenge:
    """Sesión a medias: la contraseña era buena y falta el código.

    No es una ``Session`` ni comparte su tabla: nada que lea sesiones puede
    tomarla por una completa. Se borra al usarla o al anularla.
    """

    id: UUID
    user_id: UserId
    expires_at: datetime
    failures: int = 0

    def is_usable(self, now: datetime) -> bool:
        return now < self.expires_at and self.failures < MAX_CHALLENGE_FAILURES

    def fail(self) -> Self:
        return replace(self, failures=self.failures + 1)
