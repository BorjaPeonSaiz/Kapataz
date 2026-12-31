"""Verificación del email con un enlace de un solo uso (RF-AC-01, ADR-025)."""

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.security import PasswordHasher
from kapataz.application.use_cases.account_creation import add_account
from kapataz.application.use_cases.password_change import replace_password
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import (
    EmailAlreadyRegisteredError,
    InvalidVerificationLinkError,
    WrongRegistrationPasswordError,
)
from kapataz.domain.accounts.tokens import hash_token
from kapataz.domain.clock import Clock


class VerifyEmail:
    """Crea la cuenta con el email y la contraseña del registro que envió el enlace (F-02).

    Hace falta el enlace y también esa contraseña: quien abre por error el
    enlace de un registro ajeno no la conoce. Los demás enlaces pendientes de
    ese email dejan de valer, y uno de un email que ya tiene cuenta no cambia
    nada. Tampoco vale si, después de pedirlo, se ha cerrado el registro o ese
    email ya no está habilitado (RN-13).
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

    async def execute(self, token: str, password: str, *, ip: str) -> None:
        async with self._uow_factory() as uow:
            found = await uow.accounts.get_email_verification(hash_token(token))
        if (
            found is None
            or found.email is None
            or found.password_hash is None
            or not found.is_usable(self._clock.now())
        ):
            raise InvalidVerificationLinkError("Enlace no válido.")

        async with self._throttle.attempt(found.email, ip) as attempt:
            matches = await self._hasher.verify(found.password_hash, password)
        if not matches:
            raise WrongRegistrationPasswordError("No es la contraseña de ese registro.")

        email = EmailAddress(found.email)
        now = self._clock.now()
        try:
            async with self._uow_factory() as uow:
                # Primero las peticiones del email y después el usuario: dos
                # verificaciones a la vez, aunque sean de enlaces distintos, se
                # ponen en cola, y la segunda ya no encuentra la suya pendiente.
                pending = await uow.accounts.lock_pending_email_verifications(email)
                if found.id not in pending:
                    raise InvalidVerificationLinkError("Enlace no válido.")
                existing = await uow.accounts.get_user_by_email(email)
                if existing is not None and existing.is_verified:
                    raise InvalidVerificationLinkError("Enlace no válido.")
                policy = await uow.platform.registration_policy(email)
                if not policy.allows(email):
                    raise InvalidVerificationLinkError("Enlace no válido.")
                await uow.accounts.close_email_verifications(email, now)
                if existing is None:
                    await add_account(uow, email, found.password_hash, now=now)
                else:
                    # Cuentas sin verificar de antes de la migración 0034.
                    await replace_password(uow, existing.id, found.password_hash, now=now)
                    await uow.accounts.mark_email_verified(existing.id, now)
                await self._throttle.succeed(uow, attempt)
                await uow.commit()
        except EmailAlreadyRegisteredError:
            # Una cuenta de cortesía con ese email, creada a la vez.
            raise InvalidVerificationLinkError("Enlace no válido.") from None
