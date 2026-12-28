"""La IA simulada de las pruebas de navegador (ADR-008).

``FakeLlm`` con guion da las respuestas en orden, y aquí varias pruebas hablan
a la vez con el mismo servidor. Este elige el guion por lo que dice el mensaje y
la respuesta por las iteraciones ya hechas en el turno, así que no guarda nada
entre peticiones. Un mensaje sin guion recibe la respuesta fija de ``FakeLlm``.
"""

from collections.abc import AsyncIterator, Mapping, Sequence

from kapataz.application.ports.llm import ChatEvent, ChatRequest
from kapataz.infrastructure.llm.fake_llm import FakeLlm, FakeReply


class ScriptedLlm:
    def __init__(
        self, scripts: Mapping[str, Sequence[FakeReply]], *, delay_seconds: float = 0.0
    ) -> None:
        """``scripts``: palabras del mensaje, en minúsculas, y sus respuestas en orden."""
        self._scripts = scripts
        self._delay = delay_seconds

    async def is_available(self) -> bool:
        return True

    def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        message = request.message.text.lower()
        for words, replies in self._scripts.items():
            if words in message:
                reply = replies[len(request.steps)]
                return FakeLlm(script=[reply], delay_seconds=self._delay).stream_chat(request)
        return FakeLlm(delay_seconds=self._delay).stream_chat(request)
