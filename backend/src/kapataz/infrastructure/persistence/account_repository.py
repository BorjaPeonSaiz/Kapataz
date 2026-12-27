"""Repositorio de cuentas sobre PostgreSQL."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.domain.accounts.ai_notice import AiNoticeAcceptance
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import EmailAlreadyRegisteredError, TenantAlreadyExistsError
from kapataz.domain.accounts.model import (
    AccountSpace,
    EmailVerification,
    Session,
    SessionId,
    Tenant,
    TenantId,
    TenantKind,
    User,
    UserId,
)
from kapataz.infrastructure.persistence.tables import (
    EmailVerificationRow,
    SessionRow,
    TenantRow,
    UserRow,
)

_EMAIL_UNIQUE_CONSTRAINT = "uq_users_email"
# La clave primaria o el espacio de demostración único por cuenta (migración 0004).
_TENANT_UNIQUE_CONSTRAINTS = ("pk_tenants", "uq_tenants_parent_tenant_id")


class SqlAccountRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_tenant(self, tenant: Tenant) -> None:
        self._session.add(
            TenantRow(
                id=tenant.id,
                name=tenant.name,
                kind=tenant.kind.value,
                parent_tenant_id=tenant.parent_tenant_id,
                created_at=tenant.created_at,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as error:
            if any(name in str(error.orig) for name in _TENANT_UNIQUE_CONSTRAINTS):
                msg = "Ya hay una cuenta con ese id o un espacio de demostración de esa cuenta."
                raise TenantAlreadyExistsError(msg) from None
            raise

    async def get_tenant(self, tenant_id: TenantId) -> Tenant | None:
        # RLS ya filtra por la cuenta fijada; el WHERE elige la fila.
        row = await self._session.scalar(select(TenantRow).where(TenantRow.id == tenant_id))
        if row is None:
            return None
        return Tenant(
            id=TenantId(row.id),
            name=row.name,
            kind=TenantKind(row.kind),
            parent_tenant_id=(
                None if row.parent_tenant_id is None else TenantId(row.parent_tenant_id)
            ),
            created_at=row.created_at,
        )

    async def add_user(self, user: User) -> None:
        self._session.add(
            UserRow(
                id=user.id,
                tenant_id=user.tenant_id,
                email=user.email,
                password_hash=user.password_hash,
                email_verified_at=user.email_verified_at,
                created_at=user.created_at,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as error:
            if _EMAIL_UNIQUE_CONSTRAINT in str(error.orig):
                msg = "Email ya registrado."
                raise EmailAlreadyRegisteredError(msg) from None
            raise

    async def get_user_by_email(self, email: EmailAddress) -> User | None:
        row = await self._session.scalar(select(UserRow).where(UserRow.email == email.value))
        return None if row is None else _to_user(row)

    async def get_user_for_update(self, user_id: UserId) -> User | None:
        row = await self._session.scalar(
            select(UserRow).where(UserRow.id == user_id).with_for_update()
        )
        return None if row is None else _to_user(row)

    async def set_password_hash(self, user_id: UserId, password_hash: str) -> None:
        await self._session.execute(
            update(UserRow).where(UserRow.id == user_id).values(password_hash=password_hash)
        )

    async def mark_email_verified(self, user_id: UserId, at: datetime) -> None:
        await self._session.execute(
            update(UserRow)
            .where(UserRow.id == user_id)
            .values(email_verified_at=func.coalesce(UserRow.email_verified_at, at))
        )

    async def accept_ai_notice(self, user_id: UserId, acceptance: AiNoticeAcceptance) -> None:
        await self._session.execute(
            update(UserRow)
            .where(
                UserRow.id == user_id,
                UserRow.ai_notice_version.is_distinct_from(acceptance.version),
            )
            .values(
                ai_notice_version=acceptance.version,
                ai_notice_accepted_at=acceptance.accepted_at,
            )
        )

    async def add_email_verification(
        self, verification: EmailVerification, token_hash: str
    ) -> None:
        self._session.add(
            EmailVerificationRow(
                id=verification.id,
                user_id=verification.user_id,
                token_hash=token_hash,
                expires_at=verification.expires_at,
                used_at=verification.used_at,
                password_hash=verification.password_hash,
            )
        )
        await self._session.flush()

    async def get_email_verification(self, token_hash: str) -> EmailVerification | None:
        row = await self._session.scalar(
            select(EmailVerificationRow).where(EmailVerificationRow.token_hash == token_hash)
        )
        return None if row is None else _to_email_verification(row)

    async def get_email_verification_for_update(self, token_hash: str) -> EmailVerification | None:
        row = await self._session.scalar(
            select(EmailVerificationRow)
            .where(EmailVerificationRow.token_hash == token_hash)
            .with_for_update()
        )
        return None if row is None else _to_email_verification(row)

    async def mark_email_verification_used(self, verification_id: UUID, at: datetime) -> None:
        await self._session.execute(
            update(EmailVerificationRow)
            .where(EmailVerificationRow.id == verification_id)
            .values(used_at=at, password_hash=None)
        )

    async def discard_pending_email_verifications(self, user_id: UserId, at: datetime) -> None:
        # ix_email_verifications_user_id.
        await self._session.execute(
            update(EmailVerificationRow)
            .where(
                EmailVerificationRow.user_id == user_id,
                EmailVerificationRow.used_at.is_(None),
            )
            .values(used_at=at, password_hash=None)
        )

    async def add_session(self, session: Session, token_hash: str) -> None:
        self._session.add(
            SessionRow(
                id=session.id,
                user_id=session.user_id,
                token_hash=token_hash,
                created_at=session.created_at,
                last_seen_at=session.last_seen_at,
                expires_at=session.expires_at,
                revoked_at=session.revoked_at,
                in_demo=session.space is AccountSpace.DEMO,
            )
        )
        await self._session.flush()

    async def get_session_with_user(self, token_hash: str) -> tuple[Session, User] | None:
        result = await self._session.execute(
            select(SessionRow, UserRow)
            .join(UserRow, UserRow.id == SessionRow.user_id)
            .where(SessionRow.token_hash == token_hash)
        )
        found = result.first()
        if found is None:
            return None
        session_row, user_row = found
        return _to_session(session_row), _to_user(user_row)

    async def touch_session(self, session_id: SessionId, at: datetime) -> None:
        await self._session.execute(
            update(SessionRow).where(SessionRow.id == session_id).values(last_seen_at=at)
        )

    async def set_session_space(self, session_id: SessionId, space: AccountSpace) -> None:
        await self._session.execute(
            update(SessionRow)
            .where(SessionRow.id == session_id)
            .values(in_demo=space is AccountSpace.DEMO)
        )

    async def revoke_session(self, session_id: SessionId, at: datetime) -> None:
        await self._session.execute(
            update(SessionRow)
            .where(SessionRow.id == session_id, SessionRow.revoked_at.is_(None))
            .values(revoked_at=at)
        )

    async def revoke_all_sessions(self, user_id: UserId, at: datetime) -> None:
        # ix_sessions_user_id.
        await self._session.execute(
            update(SessionRow)
            .where(SessionRow.user_id == user_id, SessionRow.revoked_at.is_(None))
            .values(revoked_at=at)
        )

    async def first_user_id(self, tenant_id: TenantId) -> UserId | None:
        # ix_users_tenant_id; users no tiene RLS (tabla global, ADR-024).
        user_id = await self._session.scalar(
            select(UserRow.id)
            .where(UserRow.tenant_id == tenant_id)
            .order_by(UserRow.created_at, UserRow.id)
            .limit(1)
        )
        return None if user_id is None else UserId(user_id)

    async def tenant_ids_with_users(self) -> tuple[TenantId, ...]:
        # ix_users_tenant_id; users no tiene RLS (tabla global, ADR-024).
        rows = await self._session.scalars(
            select(UserRow.tenant_id).distinct().order_by(UserRow.tenant_id)
        )
        return tuple(TenantId(tenant_id) for tenant_id in rows)


def _to_email_verification(row: EmailVerificationRow) -> EmailVerification:
    return EmailVerification(
        id=row.id,
        user_id=UserId(row.user_id),
        expires_at=row.expires_at,
        used_at=row.used_at,
        password_hash=row.password_hash,
    )


def _to_ai_notice(row: UserRow) -> AiNoticeAcceptance | None:
    # Las dos columnas van juntas (CHECK de la migración 0033).
    if row.ai_notice_version is None or row.ai_notice_accepted_at is None:
        return None
    return AiNoticeAcceptance(row.ai_notice_version, row.ai_notice_accepted_at)


def _to_user(row: UserRow) -> User:
    return User(
        id=UserId(row.id),
        tenant_id=TenantId(row.tenant_id),
        email=row.email,
        password_hash=row.password_hash,
        email_verified_at=row.email_verified_at,
        created_at=row.created_at,
        ai_notice=_to_ai_notice(row),
    )


def _to_session(row: SessionRow) -> Session:
    return Session(
        id=SessionId(row.id),
        user_id=UserId(row.user_id),
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        space=AccountSpace.DEMO if row.in_demo else AccountSpace.OWN,
    )
