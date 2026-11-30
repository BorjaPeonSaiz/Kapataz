"""Puerto de hash de contraseñas (ADR-025: Argon2id)."""

from typing import Protocol


class PasswordHasherBusyError(Exception):
    """Hay demasiados cálculos de contraseña en marcha o esperando (F-04).

    Cada uno reserva mucha memoria: en vez de encolar sin fin, se rechaza y la
    API responde 429 con ``Retry-After``. No dice nada de la cuenta.
    """


class PasswordHasher(Protocol):
    async def hash(self, plain: str) -> str:
        """Lanza ``PasswordHasherBusyError`` si no hay sitio para otro cálculo."""
        ...

    async def verify(self, password_hash: str, plain: str) -> bool:
        """``True`` si coincide; ``False`` si no o si el hash no es válido.

        Solo lanza ``PasswordHasherBusyError``, igual que ``hash``.
        """
        ...
