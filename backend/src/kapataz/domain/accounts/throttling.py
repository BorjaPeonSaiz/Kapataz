"""Límite de intentos de acceso y de peticiones de email (ADR-025, «Precisiones del Bloque 10»).

Solo las reglas: reciben los instantes guardados y dicen hasta cuándo hay que
esperar. Quien los guarda y los bloquea es ``application.auth_throttle``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

type Attempts = tuple[datetime, ...]


class ThrottleScope(StrEnum):
    """Por qué se cuenta. Los valores se guardan en ``auth_throttles.scope``."""

    LOGIN_IP = "login_ip"
    LOGIN_EMAIL = "login_email"
    LOGIN_EMAIL_IP = "login_email_ip"
    # En lugar de LOGIN_EMAIL en un dispositivo que ya entró bien en esa cuenta (S10-32).
    LOGIN_DEVICE = "login_device"
    # Códigos del segundo factor. Va aparte: ni acertar la contraseña ni recuperarla lo pone a cero.
    SECOND_FACTOR = "second_factor"
    # Solo para avisar a la dueña: no bloquea a nadie.
    SECOND_FACTOR_ALERT = "second_factor_alert"
    REQUEST_IP = "request_ip"
    # Aparte: registrar un email ajeno no gasta los enlaces de recuperación de su dueño.
    REGISTER_EMAIL = "register_email"
    RECOVERY_EMAIL = "recovery_email"
    # La zona de superadministración (ADR-031): aparte de los de los clientes, aunque sea
    # la misma persona. PLATFORM_CODE, para el código que confirma un cambio (K22).
    PLATFORM_IP = "platform_ip"
    PLATFORM_EMAIL = "platform_email"
    PLATFORM_EMAIL_IP = "platform_email_ip"
    PLATFORM_CODE = "platform_code"
    # Solo para avisar al superadministrador, como SECOND_FACTOR_ALERT (S10-39).
    PLATFORM_ALERT = "platform_alert"


# Los que no se borran al recuperar la contraseña: quien solo tenga el correo ganaría intentos.
KEPT_ON_RECOVERY = frozenset(
    {
        ThrottleScope.SECOND_FACTOR,
        ThrottleScope.SECOND_FACTOR_ALERT,
        ThrottleScope.PLATFORM_EMAIL,
        ThrottleScope.PLATFORM_EMAIL_IP,
        ThrottleScope.PLATFORM_CODE,
        ThrottleScope.PLATFORM_ALERT,
    }
)


@dataclass(frozen=True, slots=True)
class ThrottleKey:
    """Un contador. El email y la IP van resumidos con HMAC; vacío, el que no cuenta.

    En ``LOGIN_DEVICE``, ``ip_hash`` es el resumen del dispositivo: de dónde viene.
    """

    scope: ThrottleScope
    email_hash: str = ""
    ip_hash: str = ""


@dataclass(frozen=True, slots=True)
class BackoffRule:
    """Tras ``limit`` fallos en ``window``, cada fallo más espera lo siguiente de ``waits``."""

    limit: int
    window: timedelta
    waits: tuple[timedelta, ...]

    def add(self, attempts: Sequence[datetime], at: datetime) -> Attempts:
        """Los fallos que siguen contando, con el nuevo. Nunca más de los que hacen falta."""
        kept = self.limit + len(self.waits) - 1
        return (*_within(attempts, self.window, at), at)[-kept:]

    def blocked_until(self, attempts: Sequence[datetime], now: datetime) -> datetime | None:
        excess = len(attempts) - self.limit
        if excess < 0:
            return None
        until = attempts[-1] + self.waits[min(excess, len(self.waits) - 1)]
        return until if now < until else None


@dataclass(frozen=True, slots=True)
class QuotaRule:
    """``limit`` peticiones en ``window``; la siguiente espera a que salga la más antigua."""

    limit: int
    window: timedelta

    def add(self, attempts: Sequence[datetime], at: datetime) -> Attempts:
        return (*_within(attempts, self.window, at), at)[-self.limit :]

    def blocked_until(self, attempts: Sequence[datetime], now: datetime) -> datetime | None:
        recent = _within(attempts, self.window, now)
        return None if len(recent) < self.limit else recent[-self.limit] + self.window


def _within(attempts: Sequence[datetime], window: timedelta, now: datetime) -> Attempts:
    return tuple(attempt for attempt in attempts if now - attempt < window)


# Lo que se conserva un contador sin usar. También es la ventana de los fallos
# «seguidos» de un email desde una IP: solo los corta entrar bien o este plazo.
THROTTLE_RETENTION = timedelta(hours=24)

# Lo que un dispositivo sigue siendo conocido tras entrar bien; cada entrada lo renueva.
KNOWN_DEVICE_TTL = timedelta(days=90)

_MAX_WAIT = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class AuthLimits:
    """Los límites de ADR-025. ``request_email`` vale para el registro y para la recuperación."""

    login_email_ip: BackoffRule = BackoffRule(
        5, THROTTLE_RETENTION, tuple(timedelta(minutes=m) for m in (1, 2, 4, 8, 15))
    )
    # También la de cada dispositivo conocido y la de los códigos, cada una con su contador.
    login_email: BackoffRule = BackoffRule(20, timedelta(hours=1), (_MAX_WAIT,))
    login_ip: BackoffRule = BackoffRule(30, timedelta(minutes=15), (_MAX_WAIT,))
    request_ip: QuotaRule = QuotaRule(10, timedelta(hours=1))
    request_email: QuotaRule = QuotaRule(3, timedelta(hours=1))
    # Cada cuántos códigos fallados se avisa. En un día y no en una hora: ir despacio no lo esconde.
    code_alert: QuotaRule = QuotaRule(5, THROTTLE_RETENTION)
