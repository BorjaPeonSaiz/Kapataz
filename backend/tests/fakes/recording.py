"""Dobles que guardan lo que reciben, solo para las pruebas (M-05 del Bloque 1).

``FakeLlm`` y ``FakeEmail`` también corren en la app con ``LLM_BACKEND=fake`` o
``EMAIL_BACKEND=fake``: allí no guardan nada, para que una app de
demostración no acumule en memoria mensajes, enlaces ni conversaciones.
Estas subclases añaden la captura que miran las pruebas.
"""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass

from kapataz.application.ports.llm import ChatTurn
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.infrastructure.email.fake_email import FakeEmail
from kapataz.infrastructure.llm.fake_llm import DEFAULT_REPLY, FakeLlm


class RecordingLlm(FakeLlm):
    """``FakeLlm`` que guarda cada conversación que llega al puerto (RNF-17)."""

    def __init__(
        self,
        reply: str = DEFAULT_REPLY,
        *,
        fail_after_chunks: int | None = None,
        available: bool = True,
    ) -> None:
        super().__init__(reply, fail_after_chunks=fail_after_chunks, available=available)
        self.received: list[tuple[ChatTurn, ...]] = []

    async def stream_reply(self, conversation: Sequence[ChatTurn]) -> AsyncIterator[str]:
        self.received.append(tuple(conversation))
        async for chunk in super().stream_reply(conversation):
            yield chunk


@dataclass(frozen=True, slots=True)
class SentVerificationEmail:
    to: EmailAddress
    verification_url: str


class RecordingEmail(FakeEmail):
    """``FakeEmail`` que guarda los emails que no envía, para leer el enlace."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[SentVerificationEmail] = []

    async def send_email_verification(self, to: EmailAddress, verification_url: str) -> None:
        self.sent.append(SentVerificationEmail(to=to, verification_url=verification_url))
        await super().send_email_verification(to, verification_url)
