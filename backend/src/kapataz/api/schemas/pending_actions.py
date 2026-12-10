"""Esquemas de las propuestas del agente (ADR-018). No exponen el agregado del dominio (ADR-002).

La respuesta no lleva el contenido de la propuesta ni su firma: la tarjeta de
confirmación (Bloque 7) lo recibirá por el chat.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.domain.assistant.pending_action import PendingAction

PendingActionStatusValue = Literal["pending", "confirmed", "executed", "discarded", "expired"]
WriteToolValue = Literal[
    "proponer_presupuesto", "proponer_factura", "proponer_cobro", "proponer_rectificativa"
]


class PendingActionOut(BaseModel):
    """Una propuesta del agente tras confirmarla o descartarla."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    conversation_id: UUID
    tool: WriteToolValue
    status: PendingActionStatusValue = Field(
        description="Tras confirmar, `executed`; tras descartar, `discarded`. Un segundo "
        "Confirmar o Descartar devuelve lo mismo que el primero."
    )
    created_at: datetime
    expires_at: datetime
    resolved_at: datetime | None = Field(description="Cuándo se confirmó, descartó o caducó.")
    executed_at: datetime | None


def pending_action_out(action: PendingAction) -> PendingActionOut:
    return PendingActionOut.model_validate(
        {
            "id": action.id,
            "conversation_id": action.conversation_id,
            "tool": action.tool.value,
            "status": action.status.value,
            "created_at": action.created_at,
            "expires_at": action.expires_at,
            "resolved_at": action.resolved_at,
            "executed_at": action.executed_at,
        }
    )
