"""El acceso a la cuenta sin la API: casos de uso con reloj parado y su «worker» de emails."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pyotp

from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.account_links import AccountLinkBuilder
from kapataz.application.use_cases.authenticate_session import AuthenticateSession
from kapataz.application.use_cases.change_password import ChangePassword
from kapataz.application.use_cases.complete_login import CompleteLogin
from kapataz.application.use_cases.log_in import LogIn, PendingLogin
from kapataz.application.use_cases.password_recovery import RequestPasswordReset, ResetPassword
from kapataz.application.use_cases.register_account import RegisterAccount
from kapataz.application.use_cases.second_factor import (
    ChangeSecondFactor,
    Confirmation,
    PrepareSecondFactor,
)
from kapataz.application.use_cases.second_factor_check import SecondFactorCheck
from kapataz.application.use_cases.send_account_email import SendAccountEmail
from kapataz.application.use_cases.session_opening import IssuedSession, LoggedIn
from kapataz.application.use_cases.verify_email import VerifyEmail
from kapataz.domain.accounts.registration_policy import RegistrationPolicy
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.pdf.qr_matrix import ReportLabQrEncoder
from kapataz.infrastructure.security.second_factor_codes import TotpSecondFactorCodes
from kapataz.infrastructure.security.throttle_keys import HmacThrottleKeys
from tests.fakes.email_jobs import EmailJobs
from tests.fakes.recording import RecordingEmail
from tests.support import START, STRONG_PASSWORD, fast_hasher

KEYS = HmacThrottleKeys("secreto-de-pruebas")
CODES = TotpSecondFactorCodes("clave-del-segundo-factor-de-pruebas")


def new_email() -> str:
    """Uno distinto cada vez: con PostgreSQL las pruebas comparten las tablas."""
    return f"acceso-{uuid4().hex[:12]}@example.com"


def new_ip() -> str:
    """Una red IPv6 al azar."""
    group = uuid4().hex
    return f"2001:db8:{group[:4]}:{group[4:8]}::1"


def totp_code(secret: str, at: datetime) -> str:
    """Lo que enseña la app de códigos a esa hora."""
    return pyotp.TOTP(secret).at(at)


class HookedHasher:
    """Argon2 de pruebas que cuenta los cálculos y deja colar algo antes de contestar."""

    before_answer: Callable[[], Awaitable[None]] | None = None

    def __init__(self) -> None:
        self._real = fast_hasher()
        self.verified = 0

    async def hash(self, password: str) -> str:
        return await self._real.hash(password)

    async def verify(self, password_hash: str, password: str) -> bool:
        self.verified += 1
        matches = await self._real.verify(password_hash, password)
        hook, self.before_answer = self.before_answer, None
        if hook is not None:
            await hook()
        return matches


@dataclass
class Access:
    factory: UnitOfWorkFactory
    clock: FrozenClock = field(default_factory=lambda: FrozenClock(START))
    hasher: HookedHasher = field(default_factory=HookedHasher)
    email: RecordingEmail = field(default_factory=RecordingEmail)

    def __post_init__(self) -> None:
        self.throttle = AuthThrottle(self.factory, KEYS, self.clock)
        common = (self.factory, self.hasher, self.throttle, self.clock)
        self.log_in = LogIn(*common)
        self.verify = VerifyEmail(*common)
        self.change = ChangePassword(*common)
        self.reset = ResetPassword(*common)
        self.register = RegisterAccount(*common, RegistrationPolicy(is_open=True))
        self.request_reset = RequestPasswordReset(self.factory, self.throttle, self.clock)
        check = SecondFactorCheck(self.factory, self.hasher, self.throttle, CODES, self.clock)
        with_code = (self.factory, check, self.throttle, self.clock)
        self.complete = CompleteLogin(*with_code)
        self.second_factor = ChangeSecondFactor(*with_code)
        self.prepare = PrepareSecondFactor(self.factory, CODES, ReportLabQrEncoder())
        self.send = SendAccountEmail(
            self.factory, self.email, self.clock, AccountLinkBuilder("https://kapataz.test")
        )
        self.jobs = EmailJobs(self.factory)

    async def token(self, kind: AccountEmailKind) -> str:
        """Envía lo pendiente y da el token del último enlace de ese tipo."""
        for job in await self.jobs.take():
            await self.send.execute(*job)
        url = [sent.url for sent in self.email.sent if sent.kind is kind][-1]
        return parse_qs(urlsplit(url).query)["token"][0]

    async def sign_up(self, email: str, password: str = STRONG_PASSWORD) -> None:
        await self.jobs.skip_queued()
        await self.register.execute(email, password, ip=new_ip())
        token = await self.token(AccountEmailKind.VERIFICATION)
        await self.verify.execute(token, password, ip=new_ip())

    async def enter(self, email: str, password: str = STRONG_PASSWORD) -> IssuedSession:
        entered = await self.log_in.execute(email, password, ip=new_ip())
        assert isinstance(entered, LoggedIn)
        return entered.session

    async def half_enter(self, email: str, password: str = STRONG_PASSWORD) -> str:
        """El token de la entrada a medias de una cuenta con segundo factor."""
        pending = await self.log_in.execute(email, password, ip=new_ip())
        assert isinstance(pending, PendingLogin)
        return pending.token

    async def activate_second_factor(self, email: str) -> tuple[str, tuple[str, ...]]:
        """Entra y lo activa. Da el secreto y los códigos de recuperación."""
        session = await self.enter(email)
        user = await AuthenticateSession(self.factory, self.clock).execute(session.token)
        setup = await self.prepare.execute(user)
        code = totp_code(setup.secret, self.clock.now())
        codes = await self.second_factor.activate(
            user, Confirmation(STRONG_PASSWORD, code, new_ip())
        )
        return setup.secret, codes

    async def reset_token(self, email: str) -> str:
        await self.jobs.skip_queued()
        await self.request_reset.execute(email, ip=new_ip())
        return await self.token(AccountEmailKind.PASSWORD_RESET)
