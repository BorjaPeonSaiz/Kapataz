"""Transcripción: el texto de un audio dictado en el chat (RF-VO-02, RF-VO-03, ADR-011).

Ciclo de vida (``docs/09-diseno-voz.md`` §2, D4):

- ``queued`` al subir el audio; ``running`` cuando el worker de la voz la coge;
  ``done`` con el texto o ``failed`` con su motivo. ``cancelled`` si el usuario
  la cancela en cola o en curso: lo que salga después se descarta.
- **Se entrega una sola vez.** Al entregar un ``done`` o un ``failed`` se anota
  ``delivered_at`` y el texto se borra en la misma transacción. Desde ahí, la
  transcripción ya no se encuentra, igual que a los 15 minutos de crearla o
  desde otra cuenta.
- De ella solo quedan el estado y la duración, que cuentan para el tope
  diario de la cuenta (D7).

El texto no sale en el ``repr``: es lo que ha dicho el usuario.
"""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final, Self

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.speech.errors import TranscriptionStateError
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.wav import MAX_DURATION_MS, MIN_DURATION_MS

# RF-VO-03: el texto no recogido se borra como mucho a los 15 minutos.
TEXT_LIFETIME: Final = timedelta(minutes=15)
# El CHECK de la tabla (migración 0026), el mismo tope que un mensaje del chat:
# lo transcrito acaba en la caja del chat. 60 s de voz son unos 1.000 caracteres.
MAX_TEXT_LENGTH: Final = 4000


class TranscriptionStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE_STATUSES: Final = frozenset({TranscriptionStatus.QUEUED, TranscriptionStatus.RUNNING})
_FINISHED: Final = frozenset({TranscriptionStatus.DONE, TranscriptionStatus.FAILED})


class TranscriptionFailure(StrEnum):
    """Por qué ha fallado. El valor es el código que ve la SPA (``docs/09`` §2)."""

    # Vacía o una alucinación conocida de Whisper con silencio o ruido.
    NOT_UNDERSTOOD = "no-se-ha-entendido"
    # Cualquier otro fallo, también el tiempo agotado o el audio perdido.
    FAILED = "fallo-de-transcripcion"


@dataclass(frozen=True, slots=True)
class Transcription:
    id: TranscriptionId
    tenant_id: TenantId
    user_id: UserId
    status: TranscriptionStatus
    duration_ms: int
    created_at: datetime
    text: str | None = field(default=None, repr=False)
    failure: TranscriptionFailure | None = None
    finished_at: datetime | None = None
    delivered_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.created_at.tzinfo is None:
            raise TranscriptionStateError("La hora de la transcripción necesita zona horaria.")
        if not MIN_DURATION_MS <= self.duration_ms <= MAX_DURATION_MS:
            raise TranscriptionStateError("La duración no está entre 0,5 y 60 s.")
        if self.text is not None and (
            self.status is not TranscriptionStatus.DONE or len(self.text) > MAX_TEXT_LENGTH
        ):
            raise TranscriptionStateError("Solo una transcripción terminada lleva texto.")
        if (self.failure is not None) != (self.status is TranscriptionStatus.FAILED):
            raise TranscriptionStateError("Solo una transcripción fallida lleva motivo.")
        if self.delivered_at is not None and self.status not in _FINISHED:
            raise TranscriptionStateError("Solo se entrega una transcripción terminada.")

    @classmethod
    def queue(
        cls,
        id_: TranscriptionId,
        tenant_id: TenantId,
        user_id: UserId,
        duration_ms: int,
        now: datetime,
    ) -> Self:
        return cls(
            id=id_,
            tenant_id=tenant_id,
            user_id=user_id,
            status=TranscriptionStatus.QUEUED,
            duration_ms=duration_ms,
            created_at=now,
        )

    @property
    def is_active(self) -> bool:
        """En cola o en curso: ocupa el hueco de «una por usuario» (D7)."""
        return self.status in ACTIVE_STATUSES

    def expires_at(self) -> datetime:
        return self.created_at + TEXT_LIFETIME

    def is_visible(self, now: datetime) -> bool:
        """Se puede consultar: ni entregada, ni cancelada, ni caducada."""
        return (
            self.delivered_at is None
            and self.status is not TranscriptionStatus.CANCELLED
            and now < self.expires_at()
        )

    def start(self) -> Self:
        self._require({TranscriptionStatus.QUEUED})
        return replace(self, status=TranscriptionStatus.RUNNING)

    def complete(self, text: str, now: datetime) -> Self:
        self._require({TranscriptionStatus.RUNNING})
        return replace(self, status=TranscriptionStatus.DONE, text=text, finished_at=now)

    def fail(self, failure: TranscriptionFailure, now: datetime) -> Self:
        self._require(ACTIVE_STATUSES)
        return replace(self, status=TranscriptionStatus.FAILED, failure=failure, finished_at=now)

    def cancel(self, now: datetime) -> Self:
        """Cancelada en cola o en curso: libera el hueco y lo que salga se descarta."""
        self._require(ACTIVE_STATUSES)
        return replace(self, status=TranscriptionStatus.CANCELLED, finished_at=now)

    def deliver(self, now: datetime) -> Self:
        """Entregada: el texto se borra (RF-VO-03) y ya no se vuelve a encontrar."""
        self._require(_FINISHED)
        if self.delivered_at is not None:
            raise TranscriptionStateError("La transcripción ya se entregó.")
        return replace(self, text=None, delivered_at=now)

    def _require(self, allowed: frozenset[TranscriptionStatus] | set[TranscriptionStatus]) -> None:
        if self.status not in allowed:
            msg = f"La transcripción está en «{self.status.value}»."
            raise TranscriptionStateError(msg)
