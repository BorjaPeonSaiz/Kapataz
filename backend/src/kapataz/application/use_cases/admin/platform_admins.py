"""Alta y recuperación del superadministrador, solo en el servidor (RF-SA-01, ADR-031).

En dos pasos: primero se enseña el secreto y después se comprueba un código de
la app. Hasta entonces no se guarda nada: no hay superadministradores a medias.
"""

from dataclasses import dataclass, field
from uuid import uuid4

from kapataz.application.ports.platform import AdminCredentials, PlatformOperator
from kapataz.application.ports.second_factor import SecondFactorCodes
from kapataz.application.ports.security import PasswordHasher
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.password_policy import check_password_policy
from kapataz.domain.accounts.second_factor import is_totp_code, normalize_code
from kapataz.domain.clock import Clock
from kapataz.domain.platform.admin import PlatformAdminId
from kapataz.domain.platform.errors import (
    PlatformAdminExistsError,
    PlatformSubjectNotFoundError,
    WrongPlatformCodeError,
)


@dataclass(frozen=True, slots=True)
class AdminSetup:
    """Lo que falta por comprobar. El secreto solo está en memoria."""

    admin_id: PlatformAdminId
    email: EmailAddress
    is_new: bool
    password_hash: str | None = field(repr=False)
    secret: str = field(repr=False)
    app_uri: str = field(repr=False)


class SetUpPlatformAdmin:
    def __init__(
        self,
        operator: PlatformOperator,
        hasher: PasswordHasher,
        codes: SecondFactorCodes,
        clock: Clock,
    ) -> None:
        self._operator = operator
        self._hasher = hasher
        self._codes = codes
        self._clock = clock

    async def prepare_new(self, raw_email: str, password: str) -> AdminSetup:
        email = EmailAddress.parse(raw_email)
        check_password_policy(password)
        if await self._operator.find_admin(email) is not None:
            raise PlatformAdminExistsError("Ya hay un superadministrador con ese email.")
        return await self._setup(PlatformAdminId(uuid4()), email, password, is_new=True)

    async def prepare_renewal(self, raw_email: str, password: str | None) -> AdminSetup:
        """Otro segundo factor para quien lo ha perdido y, si la da, otra contraseña."""
        email = EmailAddress.parse(raw_email)
        if password is not None:
            check_password_policy(password)
        admin_id = await self._operator.find_admin(email)
        if admin_id is None:
            raise PlatformSubjectNotFoundError("No hay ningún superadministrador con ese email.")
        return await self._setup(admin_id, email, password, is_new=False)

    async def finish(self, setup: AdminSetup, raw_code: str) -> None:
        code = normalize_code(raw_code)
        step = None
        if is_totp_code(code):
            step = self._codes.matching_step(setup.secret, code, self._clock.now())
        if step is None:
            raise WrongPlatformCodeError("El código no vale. Prueba con el siguiente.")
        credentials = AdminCredentials(
            encrypted_secret=self._codes.encrypt(setup.secret, setup.admin_id),
            used_step=step,
            password_hash=setup.password_hash,
        )
        if setup.is_new:
            await self._operator.create_admin(setup.admin_id, setup.email, credentials)
        else:
            await self._operator.renew_admin(setup.admin_id, credentials)

    async def _setup(
        self,
        admin_id: PlatformAdminId,
        email: EmailAddress,
        password: str | None,
        *,
        is_new: bool,
    ) -> AdminSetup:
        secret = self._codes.new_secret()
        return AdminSetup(
            admin_id=admin_id,
            email=email,
            is_new=is_new,
            password_hash=None if password is None else await self._hasher.hash(password),
            secret=secret,
            app_uri=self._codes.app_uri(secret, f"{email.value} (plataforma)"),
        )
