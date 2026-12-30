"""Listar, reabrir y borrar las conversaciones del chat (``docs/11`` §13.1, K21; ADR-030).

Cada una es del usuario que la escribió, en el espacio en el que la escribió:
la de otra cuenta, la de otro usuario y la que no existe dan el mismo error
(RN-10). No piden suscripción activa ni aceptar el aviso de IA: leer y borrar
lo propio no llama a Claude.

Al reabrir no están ni los pasos ni las fuentes de cada respuesta: la traza no
guarda textos (ADR-030). ``had_detail`` dice que los hubo, y la SPA lo explica.
"""

from dataclasses import dataclass, field
from typing import Final

from kapataz.application.ports.agent import (
    ConversationCursor,
    ConversationHistory,
    ConversationListItem,
    ConversationNotFoundError,
    MessageRole,
    PastMessage,
)
from kapataz.application.ports.pending_actions import ProposalRef
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.purge_expired_conversations import CONVERSATION_RETENTION
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.ids import ConversationId, PendingActionId
from kapataz.domain.clock import Clock

DEFAULT_PAGE_SIZE: Final = 30
MAX_PAGE_SIZE: Final = 100
# Lo que se enseña al reabrir. Al modelo le llegan muchos menos (``AgentLimits``).
MAX_SHOWN_MESSAGES: Final = 200


@dataclass(frozen=True, slots=True)
class ConversationPage:
    items: tuple[ConversationListItem, ...]
    next_cursor: ConversationCursor | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ShownMessage:
    """Un mensaje al reabrir. Sin texto si del turno solo quedó su propuesta."""

    role: MessageRole
    text: str = field(repr=False)
    proposal_id: PendingActionId | None = None
    had_detail: bool = False


@dataclass(frozen=True, slots=True)
class ReopenedConversation:
    """``truncated``: tiene mensajes más antiguos que no se enseñan."""

    id: ConversationId
    messages: tuple[ShownMessage, ...]
    truncated: bool


class ListConversations:
    def __init__(self, history: ConversationHistory, clock: Clock) -> None:
        self._history = history
        self._clock = clock

    async def execute(
        self,
        user: AuthenticatedUser,
        *,
        after: ConversationCursor | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> ConversationPage:
        if not 1 <= limit <= MAX_PAGE_SIZE:
            msg = f"Una página tiene de 1 a {MAX_PAGE_SIZE} conversaciones."
            raise ValueError(msg)
        rows = await self._history.page(
            user.tenant_id,
            user.user_id,
            since=self._clock.now() - CONVERSATION_RETENTION,
            after=after,
            limit=limit + 1,
        )
        items = rows[:limit]
        return ConversationPage(items, items[-1].cursor if len(rows) > limit else None)


class GetConversation:
    def __init__(
        self, history: ConversationHistory, uow_factory: UnitOfWorkFactory, clock: Clock
    ) -> None:
        self._history = history
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(
        self, user: AuthenticatedUser, conversation_id: ConversationId
    ) -> ReopenedConversation:
        past = await self._history.past_messages(
            user.tenant_id,
            user.user_id,
            conversation_id,
            since=self._clock.now() - CONVERSATION_RETENTION,
            limit=MAX_SHOWN_MESSAGES + 1,
        )
        # Sin mensajes en plazo está vencida, aunque aún no haya pasado el borrado diario.
        if not past:
            raise ConversationNotFoundError("La conversación no existe.")
        async with self._uow_factory() as uow:
            await uow.set_tenant(user.tenant_id)
            proposals = await uow.pending_actions.of_conversation(conversation_id)
        shown = past[-MAX_SHOWN_MESSAGES:]
        return ReopenedConversation(
            conversation_id, _with_proposals(shown, proposals), len(past) > len(shown)
        )


class DeleteConversation:
    def __init__(self, history: ConversationHistory) -> None:
        self._history = history

    async def execute(self, user: AuthenticatedUser, conversation_id: ConversationId) -> None:
        if not await self._history.delete(user.tenant_id, user.user_id, conversation_id):
            raise ConversationNotFoundError("La conversación no existe.")


def _with_proposals(
    messages: tuple[PastMessage, ...], proposals: tuple[ProposalRef, ...]
) -> tuple[ShownMessage, ...]:
    """Cada propuesta, con la respuesta de su turno.

    La de un turno cortado no tiene respuesta guardada: va sola, en el momento en que se hizo.
    """
    by_run = {proposal.agent_run_id: proposal for proposal in proposals}
    answered = {message.agent_run_id for message in messages}
    alone = [
        proposal
        for proposal in proposals
        if proposal.agent_run_id not in answered and proposal.created_at >= messages[0].created_at
    ]
    shown: list[ShownMessage] = []
    for message in messages:
        while alone and alone[0].created_at < message.created_at:
            shown.append(_alone(alone.pop(0)))
        proposal = by_run.get(message.agent_run_id) if message.agent_run_id else None
        shown.append(
            ShownMessage(
                role=message.role,
                text=message.content,
                proposal_id=None if proposal is None else proposal.id,
                had_detail=message.consulted,
            )
        )
    return (*shown, *(_alone(proposal) for proposal in alone))


def _alone(proposal: ProposalRef) -> ShownMessage:
    return ShownMessage(role=MessageRole.ASSISTANT, text="", proposal_id=proposal.id)
