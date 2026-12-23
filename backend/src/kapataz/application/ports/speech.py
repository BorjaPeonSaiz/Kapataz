"""Puertos de la voz: transcripción, audio en memoria, repositorio y cola (ADR-011, ADR-026).

- ``TranscriptionPort``: Whisper. ``FasterWhisper`` en ``kapataz-voz``
  y ``FakeTranscription`` en las pruebas y el CI.
- ``AudioStore``: el audio mientras espera, en un tmpfs que comparten la api y
  ``kapataz-voz`` (D3). Nunca en ``kapataz-uploads`` ni en la base de datos. La
  clave es el id de la transcripción, que genera la app.
- ``TranscriptionRepository``: la tabla ``transcriptions`` de la cuenta fijada.
- ``TranscriptionQueue``: encola en la transacción de la unidad de trabajo, con
  solo identificadores (ADR-026, «Precisiones del Bloque 9»).
"""

from datetime import datetime
from typing import Protocol

from kapataz.application.errors import ApplicationError
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.transcription import Transcription
from kapataz.domain.speech.wav import WavAudio


class TranscriptionFailedError(Exception):
    """Whisper no ha podido transcribir. Sin texto ni audio: se puede registrar."""


class TranscriptionPort(Protocol):
    async def transcribe(self, audio: WavAudio, *, prompt: str) -> str:
        """El texto del audio, en español (D9), con ``prompt`` como prompt inicial (RF-VO-04).

        Puede devolver una cadena vacía. Lanza ``TranscriptionFailedError`` si falla.
        """
        ...


class StoredAudioNotFoundError(Exception):
    """No hay audio para esa transcripción: se borró o el contenedor se reinició."""


class AudioStorageFullError(ApplicationError):
    """No queda sitio para otro audio en el tmpfs (S9-02). La API responde 503 con Retry-After.

    El tmpfs es común a todas las cuentas y se vacía a medida que el worker
    transcribe lo que hay en cola: la subida se puede repetir al rato.
    """

    slug = "voz-ocupada"


class AudioStore(Protocol):
    async def save(self, transcription_id: TranscriptionId, content: bytes) -> None:
        """Guarda el audio entero o nada. Solo lo lee quien ejecuta el proceso.

        Lanza ``AudioStorageFullError`` si no queda sitio, sin dejar nada a medias.
        """
        ...

    async def read(self, transcription_id: TranscriptionId) -> bytes:
        """Lanza ``StoredAudioNotFoundError`` si no está."""
        ...

    async def delete(self, transcription_id: TranscriptionId) -> None:
        """Borra el audio. Si no está, no hace nada."""
        ...

    async def sweep(self, older_than: datetime) -> int:
        """Borra el audio guardado antes de ``older_than``; devuelve cuántos ficheros.

        Lo que deja un contenedor que muere a mitad de una transcripción (D3).
        """
        ...


class TranscriptionRepository(Protocol):
    """Las transcripciones de la cuenta fijada en la unidad de trabajo (ADR-024)."""

    async def add(self, transcription: Transcription) -> None:
        """Lanza ``TranscriptionInProgressError`` si el usuario ya tiene una en cola o en curso.

        La base de datos lo garantiza con un índice único parcial, aunque dos
        pestañas suban a la vez.
        """
        ...

    async def get_for_update(self, transcription_id: TranscriptionId) -> Transcription | None:
        """La transcripción, bloqueada hasta el final de la transacción.

        ``None`` si no existe o no es de la cuenta.
        """
        ...

    async def save(self, transcription: Transcription) -> None:
        """Guarda el estado, el texto, el motivo y las horas."""
        ...

    async def get_for_run(self, transcription_id: TranscriptionId) -> Transcription | None:
        """Como ``get_for_update``, pero sin leer el texto (S9-01).

        Es la lectura del worker de la voz, cuyo rol de la base de datos
        (``kapataz_voice``) no puede leer lo que han dictado otros. La
        transcripción vuelve con ``text=None``: solo sirve para cambiar su estado.
        """
        ...

    async def save_run(self, transcription: Transcription) -> None:
        """Lo que guarda el worker de la voz: estado, texto, motivo y hora de fin.

        No toca ``delivered_at``, que su rol no puede escribir, y solo cambia
        una transcripción que siga en cola o en curso: nunca pisa una terminada.
        """
        ...

    async def active_for_user(self, user_id: UserId) -> tuple[Transcription, ...]:
        """Las del usuario en cola o en curso, bloqueadas."""
        ...

    async def lock_daily_quota(self, account_id: TenantId) -> None:
        """Bloquea el tope diario de ``account_id`` hasta el final de la transacción (S9-03).

        ``account_id`` es la cuenta que paga: la suya y la de su espacio de
        demostración se esperan entre sí, así que dos subidas a la vez no
        suman cada una sin ver la otra. No depende de la cuenta fijada.
        """
        ...

    async def audio_ms_since(self, since: datetime) -> int:
        """Milisegundos de audio admitidos en la cuenta fijada desde ``since`` (tope diario, D7)."""
        ...

    async def fail_active_created_before(self, cutoff: datetime, at: datetime) -> int:
        """Da por fallidas las que siguen en cola o en curso, creadas hasta ``cutoff`` incluido.

        Son las de un worker que murió a mitad: liberan el hueco del usuario.
        """
        ...

    async def clear_text_created_before(self, cutoff: datetime) -> int:
        """Borra el texto no recogido de las creadas hasta ``cutoff`` incluido (RF-VO-03).

        Las dos fechas de corte incluidas cuadran con ``Transcription.is_visible``:
        a los 15 minutos justos ya no se ve.
        """
        ...

    async def delete_created_before(self, cutoff: datetime) -> int:
        """Borra las filas creadas antes de ``cutoff``: ya no cuentan para el tope diario."""
        ...


class TranscriptionQueue(Protocol):
    async def enqueue(self, tenant_id: TenantId, transcription_id: TranscriptionId) -> None:
        """Encola la transcripción en la cola «transcripcion», en la transacción en curso."""
        ...
