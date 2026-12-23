"""Subir un audio dictado y encolar su transcripción (RF-VO-01, RF-VO-02, D2, D7).

Antes de encolar, en este orden y sin crear fichero ni fila si algo falla:

1. **El WAV** (``parse_wav``): WAV PCM de 16 bits, 16 kHz y un canal, de 0,5 a
   60 s y de 2 MiB como mucho (``test_llm10_audio_excesivo_rechazado``).
2. **Chat disponible** (D7): sin suscripción activa, con el límite de IA
   gastado, con el tope global o con el asistente caído no se transcribe,
   porque el texto no se podría enviar (``asistente-no-disponible``). Usa la
   misma admisión que el chat, con lecturas.
3. **Una en curso por usuario y tope diario de la cuenta** (D7), en la
   transacción. Antes se dan por fallidas las del usuario que llevan en cola o
   en curso más de 15 minutos: son de un worker que murió a mitad y ya no se
   podrían entregar. El tope es de la cuenta que paga y suma también su
   espacio de demostración, como el límite de IA (S9-03): si no, la
   demostración lo doblaría. Se suma con el tope bloqueado, para que dos
   subidas a la vez no pasen las dos.

El audio se guarda en el tmpfs antes de confirmar, para que el worker lo
encuentre en cuanto vea la tarea; si la transacción no se confirma, se borra.
Sin sitio en el tmpfs, ``AudioStorageFullError`` (503, S9-02) y nada creado.
El ritmo por minuto lo pone la ruta (``UserRateLimit``), como las decisiones.
"""

from datetime import datetime
from typing import Literal
from uuid import uuid4

from kapataz.application.ai_usage.chat_admission import ChatAdmission
from kapataz.application.errors import ApplicationError
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.speech import AudioStore
from kapataz.application.ports.structured_llm import GlobalLimitReachedError, LlmLimitReachedError
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.domain.accounts.model import AuthenticatedUser, demo_tenant_id
from kapataz.domain.clock import Clock
from kapataz.domain.speech.errors import TranscriptionInProgressError
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.quota import VoiceDailyQuota, voice_day_start
from kapataz.domain.speech.transcription import TEXT_LIFETIME, Transcription
from kapataz.domain.speech.wav import parse_wav

type UnavailableReason = Literal["limit_reached", "unavailable", "subscription_inactive"]


class AssistantUnavailableError(ApplicationError):
    """Sin chat no se transcribe (D7). ``reason`` dice a qué estado del chat pasa la SPA.

    - ``limit_reached``: la cuenta ha gastado su límite de IA; ``period_end``,
      cuándo se renueva.
    - ``unavailable``: el tope global o el modelo caído o sin configurar.
    - ``subscription_inactive``: la suscripción ha terminado (RN-12).
    """

    slug = "asistente-no-disponible"

    def __init__(self, reason: UnavailableReason, *, period_end: datetime | None = None) -> None:
        super().__init__("El asistente no está disponible.")
        self.reason: UnavailableReason = reason
        self.period_end = period_end


def _ensure_none_active(active: tuple[Transcription, ...]) -> None:
    if active:
        msg = "Ya hay una transcripción en curso."
        raise TranscriptionInProgressError(msg)


async def _audio_ms_today(uow: UnitOfWork, user: AuthenticatedUser, now: datetime) -> int:
    """El audio admitido hoy en la cuenta que paga y su demostración, con el tope bloqueado.

    Cada espacio se suma con el suyo fijado, como exige RLS; al terminar deja
    fijado otra vez el de la sesión.
    """
    account = user.paying_tenant_id
    await uow.transcriptions.lock_daily_quota(account)
    since = voice_day_start(now)
    used = 0
    for space in (account, demo_tenant_id(account)):
        await uow.set_tenant(space)
        used += await uow.transcriptions.audio_ms_since(since)
    await uow.set_tenant(user.tenant_id)
    return used


class StartTranscription:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        audio_store: AudioStore,
        subscriptions: SubscriptionPort,
        quota: VoiceDailyQuota,
        *,
        admission: ChatAdmission | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audio = audio_store
        self._subscriptions = subscriptions
        self._quota = quota
        self._admission = admission

    async def execute(self, user: AuthenticatedUser, content: bytes) -> Transcription:
        audio = parse_wav(content)
        await self._require_chat(user)
        now = self._clock.now()
        transcription = Transcription.queue(
            TranscriptionId(uuid4()), user.tenant_id, user.user_id, audio.duration_ms, now
        )
        saved = False
        try:
            async with self._uow_factory() as uow:
                await uow.set_tenant(user.tenant_id)
                await uow.transcriptions.fail_active_created_before(now - TEXT_LIFETIME, now)
                _ensure_none_active(await uow.transcriptions.active_for_user(user.user_id))
                used = await _audio_ms_today(uow, user, now)
                self._quota.check(used, audio.duration_ms, now)
                await uow.transcriptions.add(transcription)
                await uow.transcription_queue.enqueue(user.tenant_id, transcription.id)
                await self._audio.save(transcription.id, audio.content)
                saved = True
                await uow.commit()
        except BaseException:
            if saved:
                await self._audio.delete(transcription.id)
            raise
        return transcription

    async def _require_chat(self, user: AuthenticatedUser) -> None:
        if not await self._subscriptions.is_active(user.tenant_id):
            raise AssistantUnavailableError("subscription_inactive")
        if self._admission is None:
            return
        try:
            await self._admission.admit(user.tenant_id)
        except GlobalLimitReachedError:
            # Como en el chat: el tope global es «no disponible», no «tu límite».
            raise AssistantUnavailableError("unavailable") from None
        except LlmLimitReachedError as limit:
            raise AssistantUnavailableError("limit_reached", period_end=limit.period_end) from None
        except LlmUnavailableError:
            raise AssistantUnavailableError("unavailable") from None
