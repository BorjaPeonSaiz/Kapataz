"""Límite de intentos de contraseña y de peticiones de email (ADR-025, RF-AC-01, F-04).

El fallo se apunta **antes** de calcular Argon2 y se quita si la contraseña
era buena: así, varias peticiones a la vez no prueban más contraseñas de las
que tocan. Bloqueado, no se calcula nada.

Orden de los bloqueos, para que dos entradas a la vez no se esperen una a
otra: IP, email y, al final, los dos juntos. Quien además bloquea el usuario o
sus peticiones, lo hace antes que los contadores. Quien borra los de un email
empieza por el suyo, que toda entrada bloquea antes que el de email e IP.
"""

import math
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from kapataz.application.ports.auth_throttle import ThrottleKeys
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.security import PasswordHasherBusyError
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import TooManyAttemptsError
from kapataz.domain.accounts.throttling import (
    AuthLimits,
    BackoffRule,
    QuotaRule,
    ThrottleKey,
    ThrottleScope,
)
from kapataz.domain.clock import Clock


@dataclass(frozen=True, slots=True)
class PasswordAttempt:
    """Un intento ya apuntado como fallo. Solo lleva resúmenes."""

    at: datetime
    email_hash: str
    ip_hash: str


class AuthThrottle:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        keys: ThrottleKeys,
        clock: Clock,
        limits: AuthLimits | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._keys = keys
        self._clock = clock
        self._limits = limits or AuthLimits()

    @asynccontextmanager
    async def password_attempt(self, email: str, ip: str) -> AsyncIterator[PasswordAttempt]:
        """Apunta el intento, o lanza ``TooManyAttemptsError`` sin apuntar nada.

        Dentro se calcula la contraseña. Si no hay sitio para calcularla
        (``PasswordHasherBusyError``), no era un fallo y se quita.
        """
        attempt = await self._start(email, ip)
        try:
            yield attempt
        except PasswordHasherBusyError:
            async with self._uow_factory() as uow:
                await self._remove(uow, attempt.at, [key for key, _ in self._login_rules(attempt)])
                await uow.commit()
            raise

    async def succeed(self, uow: UnitOfWork, attempt: PasswordAttempt) -> None:
        """La contraseña era buena, en la transacción de quien la usa.

        Pone a cero el contador de email e IP. En los otros dos solo quita
        este intento: los fallos de antes siguen contando.
        """
        rules = self._login_rules(attempt)
        await self._remove(uow, attempt.at, [key for key, _ in rules[:-1]])
        both, _ = rules[-1]
        await uow.auth_throttles.lock(both, attempt.at)
        await uow.auth_throttles.save(both, (), attempt.at)

    async def clear_email(self, uow: UnitOfWork, email: str) -> None:
        """Recuperar la contraseña pone a cero los contadores de ese email."""
        email_hash = self._email_hash(email)
        first = ThrottleKey(ThrottleScope.LOGIN_EMAIL, email_hash=email_hash)
        await uow.auth_throttles.lock(first, self._clock.now())
        await uow.auth_throttles.clear_email(email_hash)

    @asynccontextmanager
    async def email_request(
        self,
        scope: Literal[ThrottleScope.REGISTER_EMAIL, ThrottleScope.RECOVERY_EMAIL],
        email: str,
        ip: str,
    ) -> AsyncIterator[bool]:
        """Apunta una petición de registro o de recuperación, y dice si le toca enviar el email.

        Por IP, pasado el cupo, ``TooManyAttemptsError``. Por email no hay
        error: da ``False`` y se responde lo de siempre. Si dentro no hay sitio
        para calcular la contraseña, la petición no ha servido y se devuelve.
        """
        now = self._clock.now()
        by_ip = ThrottleKey(ThrottleScope.REQUEST_IP, ip_hash=self._keys.ip(ip))
        by_email = ThrottleKey(scope, email_hash=self._email_hash(email))
        allowed = await self._take_request(by_ip, by_email, now)
        try:
            yield allowed
        except PasswordHasherBusyError:
            async with self._uow_factory() as uow:
                await self._remove(uow, now, [by_ip, by_email] if allowed else [by_ip])
                await uow.commit()
            raise

    async def _take_request(self, by_ip: ThrottleKey, by_email: ThrottleKey, now: datetime) -> bool:
        async with self._uow_factory() as uow:
            await self._take(uow, [(by_ip, self._limits.request_ip)], now)
            rule = self._limits.request_email
            attempts = await uow.auth_throttles.lock(by_email, now)
            allowed = rule.blocked_until(attempts, now) is None
            # También sin cupo: las mismas consultas, tarde lo que tarde.
            kept = rule.add(attempts, now) if allowed else attempts
            await uow.auth_throttles.save(by_email, kept, now)
            await uow.commit()
        return allowed

    async def _start(self, email: str, ip: str) -> PasswordAttempt:
        attempt = PasswordAttempt(self._clock.now(), self._email_hash(email), self._keys.ip(ip))
        async with self._uow_factory() as uow:
            await self._take(uow, self._login_rules(attempt), attempt.at)
            await uow.commit()
        return attempt

    async def _take(
        self,
        uow: UnitOfWork,
        rules: Sequence[tuple[ThrottleKey, BackoffRule | QuotaRule]],
        now: datetime,
    ) -> None:
        """Bloquea los contadores, comprueba todos y apunta en todos, o en ninguno."""
        counted = [(key, rule, await uow.auth_throttles.lock(key, now)) for key, rule in rules]
        blocked = [
            until for _, rule, attempts in counted if (until := rule.blocked_until(attempts, now))
        ]
        if blocked:
            raise TooManyAttemptsError(math.ceil((max(blocked) - now).total_seconds()))
        for key, rule, attempts in counted:
            await uow.auth_throttles.save(key, rule.add(attempts, now), now)

    async def _remove(
        self,
        uow: UnitOfWork,
        at: datetime,
        keys: Sequence[ThrottleKey],
    ) -> None:
        for key in keys:
            attempts = list(await uow.auth_throttles.lock(key, at))
            if at in attempts:
                attempts.remove(at)
            await uow.auth_throttles.save(key, tuple(attempts), at)

    def _login_rules(self, attempt: PasswordAttempt) -> list[tuple[ThrottleKey, BackoffRule]]:
        email, ip = attempt.email_hash, attempt.ip_hash
        return [
            (ThrottleKey(ThrottleScope.LOGIN_IP, ip_hash=ip), self._limits.login_ip),
            (ThrottleKey(ThrottleScope.LOGIN_EMAIL, email_hash=email), self._limits.login_email),
            (
                ThrottleKey(ThrottleScope.LOGIN_EMAIL_IP, email_hash=email, ip_hash=ip),
                self._limits.login_email_ip,
            ),
        ]

    def _email_hash(self, email: str) -> str:
        # Normalizado como ``EmailAddress``, pero sin exigir que sea válido: un
        # texto cualquiera también se cuenta.
        return self._keys.email(EmailAddress.normalize(email))
