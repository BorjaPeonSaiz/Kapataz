"""Respuesta del asistente en streaming (RF-CO-01, RNF-04, RN-11, ADR-006).

Fase 2.1 del Bloque 6: el turno lo hace el bucle del agente
(``AgentOrchestrator``), con historial, herramientas de lectura, trazas y la
contabilidad del uso (ADR-028). Este caso de uso comprueba antes todo lo que
puede fallar sin abrir el flujo (mensaje, suscripción y conversación), para
que llegue como respuesta HTTP normal y no como un evento a mitad.

Fase 2.2: al terminar el turno, después de sus fuentes, añade el uso de IA de
la cuenta en el mes (``UsageStatus``, ADR-028), para el aviso del 80 %. Si no
se puede leer, el turno termina igual, sin ese evento: la respuesta ya está.

Fase 2.4 (S6-04): antes de abrir el turno, la admisión (``ChatAdmission``)
comprueba con lecturas que la primera petición al modelo podrá salir: el
interruptor, la ruta con modelo, el límite de la cuenta y el tope global.
Si no, el flujo es solo el error, sin guardar el mensaje, sin traza y sin
seudonimizar nada: una cuenta sin cupo no gasta CPU ni escribe. El error
llega como el evento ``error`` de siempre (``limit_reached`` o
``unavailable``), y la SPA devuelve el mensaje al campo de texto.
"""

import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from typing import Final

from kapataz.application.agent.events import AgentEvent, TurnFinished
from kapataz.application.agent.orchestrator import AgentOrchestrator
from kapataz.application.ai_usage.chat_admission import ChatAdmission
from kapataz.application.ai_usage.monthly_usage import MonthlyUsageReader
from kapataz.application.errors import ApplicationError
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.domain.accounts.errors import SubscriptionInactiveError
from kapataz.domain.accounts.model import AuthenticatedUser, TenantId
from kapataz.domain.assistant.ids import ConversationId

_log = logging.getLogger(__name__)

# El CHECK de ``conversation_messages`` admite 4000 caracteres del usuario (0017).
MAX_CHAT_MESSAGE_LENGTH: Final = 4000


class InvalidChatMessageError(ApplicationError):
    slug = "mensaje-no-valido"


class StreamChatReply:
    def __init__(
        self,
        orchestrator: AgentOrchestrator,
        subscriptions: SubscriptionPort,
        usage: MonthlyUsageReader | None = None,
        *,
        admission: ChatAdmission | None = None,
    ) -> None:
        self._orchestrator = orchestrator
        self._subscriptions = subscriptions
        self._usage = usage
        self._admission = admission

    async def start(
        self,
        user: AuthenticatedUser,
        message: str,
        conversation_id: ConversationId | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """Comprueba el mensaje, la suscripción y la conversación; después, el flujo del turno.

        ``ConversationNotFoundError`` si la conversación no es del usuario. La
        seudonimización va ya dentro del flujo: si falla, llega como evento
        de error y no se envía nada. Si la admisión no deja empezar el
        turno, el flujo es solo su error (ver el docstring del módulo).
        """
        if not 1 <= len(message) <= MAX_CHAT_MESSAGE_LENGTH or not message.strip():
            msg = f"El mensaje debe tener entre 1 y {MAX_CHAT_MESSAGE_LENGTH} caracteres."
            raise InvalidChatMessageError(msg)
        if not await self._subscriptions.is_active(user.tenant_id):
            raise SubscriptionInactiveError("Suscripción inactiva.")
        prepared = await self._orchestrator.prepare(user, message, conversation_id)
        if self._admission is not None:
            try:
                await self._admission.admit(user.tenant_id)
            except LlmUnavailableError as error:
                return _refused(error)
        return self._with_usage(user.tenant_id, self._orchestrator.run(prepared))

    async def _with_usage(
        self, tenant_id: TenantId, events: AsyncGenerator[AgentEvent]
    ) -> AsyncGenerator[AgentEvent]:
        # aclosing: si el cliente se va, el turno se cierra a la vez (su traza).
        async with aclosing(events) as turn:
            async for event in turn:
                yield event
                if isinstance(event, TurnFinished) and self._usage is not None:
                    try:
                        status = await self._usage.status(tenant_id)
                    except Exception as error:  # noqa: BLE001 - el turno ya ha respondido
                        _log.warning("uso_de_ia_no_leido tipo=%s", type(error).__name__)
                        continue
                    yield status


async def _refused(error: LlmUnavailableError) -> AsyncGenerator[AgentEvent]:
    """Un turno que no empieza: su flujo no tiene eventos y lanza el error de la admisión."""
    nothing: tuple[AgentEvent, ...] = ()
    for event in nothing:
        yield event
    raise error
