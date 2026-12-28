"""Comprobaciones comunes a todo lo que pide la contraseña o el código (RF-AC-04, ADR-025)."""

from dataclasses import dataclass, field

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.second_factor import SecondFactorCodes
from kapataz.application.ports.security import PasswordHasher
from kapataz.domain.accounts.errors import NotAuthenticatedError, WrongCurrentPasswordError
from kapataz.domain.accounts.model import User, UserId
from kapataz.domain.accounts.second_factor import (
    RECOVERY_CODE_COUNT,
    SecondFactor,
    is_totp_code,
    normalize_code,
)
from kapataz.domain.clock import Clock


@dataclass(frozen=True, slots=True)
class RecoveryCodes:
    """Los códigos en claro solo salen de aquí hacia la respuesta que los enseña."""

    codes: tuple[str, ...] = field(repr=False)
    hashes: tuple[str, ...] = field(repr=False)


class SecondFactorCheck:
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

    async def confirm_password(
        self, user_id: UserId, password: str, *, ip: str, device_token: str | None
    ) -> User:
        """El usuario, si es su contraseña. El fallo cuenta como uno al entrar.

        Quien llama vuelve a mirar ``password_hash`` con el usuario bloqueado:
        entre medias la contraseña puede cambiar.
        """
        async with self._uow_factory() as uow:
            user = await uow.accounts.get_user(user_id)
        if user is None:
            raise NotAuthenticatedError("La sesión ya no vale.")
        async with self._throttle.attempt(
            user.email, ip, device_token, user.password_hash
        ) as attempt:
            if not await self._hasher.verify(user.password_hash, password):
                raise WrongCurrentPasswordError("No es la contraseña actual.")
        async with self._uow_factory() as uow:
            await self._throttle.succeed(uow, attempt)
            await uow.commit()
        return user

    def matching_step(self, factor: SecondFactor, user_id: UserId, raw_code: str) -> int | None:
        """El paso del código de la app, sin mirar si ya se usó."""
        code = normalize_code(raw_code)
        if not is_totp_code(code):
            return None
        secret = self._codes.decrypt(factor.encrypted_secret, user_id)
        return self._codes.matching_step(secret, code, self._clock.now())

    def use_code(self, factor: SecondFactor, user_id: UserId, raw_code: str) -> SecondFactor | None:
        """El segundo factor con ese código ya gastado, de la app o de recuperación.

        ``None`` si no vale. Con el usuario bloqueado: así dos peticiones no
        gastan el mismo código.
        """
        code = normalize_code(raw_code)
        if is_totp_code(code):
            step = self.matching_step(factor, user_id, code)
            return None if step is None else factor.use_step(step)
        return factor.use_recovery_code(self._codes.recovery_code_hash(code, user_id))

    def new_recovery_codes(self, user_id: UserId) -> RecoveryCodes:
        codes = tuple(self._codes.new_recovery_code() for _ in range(RECOVERY_CODE_COUNT))
        hashes = tuple(
            self._codes.recovery_code_hash(normalize_code(code), user_id) for code in codes
        )
        return RecoveryCodes(codes=codes, hashes=hashes)
