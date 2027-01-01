"""EmailPort: email transaccional, y la cola por la que sale (ADR-025, ADR-026)."""

from enum import StrEnum
from typing import Protocol
from uuid import UUID

from kapataz.domain.accounts.email_address import EmailAddress


class EmailDeliveryError(Exception):
    """El proveedor SMTP no aceptó el mensaje."""


class EmailPort(Protocol):
    """Solo lo usa el worker (``SendAccountEmail``): ninguna petición espera al SMTP.

    ``support`` es la dirección a la que escribir (RF-SA-08), si está puesta.
    """

    async def send_email_verification(
        self, to: EmailAddress, verification_url: str, support: EmailAddress | None = None
    ) -> None:
        """Envía el enlace de verificación de un solo uso (RF-AC-01)."""
        ...

    async def send_password_reset(
        self, to: EmailAddress, reset_url: str, support: EmailAddress | None = None
    ) -> None:
        """Envía el enlace de un solo uso para elegir otra contraseña (RF-AC-03)."""
        ...

    async def send_password_changed(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        """Avisa de que la contraseña ha cambiado. ``recovery_url`` no lleva ningún token."""
        ...

    async def send_second_factor_blocked(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        """Avisa de que alguien sabe la contraseña y ha fallado el código (RF-AC-04)."""
        ...

    async def send_second_factor_activated(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        """Avisa de que al entrar ya se pide un código (RF-AC-04)."""
        ...

    async def send_recovery_codes_renewed(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        """Avisa de que hay códigos de recuperación nuevos (RF-AC-04)."""
        ...

    async def send_second_factor_removed(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        """Avisa de que ya no se pide un código al entrar (RF-AC-04)."""
        ...

    async def send_platform_code_failed(self, to: EmailAddress) -> None:
        """Avisa al superadministrador de que alguien sabe su contraseña (S10-39)."""
        ...


class AccountEmailKind(StrEnum):
    """Qué email de la cuenta se envía. Los valores viajan en la tarea."""

    VERIFICATION = "email_verification"
    PASSWORD_RESET = "password_reset"  # noqa: S105 - es un tipo de email, no un secreto
    PASSWORD_CHANGED = "password_changed"  # noqa: S105 - es un tipo de email, no un secreto
    SECOND_FACTOR_BLOCKED = "second_factor_blocked"
    SECOND_FACTOR_ACTIVATED = "second_factor_activated"
    SECOND_FACTOR_REMOVED = "second_factor_removed"
    RECOVERY_CODES_RENEWED = "recovery_codes_renewed"
    # El único que no va a un usuario, sino a un superadministrador (ADR-031).
    PLATFORM_CODE_FAILED = "platform_code_failed"


class AccountEmailQueue(Protocol):
    async def enqueue(self, kind: AccountEmailKind, reference: UUID) -> None:
        """Encola el email en la transacción en curso, solo con su identificador (P-13).

        ``reference`` es la petición (``EmailVerification`` o ``PasswordReset``)
        o, en los avisos, el usuario o el superadministrador.
        """
        ...
