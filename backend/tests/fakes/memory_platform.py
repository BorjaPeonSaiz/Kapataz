"""La plataforma en memoria: lo que hacen las tablas y las funciones de la migración 0036.

Las reglas de verdad las prueba ``tests/integration`` contra PostgreSQL; aquí, lo justo
para que los casos de uso y la API se comporten igual.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.platform import (
    AccountUsage,
    AdminCredentials,
    AllowedEmail,
    NewCourtesyAccount,
    PageKey,
    PlatformChange,
    PlatformChanges,
)
from kapataz.domain.accounts.errors import (
    EmailAlreadyRegisteredError,
    SecondFactorStateError,
    UserNotFoundError,
)
from kapataz.domain.accounts.model import Tenant, TenantId, TenantKind, User, UserId
from kapataz.domain.accounts.registration_policy import RegistrationPolicy
from kapataz.domain.ai_usage.model import AiLimits, ModelPrices, TokenCount
from kapataz.domain.platform.admin import (
    PlatformAdmin,
    PlatformAdminId,
    PlatformAuthor,
    PlatformSession,
    ServerAuthor,
    SessionAuthor,
)
from kapataz.domain.platform.errors import (
    ModelNotAllowedError,
    NoPreviousModelError,
    PlatformAccessError,
    PlatformAdminExistsError,
    PlatformCodeRequiredError,
    PlatformSubjectNotFoundError,
)
from kapataz.domain.platform.settings import KnownModel, PlatformSetting, PlatformSettings

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterable, Mapping
    from contextlib import AbstractAsyncContextManager

    from kapataz.domain.accounts.email_address import EmailAddress
    from tests.fakes.memory_uow import MemoryState, MemoryUnitOfWorkFactory

# El doble no tiene reloj: cada cambio va un segundo después del anterior.
_FIRST_CHANGE = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)
_FIELDS = {
    PlatformSetting.CLAUDE_MODEL: "claude_model",
    PlatformSetting.EFFORT_CHAT: "effort_chat",
    PlatformSetting.EFFORT_CLASSIFICATION: "effort_classification",
    PlatformSetting.EFFORT_EXTRACTION: "effort_extraction",
    PlatformSetting.ACCOUNT_TOKEN_LIMIT: "account_token_limit",
    PlatformSetting.GLOBAL_TOKEN_LIMIT: "global_token_limit",
    PlatformSetting.GRACE_DAYS: "grace_days",
    PlatformSetting.READ_ONLY_DAYS: "read_only_days",
    PlatformSetting.REGISTRATION_OPEN: "registration_open",
    PlatformSetting.SUPPORT_EMAIL: "support_email",
}


def memory_limits(state: MemoryState, tenant_id: TenantId) -> AiLimits:
    return state.platform_settings[1].limits(state.token_limits.get(tenant_id))


def _record(
    state: MemoryState,
    author: PlatformAdmin | None,
    action: str,
    *,
    setting: PlatformSetting | None = None,
    subject: UUID | None = None,
    old: str | None = None,
    new: str | None = None,
) -> None:
    number = len(state.platform_changes)
    state.platform_changes[number] = PlatformChange(
        id=uuid4(),
        occurred_at=_FIRST_CHANGE + timedelta(seconds=number),
        action=action,
        admin_email=None if author is None else author.email,
        setting=None if setting is None else setting.value,
        subject_id=subject,
        old_value=old,
        new_value=new,
    )


def _text(value: object) -> str | None:
    if value is None or isinstance(value, str):
        return value
    return str(value).lower()


class MemoryPlatformChanges:
    def __init__(
        self, state: MemoryState, author: PlatformAdmin | None, *, confirmed: bool
    ) -> None:
        self._s = state
        self._author = author
        self._confirmed = confirmed

    def _raise(self, before: int, after: int) -> None:
        if after > before and not self._confirmed:
            raise PlatformCodeRequiredError("KZP08")

    async def change_setting(self, setting: PlatformSetting, value: str | None) -> bool:
        settings = self._s.platform_settings[1]
        name = _FIELDS[setting]
        before = getattr(settings, name)
        new: Any = value
        if isinstance(before, bool):
            new = value == "true"
        elif isinstance(before, int):
            new = int(value or "")
            if setting in {
                PlatformSetting.ACCOUNT_TOKEN_LIMIT,
                PlatformSetting.GLOBAL_TOKEN_LIMIT,
            }:
                self._raise(before, new)
        changes: dict[str, Any] = {name: new}
        if setting is PlatformSetting.CLAUDE_MODEL:
            if not any(model.name == value and model.is_allowed for model in settings.models):
                raise ModelNotAllowedError("KZP02")
            changes["previous_claude_model"] = before
        if new == before:
            return False
        self._s.platform_settings[1] = replace(settings, **changes)
        _record(
            self._s,
            self._author,
            "setting_changed",
            setting=setting,
            old=_text(before),
            new=_text(new),
        )
        return True

    async def activate_model(self, name: str, prices: ModelPrices) -> None:
        settings = self._s.platform_settings[1]
        others = tuple(model for model in settings.models if model.name != name)
        previous = (
            settings.previous_claude_model
            if settings.claude_model == name
            else settings.claude_model
        )
        self._s.platform_settings[1] = replace(
            settings,
            models=(*others, KnownModel(name, prices, is_allowed=True)),
            claude_model=name,
            previous_claude_model=previous,
        )
        _record(
            self._s,
            self._author,
            "model_activated",
            setting=PlatformSetting.CLAUDE_MODEL,
            old=settings.claude_model,
            new=f"{name} (entrada {prices.input}, salida {prices.output}, escritura de caché "
            f"{prices.cache_creation}, lectura de caché {prices.cache_read})",
        )

    async def revert_model(self) -> None:
        settings = self._s.platform_settings[1]
        if settings.previous_claude_model is None:
            raise NoPreviousModelError("KZP03")
        self._s.platform_settings[1] = replace(
            settings,
            models=tuple(
                replace(model, is_allowed=model.is_allowed and model.name != settings.claude_model)
                for model in settings.models
            ),
            claude_model=settings.previous_claude_model,
            previous_claude_model=None,
        )
        _record(
            self._s,
            self._author,
            "model_reverted",
            setting=PlatformSetting.CLAUDE_MODEL,
            old=settings.claude_model,
            new=settings.previous_claude_model,
        )

    async def change_account_limit(self, tenant_id: TenantId, tokens: int | None) -> bool:
        tenant = self._s.tenants.get(tenant_id)
        if tenant is None or tenant.kind is TenantKind.DEMO:
            raise PlatformSubjectNotFoundError("KZP05")
        before = self._s.token_limits.get(tenant_id)
        default = self._s.platform_settings[1].account_token_limit
        self._raise(before or default, tokens or default)
        if before == tokens:
            return False
        if tokens is None:
            del self._s.token_limits[tenant_id]
        else:
            self._s.token_limits[tenant_id] = tokens
        _record(
            self._s,
            self._author,
            "account_limit_changed",
            subject=tenant_id,
            old=_text(before),
            new=_text(tokens),
        )
        return True

    async def create_courtesy_account(self, account: NewCourtesyAccount) -> None:
        if any(user.email == account.email.value for user in self._s.users.values()):
            raise EmailAlreadyRegisteredError("KZP06")
        self._s.tenants[account.tenant_id] = Tenant(
            id=account.tenant_id,
            name=None,
            kind=TenantKind.COURTESY,
            parent_tenant_id=None,
            created_at=_FIRST_CHANGE,
        )
        self._s.users[account.user_id] = User(
            id=account.user_id,
            tenant_id=account.tenant_id,
            email=account.email.value,
            password_hash=account.password_hash,
            email_verified_at=_FIRST_CHANGE,
            created_at=_FIRST_CHANGE,
        )
        _record(self._s, self._author, "courtesy_account_created", subject=account.tenant_id)

    async def allow_email(self, new_id: UUID, email: EmailAddress) -> UUID:
        for allowed in self._s.allowed_emails.values():
            if allowed.email == email.value:
                return allowed.id
        self._s.allowed_emails[new_id] = AllowedEmail(new_id, email.value, _FIRST_CHANGE)
        _record(self._s, self._author, "email_allowed", subject=new_id)
        return new_id

    async def disallow_email(self, email_id: UUID) -> None:
        if self._s.allowed_emails.pop(email_id, None) is None:
            raise PlatformSubjectNotFoundError("KZP05")
        _record(self._s, self._author, "email_disallowed", subject=email_id)


class MemoryPlatformQueries:
    def __init__(self, state: MemoryState) -> None:
        self._s = state

    async def accounts(
        self, month: datetime, *, search: str | None, after: PageKey | None, limit: int
    ) -> tuple[AccountUsage, ...]:
        found = []
        for tenant in self._s.tenants.values():
            if tenant.kind is TenantKind.DEMO:
                continue
            email = next(u.email for u in self._s.users.values() if u.tenant_id == tenant.id)
            if search is not None and search.lower() not in email:
                continue
            group = {
                tenant.id,
                *(t.id for t in self._s.tenants.values() if t.parent_tenant_id == tenant.id),
            }
            found.append(
                AccountUsage(
                    tenant_id=tenant.id,
                    email=email,
                    kind=tenant.kind,
                    created_at=tenant.created_at,
                    token_limit=self._s.token_limits.get(tenant.id),
                    usage=self._usage(month, group),
                )
            )
        return tuple(_after(found, after, lambda a: (a.created_at, a.tenant_id))[:limit])

    async def month_usage(self, month: datetime) -> Mapping[str, TokenCount]:
        return self._usage(month, set(self._s.tenants))

    async def account_counts(self) -> Mapping[TenantKind, int]:
        kinds = [t.kind for t in self._s.tenants.values() if t.kind is not TenantKind.DEMO]
        return {kind: kinds.count(kind) for kind in set(kinds)}

    async def changes(self, *, after: PageKey | None, limit: int) -> tuple[PlatformChange, ...]:
        changes = self._s.platform_changes.values()
        return tuple(_after(changes, after, lambda c: (c.occurred_at, c.id))[:limit])

    def _usage(self, month: datetime, tenants: set[TenantId]) -> dict[str, TokenCount]:
        usage: dict[str, TokenCount] = {}
        for row in self._s.ai_usage.values():
            if row.model is not None and row.tenant_id in tenants and row.entry.started_at >= month:
                usage[row.model] = usage.get(row.model, TokenCount()) + row.tokens
        return usage


def _after[T](rows: Iterable[T], after: PageKey | None, key: Any) -> list[T]:
    ordered = sorted(rows, key=key, reverse=True)
    return [row for row in ordered if after is None or key(row) < (after.at, after.id)]


class MemoryPlatform:
    def __init__(self, state: MemoryState) -> None:
        self._s = state

    async def settings(self) -> PlatformSettings:
        return self._s.platform_settings[1]

    async def registration_policy(self, email: EmailAddress) -> RegistrationPolicy:
        is_listed = any(e.email == email.value for e in self._s.allowed_emails.values())
        return RegistrationPolicy(
            is_open=self._s.platform_settings[1].registration_open,
            allowlist=frozenset({email} if is_listed else ()),
        )

    async def allowed_emails(self) -> tuple[AllowedEmail, ...]:
        return tuple(sorted(self._s.allowed_emails.values(), key=lambda e: e.email))

    async def record_newest_opus(self, model: str, released_at: datetime) -> None:
        self._s.platform_settings[1] = replace(
            self._s.platform_settings[1],
            newest_opus=model,
            newest_opus_released_at=released_at,
            models_checked_at=_FIRST_CHANGE,
        )

    async def get_admin_by_email(self, email: EmailAddress) -> PlatformAdmin | None:
        return next((a for a in self._s.platform_admins.values() if a.email == email.value), None)

    async def get_admin_for_update(self, admin_id: PlatformAdminId) -> PlatformAdmin | None:
        return self._s.platform_admins.get(admin_id)

    async def use_step(self, admin_id: PlatformAdminId, step: int) -> None:
        admin = self._s.platform_admins[admin_id]
        self._s.platform_admins[admin_id] = replace(admin, last_used_step=step)

    async def add_session(self, session: PlatformSession, token_hash: str) -> None:
        self._s.platform_sessions[token_hash] = session

    async def get_session(self, token_hash: str) -> tuple[PlatformSession, PlatformAdmin] | None:
        session = self._s.platform_sessions.get(token_hash)
        return None if session is None else (session, self._s.platform_admins[session.admin_id])

    async def touch_session(self, session: PlatformSession) -> None:
        for token_hash, stored in self._s.platform_sessions.items():
            if stored.id == session.id:
                self._s.platform_sessions[token_hash] = session
                return

    async def delete_session(self, token_hash: str) -> None:
        self._s.platform_sessions.pop(token_hash, None)

    async def purge_sessions(self, now: datetime) -> int:
        old = [h for h, session in self._s.platform_sessions.items() if session.expires_at <= now]
        for token_hash in old:
            del self._s.platform_sessions[token_hash]
        return len(old)

    def changes_by(self, author: SessionAuthor) -> MemoryPlatformChanges:
        admin = self._admin(author.session_hash)
        return MemoryPlatformChanges(self._s, admin, confirmed=author.confirmed)

    def queries_of(self, session_hash: str) -> MemoryPlatformQueries:
        self._admin(session_hash)
        return MemoryPlatformQueries(self._s)

    def _admin(self, session_hash: str) -> PlatformAdmin:
        session = self._s.platform_sessions.get(session_hash)
        if session is None:
            raise PlatformAccessError("KZP01")
        return self._s.platform_admins[session.admin_id]


class MemoryPlatformOperator:
    """``PlatformOperator`` y su ``PlatformChangesScope``: lo que hace el servidor (K28)."""

    def __init__(self, factory: MemoryUnitOfWorkFactory) -> None:
        self._factory = factory

    def __call__(self, author: PlatformAuthor) -> AbstractAsyncContextManager[PlatformChanges]:
        return self._scope(author)

    @asynccontextmanager
    async def _scope(self, author: PlatformAuthor) -> AsyncIterator[PlatformChanges]:
        assert isinstance(author, ServerAuthor)
        state = self._factory.state.copy()
        yield MemoryPlatformChanges(state, None, confirmed=True)
        self._factory.state = state

    async def find_admin(self, email: EmailAddress) -> PlatformAdminId | None:
        admin = await MemoryPlatform(self._factory.state).get_admin_by_email(email)
        return None if admin is None else admin.id

    async def create_admin(
        self, admin_id: PlatformAdminId, email: EmailAddress, credentials: AdminCredentials
    ) -> None:
        if await self.find_admin(email) is not None:
            raise PlatformAdminExistsError("KZP06")
        assert credentials.password_hash is not None
        self._factory.state.platform_admins[admin_id] = PlatformAdmin(
            id=admin_id,
            email=email.value,
            password_hash=credentials.password_hash,
            encrypted_secret=credentials.encrypted_secret,
            last_used_step=credentials.used_step,
        )
        _record(self._factory.state, None, "admin_created", subject=admin_id)

    async def renew_admin(self, admin_id: PlatformAdminId, credentials: AdminCredentials) -> None:
        state = self._factory.state
        admin = state.platform_admins[admin_id]
        state.platform_admins[admin_id] = replace(
            admin,
            password_hash=credentials.password_hash or admin.password_hash,
            encrypted_secret=credentials.encrypted_secret,
            last_used_step=credentials.used_step,
        )
        for token_hash, session in list(state.platform_sessions.items()):
            if session.admin_id == admin_id:
                del state.platform_sessions[token_hash]
        _record(state, None, "admin_second_factor_renewed", subject=admin_id)

    async def remove_second_factor(self, email: EmailAddress) -> UserId:
        state = self._factory.state
        user = next((u for u in state.users.values() if u.email == email.value), None)
        if user is None:
            raise UserNotFoundError("KZP05")
        factor = state.second_factors.get(user.id)
        if factor is None or not factor.is_active:
            raise SecondFactorStateError("KZP07")
        del state.second_factors[user.id]
        for challenge_id, (challenge, _) in list(state.login_challenges.items()):
            if challenge.user_id == user.id:
                del state.login_challenges[challenge_id]
        number = max(state.queued_emails, default=0) + 1
        state.queued_emails[number] = (AccountEmailKind.SECOND_FACTOR_REMOVED, user.id)
        _record(state, None, "second_factor_removed", subject=user.id)
        return user.id
