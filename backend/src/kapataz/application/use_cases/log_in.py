"""Inicio de sesión con email y contraseña (RF-AC-01, RF-AC-04, ADR-025)."""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.security import PasswordHasher
from kapataz.application.use_cases.session_opening import LoggedIn, open_session
from kapataz.domain.accounts.device import UNKNOWN_DEVICE, Device
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import InvalidCredentialsError, InvalidEmailError
from kapataz.domain.accounts.model import User
from kapataz.domain.accounts.second_factor import LOGIN_CHALLENGE_TTL, LoginChallenge
from kapataz.domain.accounts.tokens import hash_token, new_secret_token
from kapataz.domain.clock import Clock


@dataclass(frozen=True, slots=True)
class PendingLogin:
    """La contraseña es buena y falta el código. El token solo sirve en esa pantalla."""

    token: str = field(repr=False)
    expires_at: datetime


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
        self,
        raw_email: str,
        password: str,
        *,
        ip: str,
        device: Device = UNKNOWN_DEVICE,
        device_token: str | None = None,
        previous_session_token: str | None = None,
    ) -> LoggedIn | PendingLogin:
        user = await self._find(raw_email)
        password_hash = None if user is None else user.password_hash
        async with self._throttle.attempt(raw_email, ip, device_token, password_hash) as attempt:
            matches = await self._hasher.verify(password_hash or await self._any_hash(), password)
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
            await self._throttle.succeed(uow, attempt)
            factor = await uow.accounts.get_second_factor(user.id)
            if factor is not None and factor.is_active:
                pending = await self._start_challenge(uow, user, now)
                await uow.commit()
                return pending
            session = await open_session(
                uow, user.id, now=now, device=device, previous_token=previous_session_token
            )
            await uow.commit()
        return LoggedIn(session, self._throttle.new_device_token(user.email, user.password_hash))

    async def _start_challenge(self, uow: UnitOfWork, user: User, now: datetime) -> PendingLogin:
        token = new_secret_token()
        challenge = LoginChallenge(
            id=uuid4(), user_id=user.id, expires_at=now + LOGIN_CHALLENGE_TTL
        )
        await uow.accounts.add_login_challenge(challenge, hash_token(token))
        return PendingLogin(token=token, expires_at=challenge.expires_at)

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
