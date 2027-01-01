"""Dobles que guardan lo que reciben, solo para las pruebas (M-05 del Bloque 1).

``FakeLlm`` y ``FakeEmail`` también corren en la app con ``LLM_BACKEND=fake`` o
``EMAIL_BACKEND=fake``: allí no guardan nada, para que una app de
demostración no acumule en memoria mensajes, enlaces ni conversaciones.
Estas subclases añaden la captura que miran las pruebas.
"""

from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass

from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.llm import ChatEvent, ChatRequest
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.infrastructure.email.fake_email import FakeEmail
from kapataz.infrastructure.llm.fake_llm import DEFAULT_REPLY, FakeLlm, FakeReply


class RecordingLlm(FakeLlm):
    """``FakeLlm`` que guarda cada petición que llega al puerto (RNF-17)."""

    def __init__(
        self,
        reply: str = DEFAULT_REPLY,
        *,
        script: Iterable[FakeReply] = (),
        fail_after_chunks: int | None = None,
        available: bool = True,
    ) -> None:
        super().__init__(
            reply, script=script, fail_after_chunks=fail_after_chunks, available=available
        )
        self.received: list[ChatRequest] = []

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        self.received.append(request)
        async for event in super().stream_chat(request):
            yield event


@dataclass(frozen=True, slots=True)
class SentEmail:
    kind: AccountEmailKind
    to: EmailAddress
    url: str = ""
    support: EmailAddress | None = None


class RecordingEmail(FakeEmail):
    """``FakeEmail`` que guarda los emails que no envía, para leer el enlace."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[SentEmail] = []

    async def send_email_verification(
        self, to: EmailAddress, verification_url: str, support: EmailAddress | None = None
    ) -> None:
        self.sent.append(SentEmail(AccountEmailKind.VERIFICATION, to, verification_url, support))
        await super().send_email_verification(to, verification_url, support)

    async def send_password_reset(
        self, to: EmailAddress, reset_url: str, support: EmailAddress | None = None
    ) -> None:
        self.sent.append(SentEmail(AccountEmailKind.PASSWORD_RESET, to, reset_url, support))
        await super().send_password_reset(to, reset_url, support)

    async def send_password_changed(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        self.sent.append(SentEmail(AccountEmailKind.PASSWORD_CHANGED, to, recovery_url, support))
        await super().send_password_changed(to, recovery_url, support)

    async def send_second_factor_blocked(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        self.sent.append(
            SentEmail(AccountEmailKind.SECOND_FACTOR_BLOCKED, to, recovery_url, support)
        )
        await super().send_second_factor_blocked(to, recovery_url, support)

    async def send_second_factor_activated(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        self.sent.append(
            SentEmail(AccountEmailKind.SECOND_FACTOR_ACTIVATED, to, recovery_url, support)
        )
        await super().send_second_factor_activated(to, recovery_url, support)

    async def send_recovery_codes_renewed(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        self.sent.append(
            SentEmail(AccountEmailKind.RECOVERY_CODES_RENEWED, to, recovery_url, support)
        )
        await super().send_recovery_codes_renewed(to, recovery_url, support)

    async def send_second_factor_removed(
        self, to: EmailAddress, recovery_url: str, support: EmailAddress | None = None
    ) -> None:
        self.sent.append(
            SentEmail(AccountEmailKind.SECOND_FACTOR_REMOVED, to, recovery_url, support)
        )
        await super().send_second_factor_removed(to, recovery_url, support)

    async def send_platform_code_failed(self, to: EmailAddress) -> None:
        self.sent.append(SentEmail(AccountEmailKind.PLATFORM_CODE_FAILED, to))
        await super().send_platform_code_failed(to)
