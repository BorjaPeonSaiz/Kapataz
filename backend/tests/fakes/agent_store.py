"""Conversaciones y trazas del agente en memoria: gemelo de ``PostgresAgentStore`` (ADR-008).

Separa las cuentas como RLS: cada operación filtra por ``tenant_id``. Guarda
lo mismo que la base de datos para que las pruebas comprueben que la traza
no lleva texto.
"""

from dataclasses import dataclass, field, replace
from datetime import datetime

from kapataz.application.ports.agent import (
    AgentRunRecord,
    AgentStepRecord,
    ConversationCursor,
    ConversationListItem,
    MessageRole,
    PastMessage,
    StoredMessage,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.tools import TOOL_CATALOG, ToolKind, ToolName
from kapataz.domain.assistant.trace import AgentRunOutcome

MAX_USER_MESSAGE = 4000
MAX_MESSAGE = 20000


@dataclass(slots=True)
class StoredConversation:
    tenant_id: TenantId
    user_id: UserId
    created_at: datetime
    last_message_at: datetime
    messages: list[tuple[StoredMessage, AgentRunId | None]] = field(default_factory=list)
    # La hora de cada mensaje, en el mismo orden.
    written_at: list[datetime] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class FinishedRun:
    model: str | None
    effort: str | None
    iterations: int
    outcome: AgentRunOutcome
    finished_at: datetime


@dataclass(slots=True)
class StoredRun:
    record: AgentRunRecord
    finished: FinishedRun | None = None


class InMemoryAgentStore:
    def __init__(self) -> None:
        self.conversations: dict[ConversationId, StoredConversation] = {}
        self.runs: dict[AgentRunId, StoredRun] = {}
        self.steps: list[AgentStepRecord] = []

    async def create(
        self, tenant_id: TenantId, user_id: UserId, conversation_id: ConversationId, *, at: datetime
    ) -> None:
        if conversation_id in self.conversations:
            msg = "La conversación ya existe."
            raise ValueError(msg)
        self.conversations[conversation_id] = StoredConversation(tenant_id, user_id, at, at)

    async def recent_messages(
        self, tenant_id: TenantId, user_id: UserId, conversation_id: ConversationId, *, limit: int
    ) -> tuple[StoredMessage, ...] | None:
        conversation = self.conversations.get(conversation_id)
        if conversation is None or (conversation.tenant_id, conversation.user_id) != (
            tenant_id,
            user_id,
        ):
            return None
        return tuple(message for message, _ in conversation.messages[-limit:])

    async def append(
        self,
        tenant_id: TenantId,
        conversation_id: ConversationId,
        *,
        role: MessageRole,
        content: str,
        agent_run_id: AgentRunId | None,
        at: datetime,
    ) -> None:
        conversation = self.conversations.get(conversation_id)
        if conversation is None or conversation.tenant_id != tenant_id:
            msg = "La conversación no existe en esta cuenta."
            raise LookupError(msg)
        # Los CHECK de la 0017.
        limit = MAX_USER_MESSAGE if role is MessageRole.USER else MAX_MESSAGE
        if not content.strip() or len(content) > limit:
            msg = "Mensaje vacío o demasiado largo."
            raise ValueError(msg)
        if role is MessageRole.USER and agent_run_id is not None:
            msg = "Un mensaje del usuario no lleva turno del agente."
            raise ValueError(msg)
        if agent_run_id is not None and agent_run_id not in self.runs:
            msg = "El turno no existe."
            raise LookupError(msg)
        conversation.messages.append((StoredMessage(role, content), agent_run_id))
        conversation.written_at.append(at)
        conversation.last_message_at = max(conversation.last_message_at, at)

    async def page(
        self,
        tenant_id: TenantId,
        user_id: UserId,
        *,
        since: datetime,
        after: ConversationCursor | None,
        limit: int,
    ) -> tuple[ConversationListItem, ...]:
        found = []
        for conversation_id, conversation in self.conversations.items():
            if (conversation.tenant_id, conversation.user_id) != (tenant_id, user_id):
                continue
            alive = [
                message.content
                for (message, _), at in zip(
                    conversation.messages, conversation.written_at, strict=True
                )
                if at >= since
            ]
            if alive:
                last = conversation.last_message_at
                found.append(ConversationListItem(conversation_id, last, alive[0]))
        found.sort(key=lambda item: (item.last_message_at, item.id), reverse=True)
        if after is not None:
            seen = (after.last_message_at, after.id)
            found = [item for item in found if (item.last_message_at, item.id) < seen]
        return tuple(found[:limit])

    async def past_messages(
        self,
        tenant_id: TenantId,
        user_id: UserId,
        conversation_id: ConversationId,
        *,
        since: datetime,
        limit: int,
    ) -> tuple[PastMessage, ...] | None:
        if await self.recent_messages(tenant_id, user_id, conversation_id, limit=1) is None:
            return None
        conversation = self.conversations[conversation_id]
        consulted = {
            step.agent_run_id
            for step in self.steps
            if step.valid and step.tool and TOOL_CATALOG[step.tool].kind is ToolKind.READ
        }
        past = [
            PastMessage(
                role=message.role,
                content=message.content,
                created_at=at,
                agent_run_id=run_id,
                consulted=run_id in consulted,
            )
            for (message, run_id), at in zip(
                conversation.messages, conversation.written_at, strict=True
            )
            if at >= since
        ]
        return tuple(past[-limit:])

    async def delete(
        self, tenant_id: TenantId, user_id: UserId, conversation_id: ConversationId
    ) -> bool:
        if await self.recent_messages(tenant_id, user_id, conversation_id, limit=1) is None:
            return False
        del self.conversations[conversation_id]
        return True

    async def start_run(self, run: AgentRunRecord) -> None:
        conversation = self.conversations.get(run.conversation_id)
        if conversation is None or conversation.tenant_id != run.tenant_id:
            msg = "La conversación no existe en esta cuenta."
            raise LookupError(msg)
        self.runs[run.id] = StoredRun(run)

    async def add_step(self, step: AgentStepRecord) -> None:
        run = self.runs.get(step.agent_run_id)
        if run is None or run.record.tenant_id != step.tenant_id:
            msg = "El turno no existe en esta cuenta."
            raise LookupError(msg)
        if step.valid is not True and step.parameters:
            msg = "Solo una llamada válida guarda parámetros (CHECK de la 0017)."
            raise ValueError(msg)
        if any(
            (s.agent_run_id, s.position) == (step.agent_run_id, step.position) for s in self.steps
        ):
            msg = "Posición repetida en la traza."
            raise ValueError(msg)
        self.steps.append(replace(step, parameters=dict(step.parameters)))

    async def finish_run(
        self,
        tenant_id: TenantId,
        run_id: AgentRunId,
        *,
        model: str | None,
        effort: str | None,
        iterations: int,
        outcome: AgentRunOutcome,
        at: datetime,
    ) -> None:
        run = self.runs.get(run_id)
        if run is None or run.record.tenant_id != tenant_id or run.finished is not None:
            return
        run.finished = FinishedRun(
            model, effort, iterations, outcome, max(at, run.record.started_at)
        )

    async def count_tool_calls(
        self, tenant_id: TenantId, tool: ToolName, *, since: datetime
    ) -> int:
        return sum(
            1
            for step in self.steps
            if step.tenant_id == tenant_id
            and step.tool is tool
            and step.allowed
            and step.valid is True
            and step.started_at >= since
        )

    async def suspicious_result_seen(
        self, tenant_id: TenantId, conversation_id: ConversationId
    ) -> bool:
        return any(
            step.suspicious
            and step.tenant_id == tenant_id
            and self.runs[step.agent_run_id].record.conversation_id == conversation_id
            for step in self.steps
        )

    # --- Para las pruebas ---------------------------------------------------

    def messages(self, conversation_id: ConversationId) -> list[StoredMessage]:
        return [message for message, _ in self.conversations[conversation_id].messages]

    def only_run(self) -> StoredRun:
        (run,) = self.runs.values()
        return run
