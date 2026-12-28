"""Activar, quitar y mantener el segundo factor, con la sesión abierta (RF-AC-04, ADR-025).

Es de la persona, no de la cuenta: vale igual en su demostración.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.second_factor import QrEncoder, SecondFactorCodes
from kapataz.application.use_cases.second_factor_check import SecondFactorCheck
from kapataz.domain.accounts.errors import (
    SecondFactorStateError,
    WrongCurrentPasswordError,
    WrongSecondFactorCodeError,
)
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.accounts.second_factor import SecondFactor
from kapataz.domain.clock import Clock


@dataclass(frozen=True, slots=True)
class SecondFactorStatus:
    active: bool
    recovery_codes_left: int


@dataclass(frozen=True, slots=True)
class SecondFactorSetup:
    """Lo que hay que dar a la app de códigos. Solo se enseña al prepararlo."""

    secret: str = field(repr=False)
    app_uri: str = field(repr=False)
    qr: tuple[str, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class Confirmation:
    """La contraseña y el código con los que se confirma un cambio, y desde dónde."""

    password: str = field(repr=False)
    code: str = field(repr=False)
    ip: str = field(repr=False)
    device_token: str | None = field(default=None, repr=False)


class GetSecondFactorStatus:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, user: AuthenticatedUser) -> SecondFactorStatus:
        async with self._uow_factory() as uow:
            factor = await uow.accounts.get_second_factor(user.user_id)
        if factor is None or not factor.is_active:
            return SecondFactorStatus(active=False, recovery_codes_left=0)
        return SecondFactorStatus(active=True, recovery_codes_left=len(factor.recovery_code_hashes))


class PrepareSecondFactor:
    """Crea un secreto nuevo. No pide nada al entrar hasta que se activa.

    Prepararlo otra vez cambia el secreto: el que se hubiera guardado antes en
    la app deja de servir.
    """

    def __init__(
        self, uow_factory: UnitOfWorkFactory, codes: SecondFactorCodes, qr: QrEncoder
    ) -> None:
        self._uow_factory = uow_factory
        self._codes = codes
        self._qr = qr

    async def execute(self, user: AuthenticatedUser) -> SecondFactorSetup:
        secret = self._codes.new_secret()
        async with self._uow_factory() as uow:
            await uow.accounts.get_user_for_update(user.user_id)
            current = await uow.accounts.get_second_factor(user.user_id)
            if current is not None and current.is_active:
                raise SecondFactorStateError("Ya está activado.")
            prepared = SecondFactor(self._codes.encrypt(secret, user.user_id))
            await uow.accounts.save_second_factor(user.user_id, prepared)
            await uow.commit()
        uri = self._codes.app_uri(secret, user.email)
        return SecondFactorSetup(secret=secret, app_uri=uri, qr=self._qr.matrix(uri))


class ChangeSecondFactor:
    """Activarlo, quitarlo o pedir códigos nuevos: siempre con la contraseña y un código.

    Así, una sesión robada no basta para quitarlo ni para quedárselo.
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        check: SecondFactorCheck,
        throttle: AuthThrottle,
        clock: Clock,
    ) -> None:
        self._uow_factory = uow_factory
        self._check = check
        self._throttle = throttle
        self._clock = clock

    async def activate(
        self, user: AuthenticatedUser, confirmation: Confirmation
    ) -> tuple[str, ...]:
        """Los códigos de recuperación. El código, solo de la app: prueba que está bien puesta."""
        async with self._confirmed(user, confirmation, active=False) as (uow, factor):
            step = self._check.matching_step(factor, user.user_id, confirmation.code)
            if step is None:
                raise WrongSecondFactorCodeError("El código no vale.")
            fresh = self._check.new_recovery_codes(user.user_id)
            await uow.accounts.save_second_factor(
                user.user_id, factor.activate(step, fresh.hashes, self._clock.now())
            )
            # Si no ha sido la dueña, sin el aviso no lo sabría hasta no poder entrar.
            await uow.account_emails.enqueue(AccountEmailKind.SECOND_FACTOR_ACTIVATED, user.user_id)
        return fresh.codes

    async def renew_recovery_codes(
        self, user: AuthenticatedUser, confirmation: Confirmation
    ) -> tuple[str, ...]:
        """Otros 10. Los anteriores dejan de valer, y sale un email."""
        async with self._confirmed(user, confirmation, active=True) as (uow, factor):
            used = self._check.use_code(factor, user.user_id, confirmation.code)
            if used is None:
                raise WrongSecondFactorCodeError("El código no vale.")
            fresh = self._check.new_recovery_codes(user.user_id)
            await uow.accounts.save_second_factor(
                user.user_id, used.with_recovery_codes(fresh.hashes)
            )
            await uow.account_emails.enqueue(AccountEmailKind.RECOVERY_CODES_RENEWED, user.user_id)
        return fresh.codes

    async def disable(self, user: AuthenticatedUser, confirmation: Confirmation) -> None:
        """Lo quita y avisa por email."""
        async with self._confirmed(user, confirmation, active=True) as (uow, factor):
            if self._check.use_code(factor, user.user_id, confirmation.code) is None:
                raise WrongSecondFactorCodeError("El código no vale.")
            await uow.accounts.save_second_factor(user.user_id, None)
            await uow.accounts.delete_login_challenges(user.user_id)
            await uow.account_emails.enqueue(AccountEmailKind.SECOND_FACTOR_REMOVED, user.user_id)

    @asynccontextmanager
    async def _confirmed(
        self, user: AuthenticatedUser, confirmation: Confirmation, *, active: bool
    ) -> AsyncIterator[tuple[UnitOfWork, SecondFactor]]:
        """Con la contraseña comprobada y el usuario bloqueado; al salir, lo confirma.

        El código cuenta como fallado hasta que quien llama termina.
        """
        owner = await self._check.confirm_password(
            user.user_id,
            confirmation.password,
            ip=confirmation.ip,
            device_token=confirmation.device_token,
        )
        attempt = await self._throttle.code_attempt(owner.email, confirmation.ip)
        async with self._uow_factory() as uow:
            locked = await uow.accounts.get_user_for_update(owner.id)
            if locked is None or locked.password_hash != owner.password_hash:
                raise WrongCurrentPasswordError("No es la contraseña actual.")
            factor = await uow.accounts.get_second_factor(owner.id)
            if factor is None or factor.is_active != active:
                raise SecondFactorStateError("El segundo factor ha cambiado.")
            try:
                yield uow, factor
            except WrongSecondFactorCodeError:
                # Quien lo activa puede equivocarse con su app: ahí no hay nada que avisar.
                if active and await self._throttle.code_failed(uow, owner.email):
                    await uow.account_emails.enqueue(
                        AccountEmailKind.SECOND_FACTOR_BLOCKED, owner.id
                    )
                await uow.commit()
                raise
            await self._throttle.succeed(uow, attempt)
            await uow.commit()
