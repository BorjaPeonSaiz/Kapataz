"""El usuario acepta el aviso de IA (RNF-01, ``docs/11`` §4.1).

Es de la persona y no de la cuenta: vale también en su demostración. Aceptar
otra vez la misma versión no cambia la fecha.
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.ai_notice import AI_NOTICE_VERSION, AiNoticeAcceptance
from kapataz.domain.accounts.errors import AiNoticeChangedError
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.clock import Clock


class AcceptAiNotice:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, user: AuthenticatedUser, version: str) -> None:
        """``version`` es la del texto que ha visto: una pestaña vieja no acepta el nuevo."""
        if version != AI_NOTICE_VERSION:
            raise AiNoticeChangedError("El aviso de IA ha cambiado.")
        if not user.ai_notice_pending:
            return
        async with self._uow_factory() as uow:
            await uow.accounts.accept_ai_notice(
                user.user_id, AiNoticeAcceptance(version, self._clock.now())
            )
            await uow.commit()
