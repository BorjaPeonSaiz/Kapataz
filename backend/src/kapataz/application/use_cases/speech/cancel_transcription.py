"""Cancelar una transcripción en cola o en curso (V6, ``docs/09-diseno-voz.md`` §2).

En cola, el worker la encuentra cancelada y no la transcribe; en curso, el
resultado se descarta. En los dos casos libera el hueco de «una en curso por
usuario» al momento. Si ya había terminado, se da por entregada: el usuario
no la quiere y el texto se borra igual (RF-VO-03).

Al cancelar una en cola o en curso, el audio se borra en el momento, tras
confirmar (S9-02): si no, ocuparía el tmpfs común hasta que el worker llegara
a ella, y con el worker caído, hasta el barrido. Es seguro aunque esté en
curso: si el worker aún no lo ha leído, la da por fallida, y ``_finish``
descarta el resultado porque ya está cancelada.
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.speech import AudioStore
from kapataz.application.use_cases.speech.get_transcription import visible_transcription
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.clock import Clock
from kapataz.domain.speech.ids import TranscriptionId


class CancelTranscription:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, audio_store: AudioStore
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audio = audio_store

    async def execute(self, user: AuthenticatedUser, transcription_id: TranscriptionId) -> None:
        async with self._uow_factory() as uow:
            await uow.set_tenant(user.tenant_id)
            transcription = await visible_transcription(uow, user, transcription_id, self._clock)
            now = self._clock.now()
            was_active = transcription.is_active
            if was_active:
                await uow.transcriptions.save(transcription.cancel(now))
            else:
                await uow.transcriptions.save(transcription.deliver(now))
            await uow.commit()
        if was_active:
            await self._audio.delete(transcription_id)
