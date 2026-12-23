"""Tope diario de audio de una cuenta (D7, T-43, ADR-011).

El día es el de España (``spain_time``): el tope se renueva a las 00:00 de
Madrid. Cuenta la duración de cada audio admitido ese día, también el de las
transcripciones canceladas o fallidas: el audio ya se subió y ocupó la cola,
y así cancelar no sirve para saltarse el tope.

La cuenta es la que paga: su espacio de demostración gasta el mismo tope
(S9-03). Qué audio se suma lo decide ``StartTranscription``.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from kapataz.domain.spain_time import SPAIN_TIMEZONE
from kapataz.domain.speech.errors import VoiceDailyLimitReachedError


def voice_day_start(now: datetime) -> datetime:
    """Las 00:00 en España del día de ``now``."""
    if now.tzinfo is None:
        msg = "La hora necesita zona horaria para saber su día en España."
        raise ValueError(msg)
    return now.astimezone(SPAIN_TIMEZONE).replace(hour=0, minute=0, second=0, microsecond=0)


def voice_day_end(now: datetime) -> datetime:
    """Las 00:00 en España del día siguiente: cuando se renueva el tope.

    Se suma un día a la fecha y no 24 horas, para que el cambio de hora no
    lo mueva.
    """
    start = voice_day_start(now)
    following = start.date() + timedelta(days=1)
    return datetime(following.year, following.month, following.day, tzinfo=SPAIN_TIMEZONE)


@dataclass(frozen=True, slots=True)
class VoiceDailyQuota:
    """Segundos de audio que admite cada cuenta al día."""

    seconds: int

    def __post_init__(self) -> None:
        if self.seconds < 1:
            raise ValueError("El tope diario de audio es positivo.")

    def check(self, used_ms: int, incoming_ms: int, now: datetime) -> None:
        """``VoiceDailyLimitReachedError`` si el audio nuevo no cabe en lo que queda del día."""
        if used_ms + incoming_ms > self.seconds * 1000:
            raise VoiceDailyLimitReachedError(
                "La cuenta ha llegado al tope diario de audio.", resets_at=voice_day_end(now)
            )
