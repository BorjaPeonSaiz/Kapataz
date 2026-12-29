"""El superadministrador y su sesión (RF-SA-01, ADR-031, K8)."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Final, NewType, Self
from uuid import UUID

from kapataz.domain.redaction import redacted_email

PlatformAdminId = NewType("PlatformAdminId", UUID)

PLATFORM_SESSION_TTL: Final = timedelta(hours=8)
PLATFORM_SESSION_IDLE: Final = timedelta(minutes=30)
# Cada cuánto se apunta que la sesión se usa: no hace falta escribir en cada petición.
PLATFORM_SESSION_TOUCH: Final = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class PlatformAdmin:
    """No es un ``User`` ni tiene cuenta: nada que lea usuarios puede tomarlo por uno."""

    id: PlatformAdminId
    email: str
    password_hash: str = field(repr=False)
    # Cifrado con SECOND_FACTOR_KEY (K5).
    encrypted_secret: bytes = field(repr=False)
    # El último paso de 30 segundos usado: su código y los anteriores ya no valen.
    last_used_step: int

    def __repr__(self) -> str:
        return f"PlatformAdmin(id={self.id}, email='{redacted_email(self.email)}')"

    def can_use(self, step: int | None) -> bool:
        return step is not None and step > self.last_used_step


@dataclass(frozen=True, slots=True)
class PlatformSession:
    id: UUID
    admin_id: PlatformAdminId
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime

    @classmethod
    def open(cls, session_id: UUID, admin_id: PlatformAdminId, now: datetime) -> Self:
        return cls(session_id, admin_id, now, now, now + PLATFORM_SESSION_TTL)

    def is_usable(self, now: datetime) -> bool:
        return now < self.expires_at and now < self.last_seen_at + PLATFORM_SESSION_IDLE

    def touched(self, now: datetime) -> Self | None:
        """La sesión con el uso de ahora, o ``None`` si aún no toca apuntarlo."""
        if now - self.last_seen_at < PLATFORM_SESSION_TOUCH:
            return None
        return replace(self, last_seen_at=now)


@dataclass(frozen=True, slots=True)
class SessionAuthor:
    """Quien cambia algo desde la zona. Solo el resumen del token: el autor lo resuelve la
    base de datos (ADR-031)."""

    session_hash: str = field(repr=False)
    # Ha confirmado este cambio con el código. Sin él, no se sube un límite de IA (K22).
    confirmed: bool = False


@dataclass(frozen=True, slots=True)
class ServerAuthor:
    """``kapataz-admin``, con el rol ``kapataz_operator`` (K9, K28)."""


type PlatformAuthor = SessionAuthor | ServerAuthor
