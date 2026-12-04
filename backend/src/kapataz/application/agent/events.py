"""Eventos de un turno del agente, en el orden en que salen hacia la interfaz (RNF-04).

La API los traduce a SSE. Ninguno lleva datos que no deba ver el usuario de
la sesión, y ``AnswerText`` ya lleva los datos reales y las cifras
sustituidas (nunca un seudónimo de la tabla ni un marcador conocido).

- ``TurnStarted``: la conversación (nueva o la de siempre) y la traza del turno.
- ``ToolUsed``: el agente consulta una herramienta. Es la primera respuesta
  visible cuando el modelo empieza por una llamada (RNF-04): la interfaz
  enseña «Consultando tus facturas…» mientras tanto. Solo el nombre del
  catálogo, nunca los parámetros.
- ``AnswerText``: un trozo de la respuesta, restituido y con las cifras ya
  comprobadas.
- ``TurnFinished``: el final, con las fuentes citadas por las herramientas
  (RF-CO-03) y el resumen de la comprobación de cifras.

Un fallo no es un evento: el turno lanza el error tipado después de guardar
su traza, y la API lo convierte en el evento ``error``.
"""

from dataclasses import dataclass, field

from kapataz.application.agent.figures import FigureReport
from kapataz.application.agent.references import EntityRef
from kapataz.domain.assistant.ids import AgentRunId, ConversationId
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.assistant.trace import AgentRunOutcome


@dataclass(frozen=True, slots=True)
class TurnStarted:
    conversation_id: ConversationId
    agent_run_id: AgentRunId


@dataclass(frozen=True, slots=True)
class ToolUsed:
    tool: ToolName


@dataclass(frozen=True, slots=True)
class AnswerText:
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class TurnFinished:
    outcome: AgentRunOutcome
    sources: tuple[EntityRef, ...]
    figures: FigureReport


type AgentEvent = TurnStarted | ToolUsed | AnswerText | TurnFinished
