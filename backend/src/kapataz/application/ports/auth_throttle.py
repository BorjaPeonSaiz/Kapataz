"""Contadores del límite de intentos (ADR-025, «Precisiones del Bloque 10»)."""

from datetime import datetime
from typing import Protocol

from kapataz.domain.accounts.throttling import Attempts, ThrottleKey


class ThrottleKeys(Protocol):
    """Resume el email y la IP con una clave del servidor: la tabla no los guarda."""

    def email(self, email: str) -> str: ...

    def ip(self, ip: str) -> str: ...


class AuthThrottleRepository(Protocol):
    """Tabla global ``auth_throttles``, sin RLS: se usa antes de saber la cuenta (ADR-024)."""

    async def lock(self, key: ThrottleKey, at: datetime) -> Attempts:
        """Bloquea el contador hasta el final de la transacción; si no existe, lo crea vacío."""
        ...

    async def save(self, key: ThrottleKey, attempts: Attempts, at: datetime) -> None:
        """Requiere el contador bloqueado con ``lock``. Vacío, lo borra."""
        ...

    async def clear_email(self, email_hash: str) -> None:
        """Borra todos los contadores de ese email, desde cualquier IP.

        Requiere bloqueado el de ``LOGIN_EMAIL``: si no, puede esperar a una
        entrada que lo espera a él.
        """
        ...

    async def purge(self, before: datetime) -> int:
        """Borra los que no se tocan desde ``before``, salvo los que estén en uso. Dice cuántos."""
        ...
