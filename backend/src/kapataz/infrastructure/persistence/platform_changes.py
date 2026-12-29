"""Los cambios de la plataforma, por las funciones de la 0036 y la 0037 (ADR-031, K8, K28).

Cada función valida, cambia y escribe ``platform_audit_events``. Hay dos juegos:
``platform_…`` para la app, que pide el resumen del token de la sesión, y
``operator_…`` para ``kapataz_operator``, que lo apunta como hecho por el
servidor. Aquí solo se elige cuál y se traducen sus errores.
"""

from collections.abc import AsyncIterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any, Final
from uuid import UUID

from sqlalchemy import TextClause, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from kapataz.application.ports.platform import (
    AdminCredentials,
    NewCourtesyAccount,
    PlatformChanges,
)
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import (
    EmailAlreadyRegisteredError,
    SecondFactorStateError,
    UserNotFoundError,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.ai_usage.model import ModelPrices
from kapataz.domain.errors import DomainError
from kapataz.domain.platform.admin import (
    PlatformAdminId,
    PlatformAuthor,
    ServerAuthor,
    SessionAuthor,
)
from kapataz.domain.platform.errors import (
    InvalidPlatformSettingError,
    ModelNotAllowedError,
    NoPreviousModelError,
    PlatformAccessError,
    PlatformAdminExistsError,
    PlatformCodeRequiredError,
    PlatformSubjectNotFoundError,
)
from kapataz.domain.platform.settings import PlatformSetting
from kapataz.infrastructure.persistence.sql_errors import sqlstate_of

# Consultas literales: ningún trozo del SQL se construye en tiempo de ejecución.
_BY_SESSION: Final[Mapping[str, TextClause]] = {
    "change_setting": text(
        "SELECT public.platform_change_setting(:session, :setting, :value, :confirmed)"
    ),
    "activate_model": text(
        "SELECT public.platform_activate_model("
        ":session, :model, :input, :output, :cache_creation, :cache_read)"
    ),
    "revert_model": text("SELECT public.platform_revert_model(:session)"),
    "change_account_limit": text(
        "SELECT public.platform_change_account_limit(:session, :tenant, :limit, :confirmed)"
    ),
    "create_courtesy_account": text(
        "SELECT public.platform_create_courtesy_account("
        ":session, :tenant, :user, :email, :password_hash)"
    ),
    "allow_email": text("SELECT public.platform_allow_email(:session, :id, :email)"),
    "disallow_email": text("SELECT public.platform_disallow_email(:session, :id)"),
}
_BY_SERVER: Final[Mapping[str, TextClause]] = {
    "change_setting": text("SELECT public.operator_change_setting(:setting, :value)"),
    "activate_model": text(
        "SELECT public.operator_activate_model("
        ":model, :input, :output, :cache_creation, :cache_read)"
    ),
    "revert_model": text("SELECT public.operator_revert_model()"),
    "change_account_limit": text("SELECT public.operator_change_account_limit(:tenant, :limit)"),
    "create_courtesy_account": text(
        "SELECT public.operator_create_courtesy_account(:tenant, :user, :email, :password_hash)"
    ),
    "allow_email": text("SELECT public.operator_allow_email(:id, :email)"),
    "disallow_email": text("SELECT public.operator_disallow_email(:id)"),
}
_FIND_ADMIN: Final = text("SELECT public.operator_find_admin(:email)")
_CREATE_ADMIN: Final = text(
    "SELECT public.operator_create_admin(:id, :email, :password_hash, :secret, :step)"
)
_RENEW_ADMIN: Final = text(
    "SELECT public.operator_renew_admin(:id, :password_hash, :secret, :step)"
)
_REMOVE_SECOND_FACTOR: Final = text("SELECT public.operator_remove_second_factor(:email)")

_ERRORS: Final[Mapping[str, tuple[type[DomainError], str]]] = {
    "KZP01": (PlatformAccessError, "La sesión de plataforma no vale."),
    "KZP02": (ModelNotAllowedError, "Ese modelo no está permitido: actívalo con sus precios."),
    "KZP03": (NoPreviousModelError, "No hay un modelo anterior al que volver."),
    "KZP04": (InvalidPlatformSettingError, "Ese valor no es válido."),
    "KZP05": (PlatformSubjectNotFoundError, "No existe."),
    "KZP06": (EmailAlreadyRegisteredError, "Ese email ya tiene cuenta."),
    "KZP07": (SecondFactorStateError, "Esa cuenta no tiene segundo factor."),
    "KZP08": (PlatformCodeRequiredError, "Subir un límite de IA pide el código."),
}
_NO_ACCOUNT: Final = {"KZP05": (UserNotFoundError, "No hay ninguna cuenta con ese email.")}
_ADMIN_EXISTS: Final = {
    "KZP06": (PlatformAdminExistsError, "Ya hay un superadministrador con ese email.")
}


async def call(
    session: AsyncSession,
    statement: TextClause,
    parameters: Mapping[str, Any],
    errors: Mapping[str, tuple[type[DomainError], str]] | None = None,
) -> object:
    """El valor que da la función, o el error del dominio de su regla (``KZP…``)."""
    try:
        return await session.scalar(statement, parameters)
    except DBAPIError as error:
        rule = {**_ERRORS, **(errors or {})}.get(sqlstate_of(error) or "")
        if rule is None:
            raise
        raise rule[0](rule[1]) from None


class SqlPlatformChanges:
    """``PlatformChanges`` en la transacción de ``session``. Los del servidor, la base de datos
    solo se los permite a ``kapataz_operator``."""

    def __init__(self, session: AsyncSession, author: PlatformAuthor) -> None:
        self._session = session
        self._statements: Mapping[str, TextClause] = _BY_SERVER
        self._author: dict[str, object] = {}
        if isinstance(author, SessionAuthor):
            self._statements = _BY_SESSION
            self._author = {"session": author.session_hash, "confirmed": author.confirmed}

    async def change_setting(self, setting: PlatformSetting, value: str | None) -> bool:
        return bool(await self._call("change_setting", setting=setting.value, value=value))

    async def activate_model(self, name: str, prices: ModelPrices) -> None:
        await self._call(
            "activate_model",
            model=name,
            input=format(prices.input, "f"),
            output=format(prices.output, "f"),
            cache_creation=format(prices.cache_creation, "f"),
            cache_read=format(prices.cache_read, "f"),
        )

    async def revert_model(self) -> None:
        await self._call("revert_model")

    async def change_account_limit(self, tenant_id: TenantId, tokens: int | None) -> bool:
        return bool(await self._call("change_account_limit", tenant=tenant_id, limit=tokens))

    async def create_courtesy_account(self, account: NewCourtesyAccount) -> None:
        await self._call(
            "create_courtesy_account",
            tenant=account.tenant_id,
            user=account.user_id,
            email=account.email.value,
            password_hash=account.password_hash,
        )

    async def allow_email(self, new_id: UUID, email: EmailAddress) -> UUID:
        return UUID(str(await self._call("allow_email", id=new_id, email=email.value)))

    async def disallow_email(self, email_id: UUID) -> None:
        await self._call("disallow_email", id=email_id)

    async def _call(self, name: str, **parameters: object) -> object:
        return await call(self._session, self._statements[name], {**self._author, **parameters})


class SqlPlatformOperator:
    """``PlatformOperator`` y ``PlatformChangesScope`` del servidor (K28).

    ``engine`` se conecta como ``kapataz_operator``: con otro rol, PostgreSQL no
    deja ejecutar ninguna de sus funciones.
    """

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    def __call__(self, author: PlatformAuthor) -> AbstractAsyncContextManager[PlatformChanges]:
        return self._scope(author)

    @asynccontextmanager
    async def _scope(self, author: PlatformAuthor) -> AsyncIterator[PlatformChanges]:
        if not isinstance(author, ServerAuthor):
            raise PlatformAccessError("El servidor solo cambia en su nombre.")
        async with AsyncSession(self._engine) as session, session.begin():
            yield SqlPlatformChanges(session, author)

    async def find_admin(self, email: EmailAddress) -> PlatformAdminId | None:
        found = await self._run(_FIND_ADMIN, {"email": email.value})
        return None if found is None else PlatformAdminId(UUID(str(found)))

    async def create_admin(
        self, admin_id: PlatformAdminId, email: EmailAddress, credentials: AdminCredentials
    ) -> None:
        parameters = {"id": admin_id, "email": email.value, **_columns(credentials)}
        await self._run(_CREATE_ADMIN, parameters, _ADMIN_EXISTS)

    async def renew_admin(self, admin_id: PlatformAdminId, credentials: AdminCredentials) -> None:
        await self._run(_RENEW_ADMIN, {"id": admin_id, **_columns(credentials)})

    async def remove_second_factor(self, email: EmailAddress) -> UserId:
        removed = await self._run(_REMOVE_SECOND_FACTOR, {"email": email.value}, _NO_ACCOUNT)
        return UserId(UUID(str(removed)))

    async def _run(
        self,
        statement: TextClause,
        parameters: Mapping[str, Any],
        errors: Mapping[str, tuple[type[DomainError], str]] | None = None,
    ) -> object:
        async with AsyncSession(self._engine) as session, session.begin():
            return await call(session, statement, parameters, errors)


def _columns(credentials: AdminCredentials) -> dict[str, Any]:
    return {
        "password_hash": credentials.password_hash,
        "secret": credentials.encrypted_secret,
        "step": credentials.used_step,
    }
