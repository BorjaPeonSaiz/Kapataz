"""Las tablas globales de la plataforma, con el rol de la app (ADR-031, migración 0036).

Aquí solo se leen los ajustes y se lleva la sesión del superadministrador: el
rol no puede escribir en ``platform_settings`` ni insertar en
``platform_admins``. Los cambios van por ``platform_changes``.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from sqlalchemy import TextClause, delete, func, select, text, update
from sqlalchemy.engine import CursorResult, Row
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.application.ports.platform import (
    AccountUsage,
    AllowedEmail,
    PageKey,
    PlatformChange,
    PlatformChanges,
    PlatformQueries,
)
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId, TenantKind
from kapataz.domain.accounts.registration_policy import RegistrationPolicy
from kapataz.domain.ai_usage.model import ModelPrices, TokenCount
from kapataz.domain.platform.admin import (
    PlatformAdmin,
    PlatformAdminId,
    PlatformSession,
    SessionAuthor,
)
from kapataz.domain.platform.errors import PlatformAccessError
from kapataz.domain.platform.settings import KnownModel, PlatformSettings
from kapataz.infrastructure.persistence.platform_changes import SqlPlatformChanges
from kapataz.infrastructure.persistence.sql_errors import sqlstate_of
from kapataz.infrastructure.persistence.tables import (
    PlatformAdminRow,
    PlatformAllowedEmailRow,
    PlatformSessionRow,
    PlatformSettingsRow,
)

_ACCOUNTS: Final = text(
    "SELECT tenant_id, email, kind, created_at, token_limit, usage "
    "FROM public.platform_accounts(:session, :month, :search, :before, :before_id, :limit)"
)
_MONTH_USAGE: Final = text(
    "SELECT model, input_tokens, output_tokens, cache_creation_input_tokens, "
    "cache_read_input_tokens FROM public.platform_month_usage(:session, :month)"
)
_ACCOUNT_COUNTS: Final = text("SELECT kind, accounts FROM public.platform_account_counts(:session)")
_CHANGES: Final = text(
    "SELECT id, occurred_at, action, admin_email, setting, subject_id, old_value, new_value "
    "FROM public.platform_changes(:session, :before, :before_id, :limit)"
)
_NEWEST_OPUS: Final = text("SELECT public.record_newest_opus(:model, :released_at)")
_SESSION_EXPIRED: Final = "KZP01"


class SqlPlatformRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def settings(self) -> PlatformSettings:
        row = (
            await self._session.execute(
                select(PlatformSettingsRow)
                .where(PlatformSettingsRow.id == 1)
                # Dos lecturas en la misma sesión ven el valor de cada momento.
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        return PlatformSettings(
            claude_model=row.claude_model,
            previous_claude_model=row.previous_claude_model,
            effort_chat=row.effort_chat,
            effort_classification=row.effort_classification,
            effort_extraction=row.effort_extraction,
            models=tuple(
                KnownModel(name, model_prices(model), is_allowed=bool(model["allowed"]))
                for name, model in sorted(row.allowed_models.items())
            ),
            newest_opus=row.newest_opus,
            newest_opus_released_at=row.newest_opus_released_at,
            models_checked_at=row.models_checked_at,
            account_token_limit=row.ai_account_token_limit,
            global_token_limit=row.ai_global_token_limit,
            grace_days=row.grace_days,
            read_only_days=row.read_only_days,
            registration_open=row.registration_open,
            support_email=row.support_email,
        )

    async def registration_policy(self, email: EmailAddress) -> RegistrationPolicy:
        is_open, is_allowed = (
            await self._session.execute(
                select(
                    PlatformSettingsRow.registration_open,
                    select(PlatformAllowedEmailRow.id)
                    .where(PlatformAllowedEmailRow.email == email.value)
                    .exists(),
                ).where(PlatformSettingsRow.id == 1)
            )
        ).one()
        return RegistrationPolicy(
            is_open=is_open, allowlist=frozenset({email} if is_allowed else ())
        )

    async def allowed_emails(self) -> tuple[AllowedEmail, ...]:
        rows = await self._session.scalars(
            select(PlatformAllowedEmailRow).order_by(PlatformAllowedEmailRow.email)
        )
        return tuple(AllowedEmail(row.id, row.email, row.created_at) for row in rows)

    async def record_newest_opus(self, model: str, released_at: datetime) -> None:
        await self._session.execute(_NEWEST_OPUS, {"model": model, "released_at": released_at})

    async def get_admin_by_email(self, email: EmailAddress) -> PlatformAdmin | None:
        row = await self._session.scalar(
            select(PlatformAdminRow).where(PlatformAdminRow.email == email.value)
        )
        return None if row is None else _to_admin(row)

    async def get_admin_for_update(self, admin_id: PlatformAdminId) -> PlatformAdmin | None:
        # FOR NO KEY UPDATE: basta el UPDATE de la columna del paso, que es la única suya.
        row = await self._session.scalar(
            select(PlatformAdminRow)
            .where(PlatformAdminRow.id == admin_id)
            .with_for_update(key_share=True)
        )
        return None if row is None else _to_admin(row)

    async def use_step(self, admin_id: PlatformAdminId, step: int) -> None:
        await self._session.execute(
            update(PlatformAdminRow)
            .where(PlatformAdminRow.id == admin_id)
            .values(second_factor_last_step=step)
        )

    async def add_session(self, session: PlatformSession, token_hash: str) -> None:
        # Sin las fechas: las pone la base de datos, con el mismo plazo.
        self._session.add(
            PlatformSessionRow(id=session.id, admin_id=session.admin_id, token_hash=token_hash)
        )
        await self._session.flush()

    async def get_session(self, token_hash: str) -> tuple[PlatformSession, PlatformAdmin] | None:
        found = (
            await self._session.execute(
                select(PlatformSessionRow, PlatformAdminRow)
                .join(PlatformAdminRow, PlatformAdminRow.id == PlatformSessionRow.admin_id)
                .where(PlatformSessionRow.token_hash == token_hash)
            )
        ).first()
        if found is None:
            return None
        session, admin = found
        return (
            PlatformSession(
                id=session.id,
                admin_id=PlatformAdminId(session.admin_id),
                created_at=session.created_at,
                last_seen_at=session.last_seen_at,
                expires_at=session.expires_at,
            ),
            _to_admin(admin),
        )

    async def touch_session(self, session: PlatformSession) -> None:
        await self._session.execute(
            update(PlatformSessionRow)
            .where(PlatformSessionRow.id == session.id)
            .values(
                last_seen_at=func.greatest(PlatformSessionRow.last_seen_at, session.last_seen_at)
            )
        )

    async def delete_session(self, token_hash: str) -> None:
        await self._session.execute(
            delete(PlatformSessionRow).where(PlatformSessionRow.token_hash == token_hash)
        )

    async def purge_sessions(self, now: datetime) -> int:
        # Sin índice: la tabla tiene unas pocas filas, las del superadministrador.
        result = await self._session.execute(
            delete(PlatformSessionRow).where(PlatformSessionRow.expires_at <= now)
        )
        return result.rowcount if isinstance(result, CursorResult) else 0

    def changes_by(self, author: SessionAuthor) -> PlatformChanges:
        return SqlPlatformChanges(self._session, author)

    def queries_of(self, session_hash: str) -> PlatformQueries:
        return SqlPlatformQueries(self._session, session_hash)


class SqlPlatformQueries:
    """Las consultas de la zona: funciones que piden la sesión y solo dan metadatos (RF-SA-05)."""

    def __init__(self, session: AsyncSession, session_hash: str) -> None:
        self._session = session
        self._session_hash = session_hash

    async def accounts(
        self, month: datetime, *, search: str | None, after: PageKey | None, limit: int
    ) -> tuple[AccountUsage, ...]:
        rows = await self._rows(
            _ACCOUNTS, month=month, search=search, limit=limit, **_page_parameters(after)
        )
        return tuple(
            AccountUsage(
                tenant_id=TenantId(row.tenant_id),
                email=row.email,
                kind=TenantKind(row.kind),
                created_at=row.created_at,
                token_limit=row.token_limit,
                usage={item["model"]: _tokens(item) for item in row.usage},
            )
            for row in rows
        )

    async def month_usage(self, month: datetime) -> Mapping[str, TokenCount]:
        rows = await self._rows(_MONTH_USAGE, month=month)
        return {row.model: _tokens(row._asdict()) for row in rows}

    async def account_counts(self) -> Mapping[TenantKind, int]:
        rows = await self._rows(_ACCOUNT_COUNTS)
        return {TenantKind(row.kind): row.accounts for row in rows}

    async def changes(self, *, after: PageKey | None, limit: int) -> tuple[PlatformChange, ...]:
        rows = await self._rows(_CHANGES, limit=limit, **_page_parameters(after))
        return tuple(PlatformChange(**row._asdict()) for row in rows)

    async def _rows(self, statement: TextClause, **parameters: object) -> list[Row[Any]]:
        try:
            result = await self._session.execute(
                statement, {"session": self._session_hash, **parameters}
            )
        except DBAPIError as error:
            if sqlstate_of(error) == _SESSION_EXPIRED:
                raise PlatformAccessError("La sesión de plataforma no vale.") from None
            raise
        return list(result.all())


def model_prices(stored: Mapping[str, object]) -> ModelPrices:
    """Los precios de ``allowed_models``, guardados como texto para no pasar por float."""
    return ModelPrices.parse(
        input=str(stored["input"]),
        output=str(stored["output"]),
        cache_creation=str(stored["cache_creation"]),
        cache_read=str(stored["cache_read"]),
    )


def _page_parameters(after: PageKey | None) -> dict[str, Any]:
    if after is None:
        return {"before": None, "before_id": None}
    return {"before": after.at, "before_id": after.id}


def _tokens(row: Mapping[Any, Any]) -> TokenCount:
    return TokenCount(
        input_tokens=int(row["input_tokens"]),
        output_tokens=int(row["output_tokens"]),
        cache_creation_input_tokens=int(row["cache_creation_input_tokens"]),
        cache_read_input_tokens=int(row["cache_read_input_tokens"]),
    )


def _to_admin(row: PlatformAdminRow) -> PlatformAdmin:
    return PlatformAdmin(
        id=PlatformAdminId(row.id),
        email=row.email,
        password_hash=row.password_hash,
        encrypted_secret=row.second_factor_secret,
        last_used_step=row.second_factor_last_step,
    )
