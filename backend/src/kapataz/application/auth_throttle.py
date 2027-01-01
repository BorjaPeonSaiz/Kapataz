"""Límite de intentos de acceso y de peticiones de email (ADR-025, RF-AC-01, F-04).

El fallo se apunta **antes** de calcular Argon2 o de mirar el código, y se
quita si era bueno: así, varias peticiones a la vez no prueban más contraseñas
de las que tocan. Bloqueado, no se calcula nada.

En un dispositivo que ya entró bien en esa cuenta (S10-32), los fallos no se
apuntan en el contador del email ni lo mira: cuentan en uno propio de ese
dispositivo, con la misma regla. Así nadie deja fuera a la dueña desde otros
sitios, y una cookie robada no da más intentos que los de un dispositivo. La
cookie deja de valer al cambiar la contraseña: quien tuvo la anterior no puede
guardarse unas cuantas para seguir probando.

Orden de los bloqueos, para que dos entradas a la vez no se esperen una a
otra: IP, email, dispositivo, email e IP juntos y, al final, el de los
códigos. Quien además bloquea el usuario o sus peticiones, lo hace antes que
los contadores. Quien borra los de un email empieza por el suyo, que toda
entrada bloquea antes que los demás de ese email, también la de un dispositivo
conocido, que solo lo bloquea. Los de los códigos no los borra al recuperar.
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
    KNOWN_DEVICE_TTL,
    AuthLimits,
    BackoffRule,
    QuotaRule,
    ThrottleKey,
    ThrottleScope,
)
from kapataz.domain.clock import Clock

# Sin regla, el contador solo se bloquea: ni se mira ni cambia.
type _Rules = Sequence[tuple[ThrottleKey, BackoffRule | QuotaRule | None]]


@dataclass(frozen=True, slots=True)
class AccessAttempt:
    """Un intento ya apuntado como fallo. Solo lleva resúmenes."""

    at: datetime
    # Los contadores en los que está apuntado, en el orden en que se bloquean.
    rules: _Rules
    # El que se pone a cero si acierta.
    clears: ThrottleKey | None = None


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
    async def attempt(
        self,
        email: str,
        ip: str,
        device_token: str | None = None,
        password_hash: str | None = None,
    ) -> AsyncIterator[AccessAttempt]:
        """Apunta el intento, o lanza ``TooManyAttemptsError`` sin apuntar nada.

        ``password_hash``, el de la cuenta, si la hay: sin él ningún
        dispositivo es conocido. Dentro se calcula la contraseña. Si no hay sitio
        (``PasswordHasherBusyError``), no era un fallo y se quita.
        """
        attempt = await self._start(self._login_attempt(email, ip, device_token, password_hash))
        async with self._returned_if_busy(attempt):
            yield attempt

    @asynccontextmanager
    async def platform_attempt(self, email: str, ip: str) -> AsyncIterator[AccessAttempt]:
        """Una entrada en la zona de superadministración, con contraseña y código a la vez.

        Las reglas de ADR-025 con contadores propios: fallar como cliente no
        cuenta aquí, ni al revés. Sin dispositivos conocidos.
        """
        email_hash, ip_hash = self._email_hash(email), self._keys.ip(ip)
        by_both = ThrottleKey(
            ThrottleScope.PLATFORM_EMAIL_IP, email_hash=email_hash, ip_hash=ip_hash
        )
        rules = [
            (ThrottleKey(ThrottleScope.PLATFORM_IP, ip_hash=ip_hash), self._limits.login_ip),
            (
                ThrottleKey(ThrottleScope.PLATFORM_EMAIL, email_hash=email_hash),
                self._limits.login_email,
            ),
            (by_both, self._limits.login_email_ip),
        ]
        attempt = await self._start(AccessAttempt(self._clock.now(), rules, clears=by_both))
        async with self._returned_if_busy(attempt):
            yield attempt

    async def platform_code_attempt(self, email: str) -> AccessAttempt:
        """El código que confirma un cambio en la zona, ya con la sesión abierta (K22)."""
        key = ThrottleKey(ThrottleScope.PLATFORM_CODE, email_hash=self._email_hash(email))
        rules = [(key, self._limits.login_email_ip)]
        return await self._start(AccessAttempt(self._clock.now(), rules, clears=key))

    @asynccontextmanager
    async def _returned_if_busy(self, attempt: AccessAttempt) -> AsyncIterator[None]:
        try:
            yield
        except PasswordHasherBusyError:
            async with self._uow_factory() as uow:
                await self._remove(uow, attempt.at, attempt.rules)
                await uow.commit()
            raise

    async def code_attempt(self, email: str, ip: str) -> AccessAttempt:
        """Lo mismo para un código del segundo factor, que solo se pide tras la contraseña.

        Las mismas reglas que la contraseña, con contadores propios: por IP,
        por cuenta e IP, y por cuenta venga de donde venga. Tampoco los evita
        un dispositivo conocido (RF-AC-04).
        """
        email_hash, ip_hash = self._email_hash(email), self._keys.ip(ip)
        by_ip = ThrottleKey(ThrottleScope.LOGIN_IP, ip_hash=ip_hash)
        by_both = ThrottleKey(ThrottleScope.SECOND_FACTOR, email_hash=email_hash, ip_hash=ip_hash)
        by_account = ThrottleKey(ThrottleScope.SECOND_FACTOR, email_hash=email_hash)
        rules = [
            (by_ip, self._limits.login_ip),
            (by_both, self._limits.login_email_ip),
            (by_account, self._limits.login_email),
        ]
        return await self._start(AccessAttempt(self._clock.now(), rules, clears=by_both))

    async def code_failed(self, uow: UnitOfWork, email: str) -> bool:
        """Un código que no valía. Dice si toca avisar a la dueña: cada cinco, en un día.

        Ni acertar ni empezar otra entrada lo pone a cero.
        """
        return await self._alert(uow, ThrottleScope.SECOND_FACTOR_ALERT, email)

    async def platform_code_failed(self, uow: UnitOfWork, email: str) -> bool:
        """Lo mismo en la zona de superadministración: la contraseña era buena (S10-39)."""
        return await self._alert(uow, ThrottleScope.PLATFORM_ALERT, email)

    async def platform_password_failed(self, uow: UnitOfWork, email: str) -> None:
        """Las mismas consultas que ``platform_code_failed``, sin apuntar nada: lo que tarda la
        respuesta no dice que la contraseña era buena."""
        key = ThrottleKey(ThrottleScope.PLATFORM_ALERT, email_hash=self._email_hash(email))
        now = self._clock.now()
        await uow.auth_throttles.save(key, await uow.auth_throttles.lock(key, now), now)

    async def _alert(
        self,
        uow: UnitOfWork,
        scope: Literal[ThrottleScope.SECOND_FACTOR_ALERT, ThrottleScope.PLATFORM_ALERT],
        email: str,
    ) -> bool:
        key = ThrottleKey(scope, email_hash=self._email_hash(email))
        rule, now = self._limits.code_alert, self._clock.now()
        failures = rule.add(await uow.auth_throttles.lock(key, now), now)
        alert = len(failures) >= rule.limit
        await uow.auth_throttles.save(key, () if alert else failures, now)
        return alert

    async def succeed(self, uow: UnitOfWork, attempt: AccessAttempt) -> None:
        """El intento era bueno, en la transacción de quien lo usa.

        Una contraseña o un código buenos ponen a cero su contador de email e IP. En los
        otros solo quita este intento: los fallos de antes siguen contando.
        """
        await self._remove(uow, attempt.at, attempt.rules)
        if attempt.clears is not None:
            await uow.auth_throttles.save(attempt.clears, (), attempt.at)

    def new_device_token(self, email: str, password_hash: str) -> str:
        """Para el navegador que acaba de demostrar esa contraseña (S10-32)."""
        expires_at = self._clock.now() + KNOWN_DEVICE_TTL
        return self._keys.new_device_token(
            _credentials(self._email_hash(email), password_hash), expires_at
        )

    async def clear_email(self, uow: UnitOfWork, email: str) -> None:
        """Recuperar la contraseña pone a cero los de ese email, menos los de los códigos.

        Quien solo tenga su correo no gana así más intentos de código (P-03).
        """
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
                taken: _Rules = [(by_ip, self._limits.request_ip)]
                if allowed:
                    taken = [*taken, (by_email, self._limits.request_email)]
                await self._remove(uow, now, taken)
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

    async def _start(self, attempt: AccessAttempt) -> AccessAttempt:
        async with self._uow_factory() as uow:
            await self._take(uow, attempt.rules, attempt.at)
            await uow.commit()
        return attempt

    async def _take(self, uow: UnitOfWork, rules: _Rules, now: datetime) -> None:
        """Bloquea los contadores, comprueba todos y apunta en todos, o en ninguno."""
        counted = [(key, rule, await uow.auth_throttles.lock(key, now)) for key, rule in rules]
        blocked = [
            until
            for _, rule, attempts in counted
            if rule is not None and (until := rule.blocked_until(attempts, now))
        ]
        if blocked:
            raise TooManyAttemptsError(math.ceil((max(blocked) - now).total_seconds()))
        for key, rule, attempts in counted:
            kept = attempts if rule is None else rule.add(attempts, now)
            await uow.auth_throttles.save(key, kept, now)

    async def _remove(self, uow: UnitOfWork, at: datetime, rules: _Rules) -> None:
        for key, rule in rules:
            attempts = list(await uow.auth_throttles.lock(key, at))
            if rule is not None and at in attempts:
                attempts.remove(at)
            await uow.auth_throttles.save(key, tuple(attempts), at)

    def _login_attempt(
        self, raw_email: str, raw_ip: str, token: str | None, password_hash: str | None
    ) -> AccessAttempt:
        now, email, ip = self._clock.now(), self._email_hash(raw_email), self._keys.ip(raw_ip)
        device = None
        if token is not None and password_hash is not None:
            device = self._keys.known_device(token, _credentials(email, password_hash), now)
        by_ip = ThrottleKey(ThrottleScope.LOGIN_IP, ip_hash=ip)
        by_email = ThrottleKey(ThrottleScope.LOGIN_EMAIL, email_hash=email)
        by_both = ThrottleKey(ThrottleScope.LOGIN_EMAIL_IP, email_hash=email, ip_hash=ip)
        anywhere: _Rules = [(by_email, self._limits.login_email)]
        if device is not None:
            by_device = ThrottleKey(ThrottleScope.LOGIN_DEVICE, email_hash=email, ip_hash=device)
            anywhere = [(by_email, None), (by_device, self._limits.login_email)]
        rules = [
            (by_ip, self._limits.login_ip),
            *anywhere,
            (by_both, self._limits.login_email_ip),
        ]
        return AccessAttempt(now, rules, clears=by_both)

    def _email_hash(self, email: str) -> str:
        # Normalizado como ``EmailAddress``, pero sin exigir que sea válido: un
        # texto cualquiera también se cuenta.
        return self._keys.email(EmailAddress.normalize(email))


def _credentials(email_hash: str, password_hash: str) -> str:
    return f"{email_hash}:{password_hash}"
