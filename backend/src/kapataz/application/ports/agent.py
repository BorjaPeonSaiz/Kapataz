"""Conversaciones del chat y trazas del agente (migración 0017, ADR-006, ADR-030, RF-CO-07).

Tres puertos, con el mismo adaptador en PostgreSQL (``PostgresAgentStore``):

- **``ConversationStore``**: la conversación con su **texto real** (nombres y
  domicilios de clientes), con RLS y 90 días de retención. Sirve para
  mostrarla y para reconstruir en cada turno la tabla de equivalencias, que
  nunca se guarda (ADR-030).
- **``ConversationHistory``**: las mismas conversaciones para quien las
  escribió: listarlas, reabrirlas y borrarlas (``docs/11`` §13.1, K21).
- **``AgentTraceStore``**: un turno del agente (``agent_runs``) y cada llamada
  a una herramienta (``agent_steps``), **sin ningún texto**: ni mensajes, ni
  resultados, ni la tabla de equivalencias. Los parámetros pasan antes por
  ``traced_arguments`` del dominio.

Cada operación es su propia transacción, con la cuenta fijada (ADR-024). La
cuenta y el usuario son siempre los de la sesión, nunca un dato del modelo ni
del cliente. Las horas las pone quien llama, con su ``Clock``.
"""

__all__ = [
    "AgentRunRecord",
    "AgentStepRecord",
    "AgentStore",
    "AgentTraceStore",
    "ConversationCursor",
    "ConversationHistory",
    "ConversationListItem",
    "ConversationNotFoundError",
    "ConversationStore",
    "MessageRole",
    "PastMessage",
    "StoredMessage",
]

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from kapataz.application.errors import ApplicationError
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.policy import AgentRoute
from kapataz.domain.assistant.tools import ToolName, TracedValue
from kapataz.domain.assistant.trace import AgentRunOutcome


class ConversationNotFoundError(ApplicationError):
    """La conversación no existe, es de otro usuario o ya se borró. No dice cuál de las tres."""

    slug = "conversacion-no-encontrada"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True, slots=True)
class StoredMessage:
    """Un mensaje guardado, con su texto real. Nunca en un log."""

    role: MessageRole
    content: str = field(repr=False)


class ConversationStore(Protocol):
    async def create(
        self, tenant_id: TenantId, user_id: UserId, conversation_id: ConversationId, *, at: datetime
    ) -> None:
        """Da de alta una conversación vacía del usuario."""
        ...

    async def recent_messages(
        self, tenant_id: TenantId, user_id: UserId, conversation_id: ConversationId, *, limit: int
    ) -> tuple[StoredMessage, ...] | None:
        """Los ``limit`` últimos mensajes, del más antiguo al más reciente.

        None si la conversación no es de ese usuario en esa cuenta (o no existe).
        """
        ...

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
        """Añade un mensaje al final y actualiza ``last_message_at``.

        Dos turnos a la vez en la misma conversación se ordenan: la fila de la
        conversación se bloquea hasta el final de la transacción.
        """
        ...


@dataclass(frozen=True, slots=True)
class ConversationCursor:
    """Posición en el listado, de la más reciente a la más antigua: la última vista."""

    last_message_at: datetime
    id: ConversationId


@dataclass(frozen=True, slots=True)
class ConversationListItem:
    """Una conversación en el listado. ``opening`` es el principio de su primer mensaje."""

    id: ConversationId
    last_message_at: datetime
    opening: str = field(repr=False)

    @property
    def cursor(self) -> ConversationCursor:
        return ConversationCursor(self.last_message_at, self.id)


@dataclass(frozen=True, slots=True, kw_only=True)
class PastMessage:
    """Un mensaje de una conversación que se reabre. ``consulted``: su turno usó consultas."""

    role: MessageRole
    content: str = field(repr=False)
    created_at: datetime
    agent_run_id: AgentRunId | None
    consulted: bool


class ConversationHistory(Protocol):
    """Las conversaciones de un usuario en una cuenta. ``since`` es el plazo de retención.

    El borrado periódico pasa una vez al día: lo vencido no se enseña mientras tanto.
    """

    async def page(
        self,
        tenant_id: TenantId,
        user_id: UserId,
        *,
        since: datetime,
        after: ConversationCursor | None,
        limit: int,
    ) -> tuple[ConversationListItem, ...]:
        """Las que tienen algún mensaje desde ``since``, de la más reciente a la más antigua."""
        ...

    async def past_messages(
        self,
        tenant_id: TenantId,
        user_id: UserId,
        conversation_id: ConversationId,
        *,
        since: datetime,
        limit: int,
    ) -> tuple[PastMessage, ...] | None:
        """Los ``limit`` últimos mensajes desde ``since``, del más antiguo al más reciente.

        None si la conversación no es de ese usuario en esa cuenta (o no existe).
        """
        ...

    async def delete(
        self, tenant_id: TenantId, user_id: UserId, conversation_id: ConversationId
    ) -> bool:
        """Borra la conversación con sus mensajes y sus propuestas; falso si no es suya.

        Las trazas (``agent_runs``), sin texto, se quedan sin la conversación.
        """
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentRunRecord:
    """Lo que se sabe de un turno al empezar. El modelo y el ``effort`` llegan al cerrarlo."""

    id: AgentRunId
    tenant_id: TenantId
    user_id: UserId
    conversation_id: ConversationId
    route: AgentRoute
    prompt_version: str
    prompt_hash: str
    started_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentStepRecord:
    """Una llamada del modelo a una herramienta (``agent_steps``), sin texto ni resultado.

    ``tool`` es el nombre del catálogo, o None si el modelo pidió algo que no
    existe (se guarda como ``desconocida``). ``valid`` es None si no se llegó a
    validar (no permitida); ``parameters``, lo que deja ``traced_arguments``,
    solo con la llamada permitida y válida.
    """

    tenant_id: TenantId
    agent_run_id: AgentRunId
    position: int
    iteration: int
    tool: ToolName | None
    allowed: bool
    valid: bool | None
    suspicious: bool
    parameters: dict[str, TracedValue]
    row_count: int | None
    duration_ms: int
    started_at: datetime


class AgentTraceStore(Protocol):
    async def start_run(self, run: AgentRunRecord) -> None: ...

    async def add_step(self, step: AgentStepRecord) -> None: ...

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
        """Cierra el turno. Un turno ya cerrado no cambia."""
        ...

    async def count_tool_calls(
        self, tenant_id: TenantId, tool: ToolName, *, since: datetime
    ) -> int:
        """Llamadas permitidas y válidas a ``tool`` en la cuenta desde ``since`` (S5-04)."""
        ...

    async def suspicious_result_seen(
        self, tenant_id: TenantId, conversation_id: ConversationId
    ) -> bool:
        """Si algún turno de la conversación recibió un resultado sospechoso (ADR-019, S6-06).

        Lo dice la traza (``agent_steps.suspicious``), que se queda aunque se
        borre el texto. Con eso, la restricción de escrituras dura toda la
        conversación y no solo el turno del resultado.
        """
        ...


class AgentStore(ConversationStore, ConversationHistory, AgentTraceStore, Protocol):
    """Los tres puertos con un mismo adaptador (``PostgresAgentStore``)."""
