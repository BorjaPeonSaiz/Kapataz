"""Registro del uso de IA por cuenta (``ai_usage``, ADR-028, RF-UC-01).

Una fila por petición a Claude: la cuenta, la ruta, el documento si lo hay,
el modelo, los tokens y cuándo. Nada del contenido: ni texto del documento,
ni del prompt, ni de la respuesta, ni datos personales.

La fila nace ``pending`` antes de la petición, con los tokens que reserva, y
se cierra ``completed`` o ``failed`` con los que informa la API. Así el límite
cuenta también lo que está en curso (``AiUsageTotals.reserved``).
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from kapataz.application.ports.structured_llm import LlmRoute
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import AiLimits, TokenCount
from kapataz.domain.assistant.ids import AgentRunId
from kapataz.domain.documents.ids import SourceDocumentId


class AiUsageStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True, kw_only=True)
class AiUsageEntry:
    """Una petición a Claude que empieza: lo que se guarda antes de enviarla."""

    id: UUID
    tenant_id: TenantId
    route: LlmRoute
    source_document_id: SourceDocumentId | None
    reserved_tokens: int
    started_at: datetime
    # El turno del agente que hace la petición (chat); None en la ingesta (migración 0018).
    agent_run_id: AgentRunId | None = None


@dataclass(frozen=True, slots=True)
class AiUsageTotals:
    """Uso de la cuenta desde el inicio del periodo.

    ``consumed``: la suma de los tokens de las peticiones cerradas (cuánto
    cuenta contra el límite lo decide el dominio, ``TokenCount.weighted``).
    ``reserved``: lo reservado por las que siguen en curso, ya ponderado.
    """

    consumed: TokenCount
    reserved: int


class AiUsageRepository(Protocol):
    async def limits(self) -> AiLimits:
        """Los de la cuenta fijada, el tope global y los pesos del modelo en uso (RF-SA-03).

        Se leen en cada petición: un cambio vale desde la siguiente, sin reiniciar.
        """
        ...

    async def lock_account(self) -> None:
        """Bloquea el uso de IA de la cuenta fijada hasta el final de la transacción.

        Dos peticiones de la misma cuenta comprueban el límite y reservan una
        detrás de otra; las de cuentas distintas no se esperan.
        """
        ...

    async def totals_since(self, start: datetime, *, pending_since: datetime) -> AiUsageTotals:
        """Uso desde ``start``. Una petición en curso que empezó antes de
        ``pending_since`` ya no reserva: su proceso murió sin cerrarla."""
        ...

    async def global_totals_since(
        self, start: datetime, *, pending_since: datetime
    ) -> AiUsageTotals:
        """Uso de **todas** las cuentas desde ``start``, para el tope global (ADR-028).

        RLS no deja sumar entre cuentas: lo hace la función ``global_ai_usage``
        (``SECURITY DEFINER``, migración 0017), que solo devuelve las sumas, sin
        cuentas ni filas, y solo desde el inicio de un mes natural en la hora
        de España. No necesita la cuenta fijada.
        """
        ...

    async def add(self, entry: AiUsageEntry) -> None:
        """Da de alta la petición en curso (``pending``)."""
        ...

    async def settle(
        self,
        entry_id: UUID,
        *,
        status: AiUsageStatus,
        model: str | None,
        tokens: TokenCount,
        finished_at: datetime,
    ) -> None:
        """Cierra una petición en curso de la cuenta; una ya cerrada no cambia."""
        ...
