"""Respuesta del asistente en streaming (RF-CO-01, RNF-04, RN-11, ADR-006).

Fase 2.1 del Bloque 6: el turno lo hace el bucle del agente
(``AgentOrchestrator``), con historial, herramientas de lectura, trazas y la
contabilidad del uso (ADR-028). Este caso de uso comprueba antes todo lo que
puede fallar sin abrir el flujo (mensaje, suscripción y conversación), para
que llegue como respuesta HTTP normal y no como un evento a mitad.
"""

from collections.abc import AsyncIterator
from typing import Final

from kapataz.application.agent.events import AgentEvent
from kapataz.application.agent.orchestrator import AgentOrchestrator
from kapataz.application.errors import ApplicationError
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.domain.accounts.errors import SubscriptionInactiveError
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.ids import ConversationId

# El CHECK de ``conversation_messages`` admite 4000 caracteres del usuario (0017).
MAX_CHAT_MESSAGE_LENGTH: Final = 4000


class InvalidChatMessageError(ApplicationError):
    slug = "mensaje-no-valido"


class StreamChatReply:
    def __init__(self, orchestrator: AgentOrchestrator, subscriptions: SubscriptionPort) -> None:
        self._orchestrator = orchestrator
        self._subscriptions = subscriptions

    async def start(
        self,
        user: AuthenticatedUser,
        message: str,
        conversation_id: ConversationId | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """Comprueba el mensaje, la suscripción y la conversación; después, el flujo del turno.

        ``ConversationNotFoundError`` si la conversación no es del usuario. La
        seudonimización va ya dentro del flujo: si falla, llega como evento
        de error y no se envía nada.
        """
        if not 1 <= len(message) <= MAX_CHAT_MESSAGE_LENGTH or not message.strip():
            msg = f"El mensaje debe tener entre 1 y {MAX_CHAT_MESSAGE_LENGTH} caracteres."
            raise InvalidChatMessageError(msg)
        if not await self._subscriptions.is_active(user.tenant_id):
            raise SubscriptionInactiveError("Suscripción inactiva.")
        prepared = await self._orchestrator.prepare(user, message, conversation_id)
        return self._orchestrator.run(prepared)
