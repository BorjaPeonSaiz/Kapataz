"""FakeTranscription: Whisper sin modelo, para las pruebas, el CI y el E2E (ADR-008, ADR-011).

Devuelve siempre el mismo texto, sin mirar el audio, o lanza
``TranscriptionFailedError`` con ``fail=True``. Anota la duración de cada audio
y el prompt recibido, para comprobar que el vocabulario de oficio llega al
adaptador (RF-VO-04); nunca guarda el audio.
"""

from dataclasses import dataclass, field
from typing import Final

from kapataz.application.ports.speech import TranscriptionFailedError
from kapataz.domain.speech.wav import WavAudio

# Lo que «dice» el micrófono falso del E2E (CA-VO-28): un presupuesto de oficio.
DEFAULT_FAKE_TEXT: Final = "Presupuesto para alicatar un baño de seis metros cuadrados."


@dataclass(frozen=True, slots=True)
class ReceivedAudio:
    duration_ms: int
    prompt: str


@dataclass
class FakeTranscription:
    text: str = DEFAULT_FAKE_TEXT
    fail: bool = False
    received: list[ReceivedAudio] = field(default_factory=list)

    async def transcribe(self, audio: WavAudio, *, prompt: str) -> str:
        self.received.append(ReceivedAudio(audio.duration_ms, prompt))
        if self.fail:
            msg = "Fallo simulado de la transcripción."
            raise TranscriptionFailedError(msg)
        return self.text
