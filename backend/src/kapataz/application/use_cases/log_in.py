"""Inicio de sesión con email y contraseña (RF-AC-01, ADR-025)."""

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.security import PasswordHasher
from kapataz.application.use_cases.session_opening import IssuedSession, open_session
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import InvalidCredentialsError, InvalidEmailError
from kapataz.domain.accounts.model import User
from kapataz.domain.accounts.tokens import hash_token, new_secret_token
from kapataz.domain.clock import Clock


class LogIn:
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
        self._dummy_hash: str | None = None

    async def execute(
        self, raw_email: str, password: str, *, ip: str, previous_session_token: str | None = None
    ) -> IssuedSession:
        async with self._throttle.password_attempt(raw_email, ip) as attempt:
            user = await self._find(raw_email)
            stored = await self._any_hash() if user is None else user.password_hash
            matches = await self._hasher.verify(stored, password)
        # Email sin verificar responde igual que una contraseña mala: no se
        # revela que la cuenta existe (ADR-025).
        if user is None or not matches or not user.is_verified:
            raise InvalidCredentialsError("Credenciales incorrectas.")

        now = self._clock.now()
        async with self._uow_factory() as uow:
            # Si la contraseña cambia mientras se comprobaba la anterior, ese
            # cambio cierra las sesiones: esta no puede nacer después.
            current = await uow.accounts.get_user_for_update(user.id)
            if current is None or current.password_hash != user.password_hash:
                raise InvalidCredentialsError("Credenciales incorrectas.")
            if previous_session_token is not None:
                # Sesión nueva en cada inicio: una cookie fijada por un atacante
                # antes del login deja de valer (fijación de sesión).
                previous = await uow.accounts.get_session_with_user(
                    hash_token(previous_session_token)
                )
                if previous is not None:
                    await uow.accounts.revoke_session(previous[0].id, now)
            issued = await open_session(uow, user.id, now=now)
            await self._throttle.succeed(uow, attempt)
            await uow.commit()
        return issued

    async def _find(self, raw_email: str) -> User | None:
        try:
            email = EmailAddress.parse(raw_email)
        except InvalidEmailError:
            return None
        async with self._uow_factory() as uow:
            return await uow.accounts.get_user_by_email(email)

    async def _any_hash(self) -> str:
        """Un hash cualquiera: sin cuenta se calcula lo mismo, para igualar el tiempo."""
        if self._dummy_hash is None:
            self._dummy_hash = await self._hasher.hash(new_secret_token())
        return self._dummy_hash
