"""Doble en memoria de ``AudioStore``: el tmpfs de verdad se prueba con ``TmpfsAudioStore``."""

from dataclasses import dataclass, field
from datetime import datetime

from kapataz.application.ports.speech import AudioStorageFullError, StoredAudioNotFoundError
from kapataz.domain.speech.ids import TranscriptionId


@dataclass
class MemoryAudioStore:
    audio: dict[TranscriptionId, bytes] = field(default_factory=dict)
    # Hora a la que se guardó cada audio, para el barrido.
    saved_at: dict[TranscriptionId, datetime] = field(default_factory=dict)
    deleted: list[TranscriptionId] = field(default_factory=list)
    # Hora que se anota al guardar; la fija la prueba.
    now: datetime | None = None
    # Sin sitio en el tmpfs (S9-02): ``save`` falla sin guardar nada.
    full: bool = False

    async def save(self, transcription_id: TranscriptionId, content: bytes) -> None:
        if self.full:
            msg = "No queda sitio para el audio."
            raise AudioStorageFullError(msg)
        self.audio[transcription_id] = content
        if self.now is not None:
            self.saved_at[transcription_id] = self.now

    async def read(self, transcription_id: TranscriptionId) -> bytes:
        try:
            return self.audio[transcription_id]
        except KeyError:
            msg = "No hay audio para esa transcripción."
            raise StoredAudioNotFoundError(msg) from None

    async def delete(self, transcription_id: TranscriptionId) -> None:
        self.deleted.append(transcription_id)
        self.audio.pop(transcription_id, None)
        self.saved_at.pop(transcription_id, None)

    async def sweep(self, older_than: datetime) -> int:
        old = [key for key, at in self.saved_at.items() if at < older_than]
        for key in old:
            await self.delete(key)
        return len(old)
