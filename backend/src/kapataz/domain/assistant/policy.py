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
escritura en el resto de la conversación: una instrucción escondida en
un documento no puede acabar ni siquiera en una propuesta.

Y las propuestas tienen tope (P10, Borja, 10/12/2026; S6-15): una por turno y
tres vivas (pendientes) por conversación. Un modelo empujado por una
inyección no puede llenar el chat de tarjetas para que el usuario confirme
una sin mirar.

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

# P10 (Borja, 10/12/2026).
MAX_PROPOSALS_PER_TURN: Final = 1
MAX_LIVE_PROPOSALS_PER_CONVERSATION: Final = 3


class AgentRoute(StrEnum):
    """Ruta del agente: cada una tiene su lista fija de herramientas."""

    CHAT = "chat"


# Las de lectura (Bloque 6), ``proponer_presupuesto`` (Bloque 7) y las de
# facturas, cobros y rectificativas (Bloque 8, fase 2.8b) y las de compras (Bloque
# 9b, ADR-036). Una nueva se añade siempre al final: cambia el prefijo del caché
# una vez, no por turno.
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
            ToolName.PROPOSE_QUOTE,
            ToolName.PROPOSE_INVOICE,
            ToolName.PROPOSE_PAYMENT,
            ToolName.PROPOSE_CORRECTIVE_INVOICE,
            ToolName.SEARCH_SUPPLIERS,
            ToolName.TOTAL_PURCHASED,
            ToolName.COST_PRICE,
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
    PROPOSAL_LIMIT = "limite_de_propuestas"

    @property
    def allowed(self) -> bool:
        """Si la llamada sigue adelante (``agent_steps.allowed``)."""
        return self in {ToolDecision.EXECUTE, ToolDecision.PROPOSE}


@dataclass(frozen=True, slots=True)
class TurnToolPolicy:
    """Lista blanca de herramientas de un turno del agente.

    ``offered`` es la lista fija de la ruta; ``permitted``, la parte que se
    permite en este turno. Inmutable: cada resultado sospechoso y cada
    propuesta dan una política nueva, así que el orquestador no puede olvidar
    aplicarlos a medias.

    ``live_proposals`` son las propuestas pendientes que la conversación ya
    tenía al empezar el turno; ``proposals_made``, las de este turno.
    """

    offered: tuple[ToolName, ...]
    permitted: frozenset[ToolName]
    suspicious_result_seen: bool = False
    live_proposals: int = 0
    proposals_made: int = 0

    def __post_init__(self) -> None:
        if len(set(self.offered)) != len(self.offered):
            raise InvalidToolPolicyError("Una herramienta se ofrece dos veces.")
        if not self.permitted <= set(self.offered):
            # Permitir lo que no se ofrece no tiene sentido: el modelo no la
            # conoce, y si la llama es porque algo lo ha empujado a hacerlo.
            raise InvalidToolPolicyError("Se permite una herramienta que no se ofrece en la ruta.")
        if self.live_proposals < 0 or self.proposals_made < 0:
            raise InvalidToolPolicyError("Las propuestas se cuentan desde cero.")

    @classmethod
    def for_route(
        cls,
        route: AgentRoute,
        permitted: frozenset[ToolName] | None = None,
        *,
        live_proposals: int = 0,
    ) -> Self:
        """Política de un turno de ``route``; sin ``permitted``, todas las que se ofrecen."""
        offered = ROUTE_TOOLS[route]
        chosen = frozenset(offered) if permitted is None else permitted
        return cls(offered=offered, permitted=chosen, live_proposals=live_proposals)

    @property
    def proposal_limit_reached(self) -> bool:
        return (
            self.proposals_made >= MAX_PROPOSALS_PER_TURN
            or self.live_proposals + self.proposals_made >= MAX_LIVE_PROPOSALS_PER_CONVERSATION
        )

    def decide(self, requested: str) -> ToolDecision:
        """Qué hacer con una llamada a ``requested``, el nombre tal como lo escribe el modelo."""
        spec = find_tool(requested)
        if spec is None or spec.name not in self.permitted:
            return ToolDecision.NOT_PERMITTED
        if spec.kind is ToolKind.READ:
            return ToolDecision.EXECUTE
        if self.suspicious_result_seen:
            return ToolDecision.WRITE_AFTER_SUSPICIOUS
        if self.proposal_limit_reached:
            return ToolDecision.PROPOSAL_LIMIT
        # Política de confirmación (RN-04, ADR-018): una escritura nunca se
        # ejecuta desde el agente, solo se propone.
        return ToolDecision.PROPOSE

    def after_result(self, *, suspicious: bool) -> Self:
        """La política para el resto del turno, después de un resultado de herramienta."""
        if not suspicious or self.suspicious_result_seen:
            return self
        return replace(self, suspicious_result_seen=True)

    def after_proposal(self) -> Self:
        """La política para el resto del turno, después de crear una propuesta."""
        return replace(self, proposals_made=self.proposals_made + 1)
