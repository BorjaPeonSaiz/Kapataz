"""Recuperar la contraseña con un enlace enviado por email (RF-AC-03, ADR-025)."""

from uuid import uuid4

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.security import PasswordHasher
from kapataz.application.use_cases.password_change import replace_password
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import InvalidVerificationLinkError
from kapataz.domain.accounts.model import PASSWORD_RESET_TTL, PasswordReset
from kapataz.domain.accounts.password_policy import check_password_policy
from kapataz.domain.accounts.throttling import ThrottleScope
from kapataz.domain.accounts.tokens import hash_token
from kapataz.domain.clock import Clock


class RequestPasswordReset:
    """Guarda la petición y encola el email, exista o no la cuenta (F-03).

    Pedir otro enlace no anula el anterior: nadie puede invalidar el que otra
    persona acaba de recibir.
    """

    def __init__(
        self, uow_factory: UnitOfWorkFactory, throttle: AuthThrottle, clock: Clock
    ) -> None:
        self._uow_factory = uow_factory
        self._throttle = throttle
        self._clock = clock

    async def execute(self, raw_email: str, *, ip: str) -> None:
        email = EmailAddress.parse(raw_email)
        async with (
            self._throttle.email_request(
                ThrottleScope.RECOVERY_EMAIL, email.value, ip
            ) as within_quota,
            self._uow_factory() as uow,
        ):
            user = await uow.accounts.get_user_by_email(email)
            send = within_quota and user is not None and user.is_verified
            reset = PasswordReset(
                id=uuid4(),
                user_id=user.id if user is not None and send else None,
                expires_at=self._clock.now() + PASSWORD_RESET_TTL,
                used_at=None,
            )
            await uow.accounts.add_password_reset(reset)
            await uow.account_emails.enqueue(AccountEmailKind.PASSWORD_RESET, reset.id)
            await uow.commit()


class ResetPassword:
    """Pone la contraseña nueva con el enlace. No abre sesión (P-03)."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        hasher: PasswordHasher,
        throttle: AuthThrottle,
        clock: Clock,
    ) -> None:
        self._uow_factory = uow_factory
        self._hasher = hasher
        self._throttle = throttle
        self._clock = clock

    async def execute(self, token: str, new_password: str) -> None:
        check_password_policy(new_password)
        token_hash = hash_token(token)
        async with self._uow_factory() as uow:
            found = await uow.accounts.get_password_reset(token_hash)
        # Sin un enlace que valga no se calcula Argon2 (F-04).
        if found is None or found.user_id is None or not found.is_usable(self._clock.now()):
            raise InvalidVerificationLinkError("Enlace no válido.")
        password_hash = await self._hasher.hash(new_password)

        now = self._clock.now()
        async with self._uow_factory() as uow:
            # Con el usuario bloqueado, dos usos del mismo enlace o de dos
            # enlaces suyos van en cola, y el segundo lo encuentra ya cerrado.
            user = await uow.accounts.get_user_for_update(found.user_id)
            reset = await uow.accounts.get_password_reset(token_hash)
            if user is None or reset is None or not reset.is_usable(now):
                raise InvalidVerificationLinkError("Enlace no válido.")
            await replace_password(uow, user.id, password_hash, now=now)
            await uow.account_emails.enqueue(AccountEmailKind.PASSWORD_CHANGED, user.id)
            await self._throttle.clear_email(uow, user.email)
            await uow.commit()
