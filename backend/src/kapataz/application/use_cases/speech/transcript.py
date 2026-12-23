"""Qué se hace con el texto que devuelve Whisper (ADR-011, «Ajustes de Whisper»).

Una sola función para ``RunTranscription`` y para la evaluación de la voz
(``tools/measure_speech.py``, ``docs/04`` §4.6, paso 3), para que lo medido
sea lo mismo que ve el usuario: sin espacios alrededor; vacío o una
alucinación conocida es ``no-se-ha-entendido``, y más largo que un mensaje
del chat, ``fallo-de-transcripcion``.
"""

from dataclasses import dataclass

from kapataz.application.use_cases.speech.hallucinations import is_not_understood
from kapataz.domain.speech.transcription import MAX_TEXT_LENGTH, TranscriptionFailure


@dataclass(frozen=True, slots=True)
class TranscriptVerdict:
    # Sin espacios alrededor. Solo llega al usuario si ``failure`` es ``None``;
    # la evaluación lo puntúa igualmente.
    text: str
    failure: TranscriptionFailure | None
    # Para el registro del worker, nunca el texto (ADR-015).
    error_type: str | None = None


def classify_transcript(raw: str) -> TranscriptVerdict:
    text = raw.strip()
    if is_not_understood(text):
        return TranscriptVerdict(text, TranscriptionFailure.NOT_UNDERSTOOD)
    if len(text) > MAX_TEXT_LENGTH:
        return TranscriptVerdict(text, TranscriptionFailure.FAILED, "TextTooLong")
    return TranscriptVerdict(text, None)
