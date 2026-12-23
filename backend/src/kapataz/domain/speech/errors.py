"""Errores de la voz, con los tipos de ``docs/09-diseno-voz.md`` §2."""

from datetime import datetime

from kapataz.domain.errors import DomainError


class AudioNotSupportedError(DomainError):
    """No es WAV PCM de 16 bits, 16 kHz y un canal (D2)."""

    slug = "audio-no-admitido"


class AudioTooLargeError(DomainError):
    slug = "audio-demasiado-grande"


class AudioTooLongError(DomainError):
    slug = "audio-demasiado-largo"


class AudioTooShortError(DomainError):
    slug = "audio-demasiado-corto"


class TranscriptionInProgressError(DomainError):
    """El usuario ya tiene una transcripción en cola o en curso (D7)."""

    slug = "transcripcion-en-curso"


class VoiceDailyLimitReachedError(DomainError):
    """La cuenta ha gastado sus minutos de audio del día (D7). ``resets_at``: cuándo se renueva."""

    slug = "limite-de-voz-alcanzado"

    def __init__(self, message: str, *, resets_at: datetime) -> None:
        super().__init__(message)
        self.resets_at = resets_at


class TranscriptionNotFoundError(DomainError):
    """De otra cuenta o de otro usuario, ya entregada, cancelada o caducada."""

    slug = "transcripcion-no-encontrada"


class TranscriptionStateError(DomainError):
    """Un cambio de estado que la transcripción no admite. Es un error nuestro."""

    slug = "cambio-de-estado-de-transcripcion-no-permitido"
