"""Cambio de la contraseña con la sesión abierta (RF-AC-03, ADR-025)."""

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.security import PasswordHasher
from kapataz.application.use_cases.password_change import replace_password
from kapataz.application.use_cases.session_opening import LoggedIn, open_session
from kapataz.domain.accounts.device import UNKNOWN_DEVICE, Device
from kapataz.domain.accounts.errors import NotAuthenticatedError, WrongCurrentPasswordError
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.accounts.password_policy import check_password_policy
from kapataz.domain.clock import Clock


class ChangePassword:
    """Pide la actual, cierra todas las sesiones y abre otra en este dispositivo.

    Un fallo con la actual cuenta como un fallo de contraseña: una sesión
    robada no sirve para adivinarla sin límite.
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

    async def execute(
        self,
        user: AuthenticatedUser,
        current_password: str,
        new_password: str,
        *,
        ip: str,
        device: Device = UNKNOWN_DEVICE,
        device_token: str | None = None,
    ) -> LoggedIn:
        check_password_policy(new_password)
        async with self._uow_factory() as uow:
            stored = await uow.accounts.get_user(user.user_id)
        if stored is None:
            raise NotAuthenticatedError("La sesión ya no vale.")
        async with self._throttle.attempt(
            stored.email, ip, device_token, stored.password_hash
        ) as attempt:
            matches = await self._hasher.verify(stored.password_hash, current_password)
            if not matches:
                raise WrongCurrentPasswordError("No es la contraseña actual.")
            password_hash = await self._hasher.hash(new_password)

        now = self._clock.now()
        async with self._uow_factory() as uow:
            locked = await uow.accounts.get_user_for_update(user.user_id)
            # Otro cambio se ha adelantado: la que se ha comprobado ya no es la actual.
            if locked is None or locked.password_hash != stored.password_hash:
                raise WrongCurrentPasswordError("No es la contraseña actual.")
            await replace_password(uow, user.user_id, password_hash, now=now)
            issued = await open_session(uow, user.user_id, now=now, space=user.space, device=device)
            await uow.account_emails.enqueue(AccountEmailKind.PASSWORD_CHANGED, user.user_id)
            await self._throttle.succeed(uow, attempt)
            await uow.commit()
        # La cookie de antes iba con la contraseña anterior.
        return LoggedIn(issued, self._throttle.new_device_token(stored.email, password_hash))
