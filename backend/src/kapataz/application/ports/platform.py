"""La plataforma: ajustes, superadministrador, cambios con rastro y agregados (ADR-031)."""

from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId, TenantKind, UserId
from kapataz.domain.accounts.registration_policy import RegistrationPolicy
from kapataz.domain.ai_usage.model import ModelPrices, TokenCount
from kapataz.domain.platform.admin import (
    PlatformAdmin,
    PlatformAdminId,
    PlatformAuthor,
    PlatformSession,
    SessionAuthor,
)
from kapataz.domain.platform.settings import PlatformSetting, PlatformSettings


@dataclass(frozen=True, slots=True)
class AllowedEmail:
    id: UUID
    email: str = field(repr=False)
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AccountUsage:
    """Una cuenta vista desde la zona: metadatos y sumas, nunca su negocio (RF-SA-05)."""

    tenant_id: TenantId
    email: str = field(repr=False)
    kind: TenantKind
    created_at: datetime
    # El suyo, o ``None`` si le vale el de la plataforma.
    token_limit: int | None
    # Tokens del mes por modelo, con los de su demostración.
    usage: Mapping[str, TokenCount]


@dataclass(frozen=True, slots=True)
class PlatformChange:
    """Un cambio registrado (RF-SA-06). ``admin_email`` es ``None`` si lo hizo el servidor."""

    id: UUID
    occurred_at: datetime
    action: str
    admin_email: str | None = field(repr=False)
    setting: str | None
    subject_id: UUID | None
    old_value: str | None
    new_value: str | None


@dataclass(frozen=True, slots=True)
class PageKey:
    """La última fila de la página anterior: su fecha y su id."""

    at: datetime
    id: UUID


@dataclass(frozen=True, slots=True)
class NewCourtesyAccount:
    tenant_id: TenantId
    user_id: UserId
    email: EmailAddress
    password_hash: str = field(repr=False)


class PlatformChanges(Protocol):
    """Los cambios de un autor. Cada uno valida, cambia y queda registrado a la vez (K8)."""

    async def change_setting(self, setting: PlatformSetting, value: str | None) -> bool:
        """``False``, sin registrar nada, si ya valía eso. ``ModelNotAllowedError`` con un
        modelo que no está en la lista permitida. ``PlatformCodeRequiredError`` si sube un
        límite de IA desde la zona sin confirmar."""
        ...

    async def activate_model(self, name: str, prices: ModelPrices) -> None:
        """Lo añade a la lista permitida con sus precios y pasa a usarlo."""
        ...

    async def revert_model(self) -> None:
        """Vuelve al anterior y quita el actual de la lista permitida."""
        ...

    async def change_account_limit(self, tenant_id: TenantId, tokens: int | None) -> bool:
        """``PlatformCodeRequiredError`` si lo sube desde la zona sin confirmar."""
        ...

    async def create_courtesy_account(self, account: NewCourtesyAccount) -> None: ...

    async def allow_email(self, new_id: UUID, email: EmailAddress) -> UUID:
        """El id de su fila, también si ya estaba habilitado."""
        ...

    async def disallow_email(self, email_id: UUID) -> None: ...


class PlatformChangesScope(Protocol):
    """Una transacción con los cambios de ese autor. Se confirma al salir sin error."""

    def __call__(self, author: PlatformAuthor) -> AbstractAsyncContextManager[PlatformChanges]: ...


class PlatformQueries(Protocol):
    """Lo que ve la zona. Pide la sesión, y si no está vigente, ``PlatformAccessError``."""

    async def accounts(
        self, month: datetime, *, search: str | None, after: PageKey | None, limit: int
    ) -> tuple[AccountUsage, ...]:
        """De la más nueva a la más antigua, sin las demostraciones."""
        ...

    async def month_usage(self, month: datetime) -> Mapping[str, TokenCount]:
        """Tokens del mes de toda la plataforma, por modelo."""
        ...

    async def account_counts(self) -> Mapping[TenantKind, int]: ...

    async def changes(self, *, after: PageKey | None, limit: int) -> tuple[PlatformChange, ...]: ...


class PlatformRepository(Protocol):
    """Las tablas globales de la plataforma, con lo que puede el rol de la app."""

    async def settings(self) -> PlatformSettings: ...

    async def registration_policy(self, email: EmailAddress) -> RegistrationPolicy:
        """La política con ese email en la lista, si está habilitado (RN-13)."""
        ...

    async def allowed_emails(self) -> tuple[AllowedEmail, ...]: ...

    async def record_newest_opus(self, model: str, released_at: datetime) -> None:
        """Apunta lo que ha visto la comprobación diaria. No cambia el modelo (ADR-005)."""
        ...

    async def get_admin_by_email(self, email: EmailAddress) -> PlatformAdmin | None: ...

    async def get_admin_for_update(self, admin_id: PlatformAdminId) -> PlatformAdmin | None: ...

    async def use_step(self, admin_id: PlatformAdminId, step: int) -> None:
        """Gasta el código de ese paso y los anteriores."""
        ...

    async def add_session(self, session: PlatformSession, token_hash: str) -> None: ...

    async def get_session(
        self, token_hash: str
    ) -> tuple[PlatformSession, PlatformAdmin] | None: ...

    async def touch_session(self, session: PlatformSession) -> None: ...

    async def delete_session(self, token_hash: str) -> None: ...

    async def purge_sessions(self, now: datetime) -> int: ...

    def changes_by(self, author: SessionAuthor) -> PlatformChanges: ...

    def queries_of(self, session_hash: str) -> PlatformQueries: ...


@dataclass(frozen=True, slots=True)
class AdminCredentials:
    """Lo que guarda un superadministrador, con el código ya comprobado."""

    encrypted_secret: bytes = field(repr=False)
    used_step: int
    # ``None`` al renovar solo el segundo factor.
    password_hash: str | None = field(default=None, repr=False)


class PlatformOperator(Protocol):
    """Lo que solo hace el servidor, con el rol ``kapataz_operator`` (K28). Cada uno, su
    transacción."""

    async def find_admin(self, email: EmailAddress) -> PlatformAdminId | None: ...

    async def create_admin(
        self, admin_id: PlatformAdminId, email: EmailAddress, credentials: AdminCredentials
    ) -> None: ...

    async def renew_admin(self, admin_id: PlatformAdminId, credentials: AdminCredentials) -> None:
        """También cierra sus sesiones."""
        ...

    async def remove_second_factor(self, email: EmailAddress) -> UserId:
        """Lo quita a un cliente, lo registra y encola el aviso a su dueño (K6)."""
        ...


@dataclass(frozen=True, slots=True)
class PublishedModel:
    name: str
    released_at: datetime


class ModelCatalog(Protocol):
    async def newest_opus(self) -> PublishedModel | None:
        """El Opus más reciente que ofrece la API, o ``None``. No gasta tokens (ADR-005)."""
        ...
