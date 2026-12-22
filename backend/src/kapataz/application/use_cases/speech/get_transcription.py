"""Consultar una transcripción y, si ha terminado, entregarla una sola vez (D4, RF-VO-03).

El navegador pregunta cada segundo. En cola o en curso se responde el estado.
Terminada o fallida, se entrega y en la misma transacción se borra el texto:
la consulta siguiente ya no la encuentra. Tampoco se encuentra una de otra
cuenta o de otro usuario, una cancelada ni una de hace más de 15 minutos: no
se distingue por qué (RN-10).
"""

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.clock import Clock
from kapataz.domain.speech.errors import TranscriptionNotFoundError
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.transcription import Transcription


async def visible_transcription(
    uow: UnitOfWork, user: AuthenticatedUser, transcription_id: TranscriptionId, clock: Clock
) -> Transcription:
    """La transcripción del usuario, bloqueada, si aún se puede consultar."""
    transcription = await uow.transcriptions.get_for_update(transcription_id)
    if (
        transcription is None
        or transcription.user_id != user.user_id
        or not transcription.is_visible(clock.now())
    ):
        msg = "La transcripción no existe."
        raise TranscriptionNotFoundError(msg)
    return transcription


class GetTranscription:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(
        self, user: AuthenticatedUser, transcription_id: TranscriptionId
    ) -> Transcription:
        """La transcripción tal como estaba; si ha terminado, queda entregada y sin texto."""
        async with self._uow_factory() as uow:
            await uow.set_tenant(user.tenant_id)
            transcription = await visible_transcription(uow, user, transcription_id, self._clock)
            if transcription.is_active:
                return transcription
            await uow.transcriptions.save(transcription.deliver(self._clock.now()))
            await uow.commit()
        return transcription
