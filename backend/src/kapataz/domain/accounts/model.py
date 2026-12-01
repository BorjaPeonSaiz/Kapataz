"""Entidades de cuentas: Tenant, User, Session y EmailVerification."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import NewType, Self
from uuid import UUID, uuid5

from kapataz.domain.accounts.errors import InvalidDemoParentError
from kapataz.domain.redaction import email_repr, masked_repr, name_repr

TenantId = NewType("TenantId", UUID)
UserId = NewType("UserId", UUID)
SessionId = NewType("SessionId", UUID)

SESSION_TTL = timedelta(days=14)
# La última actividad de una sesión se actualiza como mucho cada cinco minutos,
# para no escribir en la base de datos en cada petición.
SESSION_TOUCH_INTERVAL = timedelta(minutes=5)
EMAIL_VERIFICATION_TTL = timedelta(hours=24)

# Espacio de nombres fijo del id del espacio de demostración. No cambia nunca:
# los espacios ya creados dejarían de encontrarse.
_DEMO_TENANT_NAMESPACE = UUID("0c44e0ae-77b2-4169-a20e-57700647830c")


class TenantKind(StrEnum):
    STANDARD = "standard"
    DEMO = "demo"


@dataclass(frozen=True, slots=True)
class Tenant:
    """Cuenta. Un espacio de demostración pertenece a otra cuenta (RF-CF-04, RN-13).

    ``name`` es None hasta que el profesional da sus datos; nunca es el email.
    """

    id: TenantId
    name: str | None
    kind: TenantKind
    parent_tenant_id: TenantId | None
    created_at: datetime

    def __post_init__(self) -> None:
        if (self.kind is TenantKind.DEMO) != (self.parent_tenant_id is not None):
            msg = "Un espacio de demostración, y solo él, tiene cuenta padre."
            raise ValueError(msg)

    def __repr__(self) -> str:
        # El nombre de la cuenta es el del profesional, que puede ser una persona.
        return masked_repr(self, name=name_repr)

    @classmethod
    def demo_of(cls, parent: "Tenant", created_at: datetime) -> Self:
        """El espacio de demostración de una cuenta normal (RF-CF-04), sin nombre."""
        if parent.kind is not TenantKind.STANDARD:
            raise InvalidDemoParentError("Un espacio de demostración no tiene otro dentro.")
        return cls(
            id=demo_tenant_id(parent.id),
            name=None,
            kind=TenantKind.DEMO,
            parent_tenant_id=parent.id,
            created_at=created_at,
        )


def demo_tenant_id(parent_id: TenantId) -> TenantId:
    """Id del único espacio de demostración de una cuenta, derivado del de la cuenta.

    RLS solo deja ver la fila de ``tenants`` de la cuenta fijada (ADR-024): desde
    la cuenta no se puede buscar su espacio por ``parent_tenant_id``. Con el id
    derivado se encuentra sin saltarse RLS, y la clave primaria impide que una
    cuenta tenga dos.
    """
    return TenantId(uuid5(_DEMO_TENANT_NAMESPACE, str(parent_id)))


@dataclass(frozen=True, slots=True)
class User:
    id: UserId
    tenant_id: TenantId
    email: str
    # Un hash Argon2 se puede atacar sin conexión: no sale ni en parte.
    password_hash: str = field(repr=False)
    email_verified_at: datetime | None
    created_at: datetime

    @property
    def is_verified(self) -> bool:
        return self.email_verified_at is not None

    def __repr__(self) -> str:
        return masked_repr(self, email=email_repr)


@dataclass(frozen=True, slots=True)
class Session:
    id: SessionId
    user_id: UserId
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    revoked_at: datetime | None

    def is_active(self, now: datetime) -> bool:
        return self.revoked_at is None and now < self.expires_at

    def needs_touch(self, now: datetime) -> bool:
        return now - self.last_seen_at >= SESSION_TOUCH_INTERVAL


@dataclass(frozen=True, slots=True)
class EmailVerification:
    """Enlace de verificación del email, con la contraseña del registro que lo pidió.

    Verificar aplica ``password_hash`` (F-02): quien abre el enlace en el buzón
    se queda con la contraseña de ese registro, no con la de quien registró
    antes el mismo email sin poder leerlo. Mientras está pendiente lleva el
    hash; una vez usado o descartado ya no (migración 0012).
    """

    id: UUID
    user_id: UserId
    expires_at: datetime
    used_at: datetime | None
    # Mismo motivo que en ``User``: el hash no sale en el repr.
    password_hash: str | None = field(repr=False)

    def __post_init__(self) -> None:
        if (self.used_at is None) != (self.password_hash is not None):
            msg = "Un enlace pendiente lleva la contraseña del registro, y uno usado no."
            raise ValueError(msg)

    def is_usable(self, now: datetime) -> bool:
        """Un enlace sirve una sola vez y antes de caducar (ADR-025)."""
        return self.used_at is None and now < self.expires_at


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Quién hace la petición y en qué cuenta trabaja."""

    user_id: UserId
    tenant_id: TenantId
    email: str
    session_id: SessionId

    def __repr__(self) -> str:
        return masked_repr(self, email=email_repr)
