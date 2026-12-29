"""Registro con verificación de email (RF-AC-01, RN-13)."""

from uuid import uuid4

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.security import PasswordHasher
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import EMAIL_VERIFICATION_TTL, EmailVerification
from kapataz.domain.accounts.password_policy import check_password_policy
from kapataz.domain.accounts.throttling import ThrottleScope
from kapataz.domain.clock import Clock


class RegisterAccount:
    """Guarda la petición y encola el email. La cuenta nace al verificar (``VerifyEmail``).

    No dice si el email ya tiene cuenta ni, con el registro cerrado, si está
    habilitado (F-03): la respuesta y el trabajo son los mismos. Cuando no hay
    nada que enviar, la petición se guarda sin el email ni la contraseña.
    """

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

    async def is_open(self) -> bool:
        """Lo que dice la página de registro (RN-13). Lo cambia el superadministrador."""
        async with self._uow_factory() as uow:
            return (await uow.platform.settings()).registration_open

    async def execute(self, raw_email: str, password: str, *, ip: str) -> None:
        email = EmailAddress.parse(raw_email)
        check_password_policy(password)
        async with self._throttle.email_request(
            ThrottleScope.REGISTER_EMAIL, email.value, ip
        ) as within_quota:
            # Se calcula siempre, también si no se va a enviar nada.
            password_hash = await self._hasher.hash(password)

        async with self._uow_factory() as uow:
            existing = await uow.accounts.get_user_by_email(email)
            policy = await uow.platform.registration_policy(email)
            send = (
                within_quota
                and policy.allows(email)
                and (existing is None or not existing.is_verified)
            )
            verification = EmailVerification(
                id=uuid4(),
                email=email.value if send else None,
                expires_at=self._clock.now() + EMAIL_VERIFICATION_TTL,
                used_at=None,
                password_hash=password_hash if send else None,
            )
            await uow.accounts.add_email_verification(verification)
            await uow.account_emails.enqueue(AccountEmailKind.VERIFICATION, verification.id)
            await uow.commit()
