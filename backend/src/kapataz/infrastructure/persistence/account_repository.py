"""Repositorio de cuentas sobre PostgreSQL."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.application.errors import AccountInUseError
from kapataz.domain.accounts.ai_notice import AiNoticeAcceptance
from kapataz.domain.accounts.device import Device
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import (
    DemoSpaceUnavailableError,
    EmailAlreadyRegisteredError,
    TenantAlreadyExistsError,
)
from kapataz.domain.accounts.model import (
    AccountSpace,
    EmailVerification,
    PasswordReset,
    Session,
    SessionId,
    Tenant,
    TenantId,
    TenantKind,
    User,
    UserId,
)
from kapataz.domain.accounts.second_factor import LoginChallenge, SecondFactor
from kapataz.infrastructure.persistence.sql_errors import sqlstate_of
from kapataz.infrastructure.persistence.tables import (
    AccountFilePurgeRow,
    EmailVerificationRow,
    LoginChallengeRow,
    PasswordResetRow,
    SessionRow,
    TenantRow,
    UserRow,
)

_EMAIL_UNIQUE_CONSTRAINT = "uq_users_email"
# La clave primaria o el espacio de demostración único por cuenta (migración 0004).
_TENANT_UNIQUE_CONSTRAINTS = ("pk_tenants", "uq_tenants_parent_tenant_id")
# Migración 0038: esa cuenta no se puede borrar, o no existe (no se distingue).
_NOT_DELETABLE = "KZD01"
_DEADLOCK_DETECTED = "40P01"
_DELETE_ACCOUNT_DATA = text("SELECT public.delete_account_data(:tenant_id)")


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
                demo_loading_since=tenant.demo_loading_since,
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
            demo_loading_since=row.demo_loading_since,
        )

    async def finish_demo_load(self, tenant_id: TenantId, since: datetime) -> bool:
        finished = await self._session.scalar(
            update(TenantRow)
            .where(TenantRow.id == tenant_id, TenantRow.demo_loading_since == since)
            .values(demo_loading_since=None)
            .returning(TenantRow.id)
        )
        return finished is not None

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

    async def get_user(self, user_id: UserId) -> User | None:
        row = await self._session.scalar(select(UserRow).where(UserRow.id == user_id))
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

    async def get_second_factor(self, user_id: UserId) -> SecondFactor | None:
        found = await self._session.execute(
            select(
                UserRow.second_factor_secret,
                UserRow.second_factor_activated_at,
                UserRow.second_factor_last_step,
                UserRow.recovery_code_hashes,
            ).where(UserRow.id == user_id)
        )
        row = found.one_or_none()
        if row is None or row.second_factor_secret is None:
            return None
        return SecondFactor(
            encrypted_secret=row.second_factor_secret,
            activated_at=row.second_factor_activated_at,
            last_used_step=row.second_factor_last_step,
            recovery_code_hashes=tuple(row.recovery_code_hashes),
        )

    async def save_second_factor(self, user_id: UserId, factor: SecondFactor | None) -> None:
        await self._session.execute(
            update(UserRow)
            .where(UserRow.id == user_id)
            .values(
                second_factor_secret=None if factor is None else factor.encrypted_secret,
                second_factor_activated_at=None if factor is None else factor.activated_at,
                second_factor_last_step=None if factor is None else factor.last_used_step,
                recovery_code_hashes=[] if factor is None else list(factor.recovery_code_hashes),
            )
        )

    async def add_login_challenge(self, challenge: LoginChallenge, token_hash: str) -> None:
        self._session.add(
            LoginChallengeRow(
                id=challenge.id,
                user_id=challenge.user_id,
                token_hash=token_hash,
                expires_at=challenge.expires_at,
                failures=challenge.failures,
            )
        )
        await self._session.flush()

    async def get_login_challenge(self, token_hash: str) -> LoginChallenge | None:
        row = await self._session.scalar(
            select(LoginChallengeRow).where(LoginChallengeRow.token_hash == token_hash)
        )
        if row is None:
            return None
        return LoginChallenge(
            id=row.id,
            user_id=UserId(row.user_id),
            expires_at=row.expires_at,
            failures=row.failures,
        )

    async def set_login_challenge_failures(self, challenge_id: UUID, failures: int) -> None:
        await self._session.execute(
            update(LoginChallengeRow)
            .where(LoginChallengeRow.id == challenge_id)
            .values(failures=failures)
        )

    async def delete_login_challenge(self, challenge_id: UUID) -> None:
        await self._session.execute(
            delete(LoginChallengeRow).where(LoginChallengeRow.id == challenge_id)
        )

    async def delete_login_challenges(self, user_id: UserId) -> None:
        # ix_login_challenges_user_id.
        await self._session.execute(
            delete(LoginChallengeRow).where(LoginChallengeRow.user_id == user_id)
        )

    async def add_email_verification(self, verification: EmailVerification) -> None:
        self._session.add(
            EmailVerificationRow(
                id=verification.id,
                email=verification.email,
                token_hash=None,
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

    async def get_email_verification_for_update(self, request_id: UUID) -> EmailVerification | None:
        row = await self._session.scalar(
            select(EmailVerificationRow)
            .where(EmailVerificationRow.id == request_id)
            .with_for_update()
        )
        return None if row is None else _to_email_verification(row)

    async def issue_email_verification(
        self, request_id: UUID, token_hash: str, expires_at: datetime
    ) -> None:
        await self._session.execute(
            update(EmailVerificationRow)
            .where(EmailVerificationRow.id == request_id)
            .values(token_hash=token_hash, expires_at=expires_at)
        )

    async def lock_pending_email_verifications(self, email: EmailAddress) -> frozenset[UUID]:
        # ix_email_verifications_pending_email.
        rows = await self._session.scalars(
            select(EmailVerificationRow.id)
            .where(
                EmailVerificationRow.email == email.value, EmailVerificationRow.used_at.is_(None)
            )
            .order_by(EmailVerificationRow.id)
            .with_for_update()
        )
        return frozenset(rows)

    async def close_email_verifications(self, email: EmailAddress, at: datetime) -> None:
        # Cerrada, caduca en ese momento: la limpieza solo mira ``expires_at``.
        await self._session.execute(
            update(EmailVerificationRow)
            .where(
                EmailVerificationRow.email == email.value, EmailVerificationRow.used_at.is_(None)
            )
            .values(used_at=at, expires_at=at, password_hash=None)
        )

    async def add_password_reset(self, reset: PasswordReset) -> None:
        self._session.add(
            PasswordResetRow(
                id=reset.id,
                user_id=reset.user_id,
                token_hash=None,
                expires_at=reset.expires_at,
                used_at=reset.used_at,
            )
        )
        await self._session.flush()

    async def get_password_reset(self, token_hash: str) -> PasswordReset | None:
        row = await self._session.scalar(
            select(PasswordResetRow).where(PasswordResetRow.token_hash == token_hash)
        )
        return None if row is None else _to_password_reset(row)

    async def get_password_reset_for_update(self, request_id: UUID) -> PasswordReset | None:
        row = await self._session.scalar(
            select(PasswordResetRow).where(PasswordResetRow.id == request_id).with_for_update()
        )
        return None if row is None else _to_password_reset(row)

    async def issue_password_reset(
        self, request_id: UUID, token_hash: str, expires_at: datetime
    ) -> None:
        await self._session.execute(
            update(PasswordResetRow)
            .where(PasswordResetRow.id == request_id)
            .values(token_hash=token_hash, expires_at=expires_at)
        )

    async def close_password_resets(self, user_id: UserId, at: datetime) -> None:
        # ix_password_resets_user_id. Cerrada, caduca en ese momento, como las de registro.
        await self._session.execute(
            update(PasswordResetRow)
            .where(PasswordResetRow.user_id == user_id, PasswordResetRow.used_at.is_(None))
            .values(used_at=at, expires_at=at)
        )

    async def purge_access_requests(self, before: datetime) -> int:
        # Cada una, por su índice de ``expires_at``.
        purged = 0
        for table in (EmailVerificationRow, PasswordResetRow, LoginChallengeRow):
            deleted = await self._session.scalars(
                delete(table).where(table.expires_at < before).returning(table.id)
            )
            purged += len(deleted.all())
        return purged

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
                browser=session.device.browser,
                system=session.device.system,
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

    async def revoke_all_sessions(
        self, user_id: UserId, at: datetime, *, keep: SessionId | None = None
    ) -> None:
        # ix_sessions_user_id.
        revoked = update(SessionRow).where(
            SessionRow.user_id == user_id, SessionRow.revoked_at.is_(None)
        )
        if keep is not None:
            revoked = revoked.where(SessionRow.id != keep)
        await self._session.execute(revoked.values(revoked_at=at))

    async def active_sessions(self, user_id: UserId, now: datetime) -> tuple[Session, ...]:
        # ix_sessions_user_id.
        rows = await self._session.scalars(
            select(SessionRow)
            .where(
                SessionRow.user_id == user_id,
                SessionRow.revoked_at.is_(None),
                SessionRow.expires_at > now,
            )
            .order_by(SessionRow.last_seen_at.desc(), SessionRow.id)
        )
        return tuple(_to_session(row) for row in rows)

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

    async def delete_account_data(self, tenant_id: TenantId) -> None:
        try:
            await self._session.execute(_DELETE_ACCOUNT_DATA, {"tenant_id": tenant_id})
        except DBAPIError as error:
            sqlstate = sqlstate_of(error)
            if sqlstate == _DEADLOCK_DETECTED:
                # Quien escribía tenía su fila y espera a la de la cuenta, que tiene esta.
                msg = "Otra escritura en la cuenta se ha cruzado con su borrado."
                raise AccountInUseError(msg) from None
            if sqlstate != _NOT_DELETABLE:
                raise
            # Otra petición la ha vaciado mientras esta esperaba.
            msg = "La cuenta no tiene datos de ejemplo."
            raise DemoSpaceUnavailableError(msg) from None

    async def pending_file_purges(self) -> tuple[TenantId, ...]:
        rows = await self._session.scalars(
            select(AccountFilePurgeRow.tenant_id).order_by(
                AccountFilePurgeRow.requested_at, AccountFilePurgeRow.tenant_id
            )
        )
        return tuple(TenantId(tenant_id) for tenant_id in rows)

    async def has_pending_file_purge(self, tenant_id: TenantId) -> bool:
        found = await self._session.scalar(
            select(AccountFilePurgeRow.tenant_id).where(AccountFilePurgeRow.tenant_id == tenant_id)
        )
        return found is not None

    async def finish_file_purge(self, tenant_id: TenantId) -> bool:
        removed = await self._session.scalar(
            delete(AccountFilePurgeRow)
            .where(AccountFilePurgeRow.tenant_id == tenant_id)
            .returning(AccountFilePurgeRow.tenant_id)
        )
        return removed is not None


def _to_email_verification(row: EmailVerificationRow) -> EmailVerification:
    return EmailVerification(
        id=row.id,
        email=row.email,
        expires_at=row.expires_at,
        used_at=row.used_at,
        password_hash=row.password_hash,
    )


def _to_password_reset(row: PasswordResetRow) -> PasswordReset:
    return PasswordReset(
        id=row.id,
        user_id=None if row.user_id is None else UserId(row.user_id),
        expires_at=row.expires_at,
        used_at=row.used_at,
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
        device=Device(browser=row.browser, system=row.system),
    )
