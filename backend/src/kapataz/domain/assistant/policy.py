"""Qué herramientas se ofrecen en cada ruta y cuáles se permiten en cada turno (ADR-019).

Dos listas distintas, a propósito (precisiones del Bloque 6, Borja, 04/12/2026):

- **Las que se ofrecen** al modelo son fijas por ruta y van siempre en el mismo
  orden. Sistema y herramientas forman el prefijo del prompt caching:
  cambiarlas de un turno a otro lo rompería y cada turno pagaría el prefijo
  entero.
- **Las que se permiten** en un turno (la lista blanca) se aplican en el
  servidor, al ejecutar. Una llamada fuera de la lista se rechaza sin
  ejecutarla y queda en la traza. Así la defensa no depende de que el modelo
  no llame a lo que no debe.

Además, tras un resultado marcado como sospechoso no se permite ninguna
escritura en el resto del turno (Bloques 7 y 8): una instrucción escondida en
un documento no puede acabar ni siquiera en una propuesta.

La decisión es una función pura del estado del turno; el orquestador la pide
antes de cada llamada y guarda en ``agent_steps`` si se permitió.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Self

from kapataz.domain.assistant.errors import InvalidToolPolicyError
from kapataz.domain.assistant.tools import TOOL_CATALOG, ToolKind, ToolName, ToolSpec, find_tool


class AgentRoute(StrEnum):
    """Ruta del agente: cada una tiene su lista fija de herramientas."""

    CHAT = "chat"


# Bloque 6: solo lectura (Borja, 04/12/2026). Las de escritura se añaden a la
# ruta en los Bloques 7 y 8, cuando existan sus ejecutores y la tarjeta de
# confirmación; añadirlas cambia el prefijo del caché una vez, no por turno.
ROUTE_TOOLS: Final[Mapping[AgentRoute, tuple[ToolName, ...]]] = MappingProxyType(
    {
        AgentRoute.CHAT: (
            ToolName.SEARCH_CUSTOMERS,
            ToolName.TOTAL_INVOICED,
            ToolName.CUSTOMER_RANKING,
            ToolName.USUAL_PRICE,
            ToolName.LIST_INVOICES,
            ToolName.LIST_QUOTES,
            ToolName.OUTSTANDING_PAYMENTS,
            ToolName.SEARCH_SIMILAR_WORK,
        ),
    }
)


def offered_tools(route: AgentRoute) -> tuple[ToolSpec, ...]:
    """Las herramientas que ve el modelo en la ruta, siempre en el mismo orden."""
    return tuple(TOOL_CATALOG[name] for name in ROUTE_TOOLS[route])


class ToolDecision(StrEnum):
    """Qué hace el servidor con una llamada del modelo a una herramienta."""

    EXECUTE = "ejecutar"
    PROPOSE = "proponer"
    NOT_PERMITTED = "no_permitida"
    WRITE_AFTER_SUSPICIOUS = "escritura_tras_sospechoso"

    @property
    def allowed(self) -> bool:
        """Si la llamada sigue adelante (``agent_steps.allowed``)."""
        return self in {ToolDecision.EXECUTE, ToolDecision.PROPOSE}


@dataclass(frozen=True, slots=True)
class TurnToolPolicy:
    """Lista blanca de herramientas de un turno del agente.

    ``offered`` es la lista fija de la ruta; ``permitted``, la parte que se
    permite en este turno. Inmutable: cada resultado sospechoso da una política
    nueva, así que el orquestador no puede olvidar aplicarlo a medias.
    """

    offered: tuple[ToolName, ...]
    permitted: frozenset[ToolName]
    suspicious_result_seen: bool = False

    def __post_init__(self) -> None:
        if len(set(self.offered)) != len(self.offered):
            raise InvalidToolPolicyError("Una herramienta se ofrece dos veces.")
        if not self.permitted <= set(self.offered):
            # Permitir lo que no se ofrece no tiene sentido: el modelo no la
            # conoce, y si la llama es porque algo lo ha empujado a hacerlo.
            raise InvalidToolPolicyError("Se permite una herramienta que no se ofrece en la ruta.")

    @classmethod
    def for_route(cls, route: AgentRoute, permitted: frozenset[ToolName] | None = None) -> Self:
        """Política de un turno de ``route``; sin ``permitted``, todas las que se ofrecen."""
        offered = ROUTE_TOOLS[route]
        chosen = frozenset(offered) if permitted is None else permitted
        return cls(offered=offered, permitted=chosen)

    def decide(self, requested: str) -> ToolDecision:
        """Qué hacer con una llamada a ``requested``, el nombre tal como lo escribe el modelo."""
        spec = find_tool(requested)
        if spec is None or spec.name not in self.permitted:
            return ToolDecision.NOT_PERMITTED
        if spec.kind is ToolKind.READ:
            return ToolDecision.EXECUTE
        if self.suspicious_result_seen:
            return ToolDecision.WRITE_AFTER_SUSPICIOUS
        # Política de confirmación (RN-04, ADR-018): una escritura nunca se
        # ejecuta desde el agente, solo se propone.
        return ToolDecision.PROPOSE

    def after_result(self, *, suspicious: bool) -> Self:
        """La política para el resto del turno, después de un resultado de herramienta."""
        if not suspicious or self.suspicious_result_seen:
            return self
        return replace(self, suspicious_result_seen=True)
