"""Transcribir un audio en el worker de la voz, ``kapataz-voz`` (ADR-011, ADR-026).

La tarea trae solo la cuenta y el id de la transcripción. En tres pasos:

1. En una transacción con la cuenta fijada, la pasa de ``queued`` a
   ``running``. Si ya no está en cola (cancelada, o ya dada por fallida),
   no se transcribe. Si ya estaba en curso, es que el worker murió a mitad
   y la tarea atascada se ha vuelto a encolar: queda fallida.
2. Fuera de la transacción, lee el audio del tmpfs y llama a Whisper con el
   vocabulario de oficio como prompt inicial (RF-VO-04), con su tiempo máximo.
3. En otra transacción, guarda el texto o el motivo del fallo. Si mientras
   tanto el usuario la ha cancelado, el resultado se descarta.

**El audio se borra siempre**, en el ``finally``, haya ido bien o mal
(RF-VO-03). Por eso no hay reintentos (V8): un fallo deja la transcripción
fallida y el usuario vuelve a dictar.

Un resultado vacío o que solo es una alucinación conocida es
``no-se-ha-entendido``; cualquier otro fallo, ``fallo-de-transcripcion``. El
resultado de vuelta lleva solo estados, tiempos y el tipo de un error: nunca
el texto, que no va a los logs (ADR-015).
"""

import asyncio
import time
from dataclasses import dataclass
from typing import Final

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.speech import (
    AudioStore,
    StoredAudioNotFoundError,
    TranscriptionFailedError,
    TranscriptionPort,
)
from kapataz.application.use_cases.speech.hallucinations import is_not_understood
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.clock import Clock
from kapataz.domain.errors import DomainError
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.transcription import (
    MAX_TEXT_LENGTH,
    Transcription,
    TranscriptionFailure,
    TranscriptionStatus,
)
from kapataz.domain.speech.wav import WavAudio, parse_wav

# Provisional hasta medir el modelo en la fase 2.2 (ADR-026, «Precisiones del
# Bloque 9»). RNF-14 pide 15 s para 30 s de audio: 120 s solo se agotan si
# algo se ha colgado.
DEFAULT_TIMEOUT_SECONDS: Final = 120.0


@dataclass(frozen=True, slots=True)
class TranscriptionRun:
    """Lo que se registra de una ejecución: sin texto."""

    # Estado final guardado; ``None`` si no se ha transcrito (ya no estaba en cola).
    status: TranscriptionStatus | None
    failure: TranscriptionFailure | None = None
    # Terminó, pero el usuario la había cancelado: no se guardó nada.
    discarded: bool = False
    duration_ms: int | None = None
    transcribe_ms: int | None = None
    error_type: str | None = None


@dataclass(frozen=True, slots=True)
class _Outcome:
    text: str | None
    failure: TranscriptionFailure | None
    transcribe_ms: int | None
    error_type: str | None = None


class RunTranscription:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        audio_store: AudioStore,
        transcriber: TranscriptionPort,
        prompt: str,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audio = audio_store
        self._transcriber = transcriber
        self._prompt = prompt
        self._timeout = timeout_seconds

    async def execute(
        self, tenant_id: TenantId, transcription_id: TranscriptionId
    ) -> TranscriptionRun:
        try:
            started = await self._start(tenant_id, transcription_id)
            if started is None:
                return TranscriptionRun(status=None)
            outcome = await self._transcribe(started)
            return await self._finish(tenant_id, started, outcome)
        finally:
            await self._audio.delete(transcription_id)

    async def _start(
        self, tenant_id: TenantId, transcription_id: TranscriptionId
    ) -> Transcription | None:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            transcription = await uow.transcriptions.get_for_run(transcription_id)
            if transcription is None or not transcription.is_active:
                return None
            if transcription.status is TranscriptionStatus.RUNNING:
                # Sin reintentos, solo se vuelve a ejecutar si el worker murió a
                # mitad (tarea atascada): el audio puede no estar ya. Se da por
                # fallida para liberar el hueco del usuario al momento.
                await uow.transcriptions.save_run(
                    transcription.fail(TranscriptionFailure.FAILED, self._clock.now())
                )
                await uow.commit()
                return None
            running = transcription.start()
            await uow.transcriptions.save_run(running)
            await uow.commit()
        return running

    async def _transcribe(self, transcription: Transcription) -> _Outcome:
        try:
            content = await self._audio.read(transcription.id)
        except StoredAudioNotFoundError:
            return _Outcome(None, TranscriptionFailure.FAILED, None, "StoredAudioNotFoundError")
        try:
            # El worker no se fía del tmpfs: lo que llega a Whisper vuelve a
            # pasar por las mismas comprobaciones que la subida (S9-06).
            audio = parse_wav(content)
        except DomainError as error:
            return _Outcome(None, TranscriptionFailure.FAILED, None, type(error).__name__)
        return await self._call_whisper(audio)

    async def _call_whisper(self, audio: WavAudio) -> _Outcome:
        started = time.perf_counter()

        def elapsed_ms() -> int:
            return round((time.perf_counter() - started) * 1000)

        try:
            async with asyncio.timeout(self._timeout):
                text = (await self._transcriber.transcribe(audio, prompt=self._prompt)).strip()
        except TimeoutError:
            return _Outcome(None, TranscriptionFailure.FAILED, elapsed_ms(), "TimeoutError")
        except TranscriptionFailedError:
            return _Outcome(None, TranscriptionFailure.FAILED, elapsed_ms(), "TranscriptionFailed")
        except Exception as error:  # noqa: BLE001 - cualquier fallo de Whisper deja la transcripción fallida
            return _Outcome(None, TranscriptionFailure.FAILED, elapsed_ms(), type(error).__name__)
        if is_not_understood(text):
            return _Outcome(None, TranscriptionFailure.NOT_UNDERSTOOD, elapsed_ms())
        if len(text) > MAX_TEXT_LENGTH:
            return _Outcome(None, TranscriptionFailure.FAILED, elapsed_ms(), "TextTooLong")
        return _Outcome(text, None, elapsed_ms())

    async def _finish(
        self, tenant_id: TenantId, started: Transcription, outcome: _Outcome
    ) -> TranscriptionRun:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.transcriptions.get_for_run(started.id)
            if current is None or current.status is not TranscriptionStatus.RUNNING:
                return TranscriptionRun(
                    status=None if current is None else current.status,
                    discarded=True,
                    duration_ms=started.duration_ms,
                    transcribe_ms=outcome.transcribe_ms,
                    error_type=outcome.error_type,
                )
            now = self._clock.now()
            if outcome.failure is None and outcome.text is not None:
                finished = current.complete(outcome.text, now)
            else:
                finished = current.fail(outcome.failure or TranscriptionFailure.FAILED, now)
            await uow.transcriptions.save_run(finished)
            await uow.commit()
        return TranscriptionRun(
            status=finished.status,
            failure=finished.failure,
            duration_ms=started.duration_ms,
            transcribe_ms=outcome.transcribe_ms,
            error_type=outcome.error_type,
        )
