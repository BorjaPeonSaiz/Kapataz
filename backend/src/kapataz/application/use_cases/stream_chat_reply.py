"""Respuesta del asistente en streaming (RF-CO-01, RN-11, ADR-030).

Fase 2.0 del Bloque 6: un solo mensaje, sin historial ni herramientas. El
mensaje se seudonimiza con el diccionario de la cuenta antes de llegar a
``LlmPort`` (si falla, no se envía nada) y la respuesta se restituye mientras
llega, también con un seudónimo partido entre dos trozos. El bucle del agente
(fase 2.1) sustituye este caso de uso y añade el historial, las herramientas,
las trazas y la contabilidad del uso (ADR-028).
"""

from collections.abc import AsyncIterator
from typing import Final

from kapataz.application.agent.prompts import chat_prompt
from kapataz.application.errors import ApplicationError
from kapataz.application.interpretation.account_dictionary import AccountDictionarySource
from kapataz.application.ports.llm import (
    ChatFinished,
    ChatRequest,
    LlmPort,
    TextDelta,
    ToolCallRequested,
)
from kapataz.application.ports.pseudonymizer import AliasTable, PseudonymizerPort, StreamRestorer
from kapataz.application.ports.structured_llm import LlmInvalidOutputError, LlmRoute
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.domain.accounts.errors import SubscriptionInactiveError
from kapataz.domain.accounts.model import AuthenticatedUser, TenantId

MAX_CHAT_MESSAGE_LENGTH = 4000
# Tope de salida de una respuesta, con el pensamiento adaptativo incluido.
# Provisional: la fase 3 del Bloque 6 lo fija con la evaluación (ADR-005).
CHAT_MAX_OUTPUT_TOKENS: Final = 4000


class InvalidChatMessageError(ApplicationError):
    slug = "mensaje-no-valido"


class StreamChatReply:
    def __init__(
        self,
        llm: LlmPort,
        pseudonymizer: PseudonymizerPort,
        dictionaries: AccountDictionarySource,
        subscriptions: SubscriptionPort,
    ) -> None:
        self._llm = llm
        self._pseudonymizer = pseudonymizer
        self._dictionaries = dictionaries
        self._subscriptions = subscriptions

    async def start(self, user: AuthenticatedUser, message: str) -> AsyncIterator[str]:
        """Comprueba todo lo que puede fallar antes de abrir el stream.

        Así un error de permisos llega como respuesta HTTP normal y no como un
        evento a mitad de la conversación. La seudonimización va ya dentro del
        stream: si falla, llega como evento de error y no se envía nada.
        """
        if not 1 <= len(message) <= MAX_CHAT_MESSAGE_LENGTH or not message.strip():
            msg = f"El mensaje debe tener entre 1 y {MAX_CHAT_MESSAGE_LENGTH} caracteres."
            raise InvalidChatMessageError(msg)
        if not await self._subscriptions.is_active(user.tenant_id):
            raise SubscriptionInactiveError("Suscripción inactiva.")
        return self._reply(user.tenant_id, message)

    async def _reply(self, tenant_id: TenantId, message: str) -> AsyncIterator[str]:
        # La tabla de equivalencias es de esta petición y nunca se guarda (ADR-030).
        aliases = AliasTable()
        dictionary = await self._dictionaries.for_tenant(tenant_id)
        sanitized = await self._pseudonymizer.pseudonymize(
            message, dictionary=dictionary, aliases=aliases
        )
        request = ChatRequest(
            route=LlmRoute.CHAT,
            system=chat_prompt(),
            tools=(),
            history=(),
            message=sanitized,
            max_output_tokens=CHAT_MAX_OUTPUT_TOKENS,
        )
        restorer = StreamRestorer(aliases)
        async for event in self._llm.stream_chat(request):
            match event:
                case TextDelta(text=text):
                    if chunk := restorer.feed(text):
                        yield chunk
                case ToolCallRequested():
                    # No se ofrece ninguna herramienta: una llamada no cuadra.
                    msg = "El modelo ha pedido una herramienta que no se le ofreció."
                    raise LlmInvalidOutputError(msg)
                case ChatFinished():
                    if tail := restorer.flush():
                        yield tail
