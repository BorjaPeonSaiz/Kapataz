"""Propuestas del agente pendientes de confirmar (``pending_actions``, ADR-018, ADR-024).

Como el resto de repositorios de negocio, trabaja en la cuenta fijada en la
unidad de trabajo, y RLS lo vuelve a exigir. Las reglas (quién confirma, la
firma, la caducidad, una sola ejecución) son del agregado ``PendingAction`` y
de los casos de uso; aquí solo se leen y se escriben filas. La base de datos
guarda además el contenido inmutable y las transiciones permitidas (trigger
``pending_actions_check_update``, migración 0017).
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from kapataz.domain.assistant.ids import AgentRunId, ConversationId, PendingActionId
from kapataz.domain.assistant.pending_action import PendingAction


@dataclass(frozen=True, slots=True)
class ProposalRef:
    """Dónde va una propuesta en su conversación: el turno que la hizo y cuándo."""

    id: PendingActionId
    agent_run_id: AgentRunId | None
    created_at: datetime


class PendingActionRepository(Protocol):
    async def add(self, action: PendingAction) -> None:
        """Guarda una propuesta nueva de la cuenta fijada."""
        ...

    async def get(self, action_id: PendingActionId) -> PendingAction | None:
        """La propuesta, sin bloquearla: para enseñar su estado (la tarjeta del chat)."""
        ...

    async def count_live(self, conversation_id: ConversationId, *, at: datetime) -> int:
        """Cuántas propuestas de la conversación siguen pendientes y sin caducar en ``at`` (P10)."""
        ...

    async def of_conversation(self, conversation_id: ConversationId) -> tuple[ProposalRef, ...]:
        """Las propuestas de la conversación, en cualquier estado, de la primera a la última."""
        ...

    async def get_for_update(self, action_id: PendingActionId) -> PendingAction | None:
        """La propuesta, bloqueada hasta el final de la transacción.

        None si no existe en la cuenta fijada: una de otra cuenta tampoco
        existe (RN-10). Dos confirmaciones de la misma propuesta se esperan
        una a otra, así que la segunda ve lo que dejó la primera.
        """
        ...

    async def save(self, action: PendingAction) -> None:
        """Guarda el estado, sus horas y su resultado; el contenido y la firma no cambian nunca."""
        ...
