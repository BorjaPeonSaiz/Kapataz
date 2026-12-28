"""Segunda pantalla de la entrada: el código (RF-AC-04, P-03, ADR-025)."""

from typing import NoReturn

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.use_cases.second_factor_check import SecondFactorCheck
from kapataz.application.use_cases.session_opening import LoggedIn, open_session
from kapataz.domain.accounts.device import UNKNOWN_DEVICE, Device
from kapataz.domain.accounts.errors import LoginChallengeExpiredError, WrongSecondFactorCodeError
from kapataz.domain.accounts.model import User
from kapataz.domain.accounts.second_factor import LoginChallenge
from kapataz.domain.accounts.tokens import hash_token
from kapataz.domain.clock import Clock


class CompleteLogin:
    """Cambia la sesión a medias por una de verdad, con otro token.

    Al quinto fallo la anula. Cada fallo cuenta además en el límite de códigos
    de la cuenta, que no se pone a cero volviendo a escribir la contraseña, y
    cada cinco sale un email: alguien conoce la contraseña.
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

    async def execute(
        self,
        challenge_token: str | None,
        code: str,
        *,
        ip: str,
        device: Device = UNKNOWN_DEVICE,
        previous_session_token: str | None = None,
    ) -> LoggedIn:
        if not challenge_token:
            raise LoginChallengeExpiredError("No hay ninguna entrada a medias.")
        token_hash = hash_token(challenge_token)
        async with self._uow_factory() as uow:
            user, _ = await self._pending(uow, token_hash)
        attempt = await self._throttle.code_attempt(user.email, ip)
        async with self._uow_factory() as uow:
            now = self._clock.now()
            # Con el usuario bloqueado, dos códigos a la vez van en cola.
            await uow.accounts.get_user_for_update(user.id)
            user, challenge = await self._pending(uow, token_hash)
            factor = await uow.accounts.get_second_factor(user.id)
            if factor is None or not factor.is_active:
                # Se ha quitado mientras tanto: vuelve a entrar, ya sin código.
                raise LoginChallengeExpiredError("Esa cuenta ya no pide código.")
            used = self._check.use_code(factor, user.id, code)
            if used is None:
                await self._fail(uow, user, challenge)
            await uow.accounts.save_second_factor(user.id, used)
            await uow.accounts.delete_login_challenge(challenge.id)
            session = await open_session(
                uow, user.id, now=now, device=device, previous_token=previous_session_token
            )
            await self._throttle.succeed(uow, attempt)
            await uow.commit()
        spent_recovery_code = used.recovery_code_hashes != factor.recovery_code_hashes
        return LoggedIn(
            session=session,
            device_token=self._throttle.new_device_token(user.email, user.password_hash),
            recovery_codes_left=len(used.recovery_code_hashes) if spent_recovery_code else None,
        )

    async def _pending(self, uow: UnitOfWork, token_hash: str) -> tuple[User, LoginChallenge]:
        challenge = await uow.accounts.get_login_challenge(token_hash)
        if challenge is None or not challenge.is_usable(self._clock.now()):
            raise LoginChallengeExpiredError("La entrada a medias ya no vale.")
        user = await uow.accounts.get_user(challenge.user_id)
        if user is None:
            raise LoginChallengeExpiredError("La entrada a medias ya no vale.")
        return user, challenge

    async def _fail(self, uow: UnitOfWork, user: User, challenge: LoginChallenge) -> NoReturn:
        failed = challenge.fail()
        spent = not failed.is_usable(self._clock.now())
        if spent:
            await uow.accounts.delete_login_challenge(failed.id)
        else:
            await uow.accounts.set_login_challenge_failures(failed.id, failed.failures)
        if await self._throttle.code_failed(uow, user.email):
            await uow.account_emails.enqueue(AccountEmailKind.SECOND_FACTOR_BLOCKED, user.id)
        await uow.commit()
        if spent:
            raise LoginChallengeExpiredError("Demasiados códigos fallados.")
        raise WrongSecondFactorCodeError("El código no vale.")
