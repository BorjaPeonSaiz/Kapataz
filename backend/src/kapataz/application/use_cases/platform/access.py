"""Entrar en la zona, comprobar su sesión y confirmar un cambio (RF-SA-01, K8, K22, ADR-031)."""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.platform import PlatformChanges
from kapataz.application.ports.second_factor import SecondFactorCodes
from kapataz.application.ports.security import PasswordHasher
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import InvalidEmailError
from kapataz.domain.accounts.second_factor import is_totp_code, normalize_code
from kapataz.domain.accounts.tokens import hash_token, new_secret_token
from kapataz.domain.clock import Clock
from kapataz.domain.platform.admin import (
    PlatformAdmin,
    PlatformAdminId,
    PlatformAuthor,
    PlatformSession,
    SessionAuthor,
)
from kapataz.domain.platform.errors import (
    PlatformAccessError,
    PlatformCodeRejectedError,
    WrongPlatformCodeError,
)


@dataclass(frozen=True, slots=True)
class IssuedPlatformSession:
    token: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class AuthenticatedAdmin:
    id: PlatformAdminId
    email: str = field(repr=False)
    expires_at: datetime
    author: SessionAuthor


def usable_step(
    codes: SecondFactorCodes, admin: PlatformAdmin, raw_code: str, now: datetime
) -> int | None:
    """El paso del código, si vale y no se ha usado ya. Aquí no hay códigos de recuperación."""
    code = normalize_code(raw_code)
    if not is_totp_code(code):
        return None
    step = codes.matching_step(codes.decrypt(admin.encrypted_secret, admin.id), code, now)
    return step if admin.can_use(step) else None


async def _code_failed(uow: UnitOfWork, throttle: AuthThrottle, admin: PlatformAdmin) -> None:
    """Un código fallado por quien sabe la contraseña. Cada cinco, un aviso (S10-39)."""
    if await throttle.platform_code_failed(uow, admin.email):
        await uow.account_emails.enqueue(AccountEmailKind.PLATFORM_CODE_FAILED, admin.id)
    await uow.commit()


class OpenPlatformSession:
    """Email, contraseña y código en un solo paso. El fallo nunca dice cuál estaba mal."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        hasher: PasswordHasher,
        throttle: AuthThrottle,
        codes: SecondFactorCodes,
        clock: Clock,
    ) -> None:
        self._uow_factory = uow_factory
        self._hasher = hasher
        self._throttle = throttle
        self._codes = codes
        self._clock = clock
        self._dummy_hash: str | None = None

    async def execute(
        self, raw_email: str, password: str, code: str, *, ip: str
    ) -> IssuedPlatformSession:
        admin = await self._find(raw_email)
        async with self._throttle.platform_attempt(raw_email, ip) as attempt:
            # Sin superadministrador se calcula lo mismo, para igualar el tiempo.
            password_hash = await self._any_hash() if admin is None else admin.password_hash
            matches = await self._hasher.verify(password_hash, password)

        now = self._clock.now()
        async with self._uow_factory() as uow:
            current = None if admin is None else await uow.platform.get_admin_for_update(admin.id)
            step = (
                usable_step(self._codes, current, code, now)
                if current is not None and matches
                else None
            )
            if (
                admin is None
                or current is None
                or not matches
                or current.password_hash != admin.password_hash
            ):
                await self._throttle.platform_password_failed(uow, raw_email)
                await uow.commit()
                raise PlatformAccessError("No se ha podido entrar.")
            if step is None:
                await _code_failed(uow, self._throttle, current)
                raise PlatformCodeRejectedError("No se ha podido entrar.")
            await uow.platform.use_step(current.id, step)
            await self._throttle.succeed(uow, attempt)
            await uow.platform.purge_sessions(now)
            token = new_secret_token()
            session = PlatformSession.open(uuid4(), current.id, now)
            await uow.platform.add_session(session, hash_token(token))
            await uow.commit()
        return IssuedPlatformSession(token, session.expires_at)

    async def _find(self, raw_email: str) -> PlatformAdmin | None:
        try:
            email = EmailAddress.parse(raw_email)
        except InvalidEmailError:
            return None
        async with self._uow_factory() as uow:
            return await uow.platform.get_admin_by_email(email)

    async def _any_hash(self) -> str:
        if self._dummy_hash is None:
            self._dummy_hash = await self._hasher.hash(new_secret_token())
        return self._dummy_hash


class AuthenticatePlatformSession:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, token: str | None) -> AuthenticatedAdmin:
        if not token:
            raise PlatformAccessError("No hay sesión de plataforma.")
        now, token_hash = self._clock.now(), hash_token(token)
        async with self._uow_factory() as uow:
            found = await uow.platform.get_session(token_hash)
            if found is None or not found[0].is_usable(now):
                raise PlatformAccessError("La sesión de plataforma no vale.")
            session, admin = found
            touched = session.touched(now)
            if touched is not None:
                await uow.platform.touch_session(touched)
                await uow.commit()
        return AuthenticatedAdmin(
            admin.id, admin.email, session.expires_at, SessionAuthor(token_hash)
        )


class ClosePlatformSession:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, admin: AuthenticatedAdmin) -> None:
        async with self._uow_factory() as uow:
            await uow.platform.delete_session(admin.author.session_hash)
            await uow.commit()


class ConfirmPlatformCode:
    """El código que piden otra vez los cambios delicados (K22). Queda gastado."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        throttle: AuthThrottle,
        codes: SecondFactorCodes,
        clock: Clock,
    ) -> None:
        self._uow_factory = uow_factory
        self._throttle = throttle
        self._codes = codes
        self._clock = clock

    async def execute(self, admin: AuthenticatedAdmin, raw_code: str | None) -> None:
        if not (raw_code or "").strip():
            # Nadie ha probado ningún código: ni cuenta ni avisa.
            raise WrongPlatformCodeError("Falta el código.")
        attempt = await self._throttle.platform_code_attempt(admin.email)
        async with self._uow_factory() as uow:
            current = await uow.platform.get_admin_for_update(admin.id)
            if current is None:
                raise PlatformAccessError("La sesión de plataforma no vale.")
            step = usable_step(self._codes, current, raw_code or "", self._clock.now())
            if step is None:
                await _code_failed(uow, self._throttle, current)
                raise WrongPlatformCodeError("El código no vale.")
            await uow.platform.use_step(current.id, step)
            await self._throttle.succeed(uow, attempt)
            await uow.commit()


class SessionChanges:
    """``PlatformChangesScope`` de la zona: el rol de la app, con el autor de la sesión."""

    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    def __call__(self, author: PlatformAuthor) -> AbstractAsyncContextManager[PlatformChanges]:
        return self._scope(author)

    @asynccontextmanager
    async def _scope(self, author: PlatformAuthor) -> AsyncIterator[PlatformChanges]:
        if not isinstance(author, SessionAuthor):
            # El rol de la app tampoco podría: la base de datos no le deja.
            raise PlatformAccessError("Desde la app solo cambia una sesión de plataforma.")
        uow: UnitOfWork
        async with self._uow_factory() as uow:
            yield uow.platform.changes_by(author)
            await uow.commit()
