"""Eventos de un turno del agente, en el orden en que salen hacia la interfaz (RNF-04).

La API los traduce a SSE. Ninguno lleva datos que no deba ver el usuario de
la sesión, y ``AnswerText`` ya lleva los datos reales y las cifras
sustituidas (nunca un seudónimo de la tabla ni un marcador conocido).

- ``TurnStarted``: la conversación (nueva o la de siempre) y la traza del turno.
- ``ToolUsed``: el agente consulta una herramienta. Es la primera respuesta
  visible cuando el modelo empieza por una llamada (RNF-04): la interfaz
  enseña «Consultando tus facturas…» mientras tanto. Solo el nombre del
  catálogo, nunca los parámetros.
- ``ToolStepDone``: la misma llamada, ya terminada, para el panel «cómo lo he
  calculado» (RF-CO-07): los parámetros restituidos con la tabla de
  equivalencias del turno (ADR-030), el cliente como entidad con su nombre
  (nunca ``c1``), las filas devueltas y si falló. Solo de las llamadas
  permitidas y válidas. No va a los logs ni a ``agent_steps``.
- ``ProposalCreated``: el agente ha preparado una propuesta de escritura, ya
  firmada y guardada (ADR-018). La interfaz pinta la tarjeta con su contenido
  firmado. Una propuesta no emite ``ToolStepDone``: no es un cálculo.
- ``AnswerText``: un trozo de la respuesta, restituido y con las cifras ya
  comprobadas.
- ``TurnFinished``: el final, con las fuentes citadas por las herramientas
  (RF-CO-03), si alguna devolvió menos documentos de los que hay, y el
  resumen de la comprobación de cifras.
- ``UsageStatus``: el uso de IA de la cuenta en el mes tras el turno
  (ADR-028, RF-UC-01). Lo añade el caso de uso, no el bucle.

Un fallo no es un evento: el turno lanza el error tipado después de guardar
su traza, y la API lo convierte en el evento ``error``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from kapataz.application.agent.figures import FigureReport
from kapataz.application.agent.references import EntityRef
from kapataz.application.ai_usage.monthly_usage import UsageStatus
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.pending_action import PendingAction
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.assistant.trace import AgentRunOutcome


@dataclass(frozen=True, slots=True)
class TurnStarted:
    conversation_id: ConversationId
    agent_run_id: AgentRunId


@dataclass(frozen=True, slots=True)
class ToolUsed:
    tool: ToolName


# Un parámetro como se enseña: texto (fechas ISO incluidas), número, sí o no,
# o la entidad a la que apunta una referencia corta.
type StepValue = str | int | bool | EntityRef


@dataclass(frozen=True, slots=True)
class ToolStepDone:
    tool: ToolName
    # Datos reales de la cuenta (el nombre buscado, el concepto): nunca en repr.
    arguments: Mapping[str, StepValue] = field(repr=False)
    # Filas o documentos devueltos; None si falló.
    row_count: int | None
    failed: bool


@dataclass(frozen=True, slots=True)
class ProposalCreated:
    action: PendingAction


@dataclass(frozen=True, slots=True)
class AnswerText:
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class TurnFinished:
    outcome: AgentRunOutcome
    sources: tuple[EntityRef, ...]
    figures: FigureReport
    # Alguna herramienta tenía más documentos de los que devolvió.
    sources_truncated: bool = False


type AgentEvent = (
    TurnStarted
    | ToolUsed
    | ToolStepDone
    | ProposalCreated
    | AnswerText
    | TurnFinished
    | UsageStatus
)
