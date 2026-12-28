"""Contadores del límite de intentos (ADR-025, «Precisiones del Bloque 10»)."""

from datetime import datetime
from typing import Protocol

from kapataz.domain.accounts.throttling import Attempts, ThrottleKey


class ThrottleKeys(Protocol):
    """Resume el email y la IP con una clave del servidor: la tabla no los guarda.

    También firma la cookie de un dispositivo que ya entró bien en una cuenta (S10-32).
    """

    def email(self, email: str) -> str: ...

    def ip(self, ip: str) -> str: ...

    def new_device_token(self, credentials: str, expires_at: datetime) -> str:
        """Lo que guarda el navegador. Solo vale con esas credenciales, que no lleva dentro."""
        ...

    def known_device(self, token: str, credentials: str, now: datetime) -> str | None:
        """El resumen del dispositivo, o ``None`` si la firma, la cuenta o el plazo no valen."""
        ...


class AuthThrottleRepository(Protocol):
    """Tabla global ``auth_throttles``, sin RLS: se usa antes de saber la cuenta (ADR-024)."""

    async def lock(self, key: ThrottleKey, at: datetime) -> Attempts:
        """Bloquea el contador hasta el final de la transacción; si no existe, lo crea vacío."""
        ...

    async def save(self, key: ThrottleKey, attempts: Attempts, at: datetime) -> None:
        """Requiere el contador bloqueado con ``lock``. Vacío, lo borra."""
        ...

    async def clear_email(self, email_hash: str) -> None:
        """Borra los contadores de ese email, desde cualquier IP, menos los de los códigos.

        Requiere bloqueado el de ``LOGIN_EMAIL``: si no, puede esperar a una
        entrada que lo espera a él.
        """
        ...

    async def purge(self, before: datetime) -> int:
        """Borra los que no se tocan desde ``before``, salvo los que estén en uso. Dice cuántos."""
        ...
