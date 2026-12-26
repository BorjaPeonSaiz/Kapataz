"""Registro de ejecutores de las herramientas de lectura (ADR-006, ADR-018).

El orquestador no sabe cómo se responde cada herramienta: busca su ejecutor
en el ``ToolRegistry`` y le pasa los parámetros ya validados (Pydantic), con
los seudónimos restituidos según su campo y las referencias resueltas a ids
reales. El ejecutor llama a su caso de uso y devuelve un ``ToolOutput``.

- **Solo lectura.** El registro solo admite herramientas de lectura del
  catálogo: una de escritura nunca tiene ejecutor (RN-04, ADR-018); produce
  una ``PendingAction`` por otro camino (``ProposalDesk``).
- **La cuenta es la de la sesión** (``ToolContext``), nunca un parámetro del
  modelo (RN-10).
- **Errores para el modelo:** ``ToolExecutionError`` lleva un mensaje nuestro,
  sin datos, que vuelve al modelo como resultado con error. Cualquier otra
  excepción es un fallo nuestro: el orquestador la registra sin contenido y
  el modelo recibe un error genérico.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Protocol
from uuid import UUID

from kapataz.application.agent.results import ToolOutput
from kapataz.application.agent.tool_specs import ToolArguments
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.tools import TOOL_CATALOG, ToolKind, ToolName


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolContext:
    """Lo que sabe un ejecutor del turno: cuenta, usuario, hora y lo que ya se ha llamado.

    ``resolved`` son los ids reales de los campos de referencia de **esta**
    llamada (``cliente_id`` → UUID), ya comprobados contra las referencias del
    turno: cada llamada recibe su copia del contexto. ``calls`` cuenta las
    llamadas ejecutadas de cada herramienta en el turno (límites, S5-04) y es
    el mismo en todas.

    ``user_amounts`` son las cifras que ha escrito el usuario en la
    conversación (el mensaje del turno y los suyos del historial): un importe
    que propone el agente tiene que estar entre ellas (ADR-018, Bloque 8).
    ``cost_prices`` son los precios de coste que han salido en el turno: no
    pueden ir en el texto de una propuesta (RN-15).
    """

    tenant_id: TenantId
    user_id: UserId
    conversation_id: ConversationId
    agent_run_id: AgentRunId
    now: datetime
    today: date
    resolved: Mapping[str, UUID] = field(default_factory=dict)
    calls: dict[ToolName, int] = field(default_factory=dict)
    user_amounts: frozenset[Decimal] = field(default=frozenset(), repr=False)
    cost_prices: frozenset[Decimal] = field(default=frozenset(), repr=False)


class ToolExecutor(Protocol):
    async def execute(self, context: ToolContext, arguments: ToolArguments) -> ToolOutput:
        """Responde la llamada. ``ToolExecutionError`` si no puede, con un mensaje sin datos."""
        ...


class ToolRegistry:
    """Los ejecutores de las herramientas de lectura que hay en esta versión."""

    def __init__(self, executors: Mapping[ToolName, ToolExecutor]) -> None:
        for name in executors:
            if TOOL_CATALOG[name].kind is not ToolKind.READ:
                msg = f"La herramienta {name.value} escribe: no tiene ejecutor (RN-04)."
                raise ValueError(msg)
        self._executors = MappingProxyType(dict(executors))

    def __repr__(self) -> str:
        return f"ToolRegistry(tools={len(self._executors)})"

    def get(self, name: ToolName) -> ToolExecutor | None:
        return self._executors.get(name)
