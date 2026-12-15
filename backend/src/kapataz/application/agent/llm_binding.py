"""El modelo del chat ligado a la cuenta y al turno que lo usan (ADR-028).

El orquestador pide el modelo ya ligado al empezar cada turno y no sabe si
se cuenta el uso ni si hay un interruptor por delante. Los que cuentan y
vigilan son ``AiUsageMeter`` y ``GuardedBinder``.
"""

from typing import Protocol

from kapataz.application.ports.llm import LlmPort
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.assistant.ids import AgentRunId


class LlmBinder(Protocol):
    def bind_chat(self, llm: LlmPort, tenant_id: TenantId, *, agent_run_id: AgentRunId) -> LlmPort:
        """El modelo ``llm`` con el uso contado en la cuenta y la traza del turno."""
        ...


class UnmeteredBinder:
    """Sin contabilidad: con ``FakeLlm``, que no gasta, y en las pruebas que no miran el uso."""

    def bind_chat(
        self,
        llm: LlmPort,
        tenant_id: TenantId,  # noqa: ARG002 - firma de LlmBinder
        *,
        agent_run_id: AgentRunId,  # noqa: ARG002 - firma de LlmBinder
    ) -> LlmPort:
        return llm
