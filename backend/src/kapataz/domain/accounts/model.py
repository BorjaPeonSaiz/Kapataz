"""Entidades de cuentas: Tenant, User, Session, EmailVerification y PasswordReset."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import NewType, Self
from uuid import UUID, uuid5

from kapataz.domain.accounts.ai_notice import AiNoticeAcceptance
from kapataz.domain.accounts.device import UNKNOWN_DEVICE, Device
from kapataz.domain.accounts.errors import AiNoticePendingError, InvalidDemoParentError
from kapataz.domain.redaction import email_repr, masked_repr, name_repr

TenantId = NewType("TenantId", UUID)
UserId = NewType("UserId", UUID)
SessionId = NewType("SessionId", UUID)

SESSION_TTL = timedelta(days=14)
# La última actividad de una sesión se actualiza como mucho cada cinco minutos,
# para no escribir en la base de datos en cada petición.
SESSION_TOUCH_INTERVAL = timedelta(minutes=5)
EMAIL_VERIFICATION_TTL = timedelta(hours=24)
PASSWORD_RESET_TTL = timedelta(hours=1)
# Cargar los datos de ejemplo son segundos: pasado esto, quien los cargaba ya no está.
DEMO_LOAD_TIMEOUT = timedelta(minutes=5)

# Espacio de nombres fijo del id del espacio de demostración. No cambia nunca:
# los espacios ya creados dejarían de encontrarse.
_DEMO_TENANT_NAMESPACE = UUID("0c44e0ae-77b2-4169-a20e-57700647830c")


class TenantKind(StrEnum):
    STANDARD = "standard"
    # Sin pago: la da el superadministrador para demos y pruebas (RF-SA-04, RN-13).
    COURTESY = "courtesy"
    DEMO = "demo"


class AccountSpace(StrEnum):
    """En qué cuenta trabaja una sesión: la del usuario o su demostración (ADR-024).

    Es un dato de la sesión, nunca de la petición. Los valores viajan en la API.
    """

    OWN = "own"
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
    # Solo en un espacio de demostración: desde cuándo se está cargando, o None si ya está entero.
    demo_loading_since: datetime | None = None

    def __post_init__(self) -> None:
        if (self.kind is TenantKind.DEMO) != (self.parent_tenant_id is not None):
            msg = "Un espacio de demostración, y solo él, tiene cuenta padre."
            raise ValueError(msg)
        if self.demo_loading_since is not None and self.kind is not TenantKind.DEMO:
            msg = "Solo se cargan datos de ejemplo en un espacio de demostración."
            raise ValueError(msg)

    def __repr__(self) -> str:
        # El nombre de la cuenta es el del profesional, que puede ser una persona.
        return masked_repr(self, name=name_repr)

    def is_demo_of(self, account_id: TenantId) -> bool:
        """Si es la demostración de esa cuenta; se comprueba antes de trabajar en ella (S3-09)."""
        return self.kind is TenantKind.DEMO and self.parent_tenant_id == account_id

    def demo_load_abandoned(self, now: datetime) -> bool:
        """La carga se cortó sin poder recogerse (se paró el servidor): hay que vaciarla."""
        since = self.demo_loading_since
        return since is not None and now - since >= DEMO_LOAD_TIMEOUT

    @classmethod
    def demo_of(cls, parent: "Tenant", created_at: datetime, *, loading: bool = False) -> Self:
        """El espacio de demostración de una cuenta normal o de cortesía (RF-CF-04), sin nombre.

        ``loading``: aún le falta contenido, y no se puede entrar en él.
        """
        if parent.kind is TenantKind.DEMO:
            raise InvalidDemoParentError("Un espacio de demostración no tiene otro dentro.")
        return cls(
            id=demo_tenant_id(parent.id),
            name=None,
            kind=TenantKind.DEMO,
            parent_tenant_id=parent.id,
            created_at=created_at,
            demo_loading_since=created_at if loading else None,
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
    ai_notice: AiNoticeAcceptance | None = None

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
    space: AccountSpace = AccountSpace.OWN
    device: Device = UNKNOWN_DEVICE

    def is_active(self, now: datetime) -> bool:
        return self.revoked_at is None and now < self.expires_at

    def needs_touch(self, now: datetime) -> bool:
        return now - self.last_seen_at >= SESSION_TOUCH_INTERVAL


@dataclass(frozen=True, slots=True)
class EmailVerification:
    """Petición de registro, con el email y la contraseña con los que se creará la cuenta.

    La cuenta nace al verificar el email (F-02, F-03): registrarse guarda siempre
    una petición, y si no hay nada que enviar (el email ya tiene cuenta, o no
    está habilitado con el registro cerrado) va sin email ni contraseña. El
    token lo pone el worker al enviar el enlace. Una vez usada o descartada, ya
    no lleva la contraseña.
    """

    id: UUID
    email: str | None
    expires_at: datetime
    used_at: datetime | None
    # Mismo motivo que en ``User``: el hash no sale en el repr.
    password_hash: str | None = field(repr=False)

    def __post_init__(self) -> None:
        pending = self.used_at is None and self.email is not None
        if pending != (self.password_hash is not None):
            msg = "Una petición pendiente con email lleva la contraseña, y las demás no."
            raise ValueError(msg)

    def is_usable(self, now: datetime) -> bool:
        """Sirve una sola vez y antes de caducar (ADR-025)."""
        return self.email is not None and self.used_at is None and now < self.expires_at

    def __repr__(self) -> str:
        return masked_repr(self, email=email_repr)


@dataclass(frozen=True, slots=True)
class PasswordReset:
    """Petición de recuperar la contraseña (RF-AC-03). Sin usuario, no se envía nada (F-03)."""

    id: UUID
    user_id: UserId | None
    expires_at: datetime
    used_at: datetime | None

    def is_usable(self, now: datetime) -> bool:
        return self.user_id is not None and self.used_at is None and now < self.expires_at


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Quién hace la petición y en qué cuenta trabaja.

    ``tenant_id`` es la cuenta de trabajo: la del usuario o, si la sesión está
    en la demostración, su espacio de demostración. Entonces ``demo_of`` es la
    cuenta del usuario, la que paga.
    """

    user_id: UserId
    tenant_id: TenantId
    email: str
    session_id: SessionId
    demo_of: TenantId | None = None
    ai_notice: AiNoticeAcceptance | None = None

    @property
    def ai_notice_pending(self) -> bool:
        """Le falta aceptar el aviso de IA vigente (RNF-01)."""
        return self.ai_notice is None or not self.ai_notice.is_current

    def ensure_ai_notice(self) -> None:
        """``AiNoticePendingError`` si no ha aceptado el aviso de IA vigente (RNF-01)."""
        if self.ai_notice_pending:
            raise AiNoticePendingError("Falta aceptar el aviso de IA.")

    @property
    def space(self) -> AccountSpace:
        return AccountSpace.OWN if self.demo_of is None else AccountSpace.DEMO

    @property
    def paying_tenant_id(self) -> TenantId:
        """La cuenta del usuario: de ella son la suscripción y los límites (RN-12, RNF-16)."""
        return self.demo_of or self.tenant_id

    def __repr__(self) -> str:
        return masked_repr(self, email=email_repr)
