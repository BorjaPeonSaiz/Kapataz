"""LlmPort: el chat con herramientas hacia el modelo (ADR-005, ADR-006, ADR-019, ADR-028, ADR-030).

Es la puerta del asistente (RF-CO-01) y del bucle del agente hacia Claude.

- **Solo texto seudonimizado (RN-11, ADR-030):** el historial, el mensaje y
  los resultados de herramientas llegan como ``SanitizedPrompt``, que solo
  acuña el seudonimizador. No hay ``str`` libre: un texto sin seudonimizar no
  pasa mypy y ``ChatRequest`` lo rechaza también al construirse.
- **Bloques del propio modelo (excepción de ADR-030):** la respuesta con
  llamadas a herramientas vuelve al modelo en la iteración siguiente como
  ``ModelTurn``, que solo crea el adaptador. Nadie más puede crearlo ni
  meterle texto.
- **Instrucciones nuestras, aparte (ADR-019):** el prompt de sistema sale de
  su fichero versionado (``SystemPrompt``) y nunca lleva datos de la cuenta.
  Con las definiciones de herramientas forma el prefijo estable del prompt
  caching (ADR-028), igual para todas las cuentas.
- **El modelo no se elige aquí:** ``route`` dice qué ruta es, y el adaptador
  lee el modelo y el ``effort`` de esa ruta en ``platform_settings``
  (``AiSettingsPort``). Solo los cambia el superadministrador (RF-SA-02).
- **Salida no confiable:** el texto llega seudonimizado y quien lo muestra lo
  restituye (``StreamRestorer``). Los parámetros de una llamada a herramienta
  se validan con su esquema Pydantic antes de ejecutarla (ADR-006).

Los tipos comunes con la salida estructurada (rutas, ``effort``, prompt de
sistema, tokens y errores) viven en ``application.ports.structured_llm`` y se
reexportan aquí.
"""

__all__ = [
    "AgentStep",
    "ChatEvent",
    "ChatFinished",
    "ChatRequest",
    "ChatTurn",
    "FinishReason",
    "LlmPort",
    "LlmUnavailableError",
    "ModelTurn",
    "TextDelta",
    "ToolCallRequested",
    "ToolDefinition",
    "ToolResult",
    "UsageReported",
]

import re
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final, Literal, Protocol

from kapataz.application.ports.model_turn import ModelTurn
from kapataz.application.ports.pseudonymizer import SanitizedPrompt
from kapataz.application.ports.structured_llm import (
    Effort,
    LlmRoute,
    LlmUnavailableError,
    LlmUsage,
    SystemPrompt,
)

# Lo que admite la API para el nombre de una herramienta.
_TOOL_NAME: Final = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _require_sanitized(value: object, what: str) -> None:
    # El tipo ya lo exige; se comprueba igual por si llega un str disfrazado.
    if type(value) is not SanitizedPrompt:
        msg = f"{what} no está seudonimizado: no se envía nada (RN-11, ADR-030)."
        raise TypeError(msg)


# ------------------------------------------------------------------------ entrada


@dataclass(frozen=True, slots=True, eq=False)
class ToolDefinition:
    """Una herramienta que se ofrece al modelo: nombre, descripción y esquema JSON de entrada.

    Sale del catálogo (``domain/assistant``) y es igual para todas las cuentas:
    forma parte del prefijo que se guarda en caché (ADR-028) y la API guarda
    además el esquema compilado hasta 24 horas. Por eso **nunca lleva datos de
    una cuenta**: ni en la descripción, ni en un ``enum``, ni en un ``const``.
    El adaptador la envía con ``strict: true``, así que el esquema tiene que ser
    un objeto cerrado (``additionalProperties: false``).
    """

    name: str
    description: str
    input_schema: Mapping[str, Any]

    def __post_init__(self) -> None:
        if not _TOOL_NAME.fullmatch(self.name):
            msg = "El nombre de una herramienta solo admite letras, cifras, «_» y «-» (64 máx.)."
            raise ValueError(msg)
        if not self.description.strip():
            msg = "Una herramienta necesita descripción."
            raise ValueError(msg)
        if (
            self.input_schema.get("type") != "object"
            or self.input_schema.get("additionalProperties") is not False
        ):
            msg = "El esquema de una herramienta es un objeto con additionalProperties: false."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class ChatTurn:
    """Un turno anterior de la conversación, seudonimizado de nuevo en cada petición (ADR-030).

    La conversación se guarda con el texto real; la tabla de equivalencias es
    de cada petición y nunca se guarda.
    """

    role: Literal["user", "assistant"]
    text: SanitizedPrompt

    def __post_init__(self) -> None:
        _require_sanitized(self.text, "Un turno del historial")


@dataclass(frozen=True, slots=True)
class ToolResult:
    """El resultado de una herramienta, seudonimizado y delimitado como dato (ADR-019)."""

    call_id: str
    content: SanitizedPrompt = field(repr=False)
    is_error: bool = False

    def __post_init__(self) -> None:
        _require_sanitized(self.content, "El resultado de una herramienta")


@dataclass(frozen=True, slots=True)
class AgentStep:
    """Una iteración ya hecha del bucle: la respuesta del modelo y los resultados de sus llamadas.

    Cada llamada de ``model_turn`` tiene exactamente un resultado: la API no
    admite una llamada sin resultado ni un resultado sin llamada.
    """

    model_turn: ModelTurn
    results: tuple[ToolResult, ...]

    def __post_init__(self) -> None:
        if type(self.model_turn) is not ModelTurn:
            msg = "Los bloques del modelo solo los crea el adaptador (ADR-030)."  # type: ignore[unreachable]
            raise TypeError(msg)
        calls = self.model_turn.tool_call_ids
        answered = [result.call_id for result in self.results]
        if not calls or len(answered) != len(calls) or set(answered) != set(calls):
            msg = "Cada llamada a herramienta necesita exactamente un resultado."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class ChatRequest:
    """Una petición al modelo: una iteración del bucle del agente.

    ``history`` son los turnos anteriores; ``message``, el del usuario en este
    turno; ``steps``, las iteraciones ya hechas en este turno. ``tools`` es la
    lista fija de la ruta (ADR-019): la lista blanca del turno se aplica al
    ejecutar, no al ofrecer, para no romper el prefijo de la caché.
    ``max_output_tokens`` es el tope de salida de esta petición, con el
    pensamiento adaptativo incluido.
    """

    route: LlmRoute
    system: SystemPrompt
    tools: tuple[ToolDefinition, ...]
    history: tuple[ChatTurn, ...]
    message: SanitizedPrompt
    max_output_tokens: int
    steps: tuple[AgentStep, ...] = ()

    def __post_init__(self) -> None:
        _require_sanitized(self.message, "El mensaje")
        if not self.message.text.strip():
            msg = "El mensaje está vacío."
            raise ValueError(msg)
        if self.history and self.history[0].role != "user":
            msg = "El historial empieza por un turno del usuario."
            raise ValueError(msg)
        names = [tool.name for tool in self.tools]
        if len(set(names)) != len(names):
            msg = "Dos herramientas con el mismo nombre."
            raise ValueError(msg)
        if self.max_output_tokens <= 0:
            msg = "El tope de salida es positivo."
            raise ValueError(msg)

    def __repr__(self) -> str:
        return (
            f"ChatRequest(route={self.route.value!r}, system={self.system!r}, "
            f"tools={len(self.tools)}, history={len(self.history)}, steps={len(self.steps)})"
        )


# ------------------------------------------------------------------------- salida


class FinishReason(StrEnum):
    """Cómo termina una respuesta válida. Lo demás es un error tipado."""

    END_TURN = "end_turn"
    TOOL_USE = "tool_use"


@dataclass(frozen=True, slots=True)
class TextDelta:
    """Un trozo del texto de la respuesta, con seudónimos: quien lo muestra lo restituye.

    Si la respuesta acaba en error (``LlmRefusalError`` o ``LlmInvalidOutputError``),
    lo que ya llegó está incompleto y se descarta.
    """

    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ToolCallRequested:
    """El modelo pide ejecutar una herramienta. Solo llega si la respuesta ha terminado bien.

    ``arguments`` no es confiable: se valida con el esquema Pydantic de la
    herramienta, y la herramienta se comprueba contra la lista blanca del
    turno, antes de ejecutarla (ADR-006, ADR-019).
    """

    call_id: str
    name: str
    arguments: Mapping[str, Any] = field(repr=False)


@dataclass(frozen=True, slots=True)
class UsageReported:
    """Tokens de la petición, con la caché, para la contabilidad de ADR-028.

    Llega si la API empezó a responder: al principio, con la entrada, y al
    final, con el total, también antes de un error con respuesta (rechazo, corte
    o caída a mitad). Vale el último. ``complete`` es False mientras la API no ha
    dado el total: entonces la salida es la informada hasta ese momento, que
    puede ser menos que la emitida.
    """

    usage: LlmUsage
    model: str
    complete: bool = True


@dataclass(frozen=True, slots=True)
class ChatFinished:
    """Fin de una respuesta válida: siempre el último evento.

    Con ``TOOL_USE``, ``model_turn`` vuelve al modelo en un ``AgentStep`` con
    los resultados de las llamadas.
    """

    stop_reason: FinishReason
    model: str
    effort: Effort
    model_turn: ModelTurn


type ChatEvent = TextDelta | ToolCallRequested | UsageReported | ChatFinished


class LlmPort(Protocol):
    """Chat en streaming con herramientas.

    Orden de los eventos: ``UsageReported`` con la entrada, en cuanto la API
    responde; ``TextDelta`` a medida que llega el texto; al
    terminar bien, un ``ToolCallRequested`` por llamada, ``UsageReported`` y
    ``ChatFinished``.

    Errores (los mensajes no llevan nada de la petición ni de la respuesta):

    - ``LlmUnavailableError``: no se pudo preguntar o la respuesta se cortó
      (429, 5xx, red, tiempo agotado). ``LlmNotConfiguredError`` si la ruta no
      tiene modelo y ``LlmLimitReachedError`` si la cuenta agotó su límite.
    - ``LlmRefusalError``: el modelo rehúsa (``stop_reason: refusal``).
    - ``LlmInvalidOutputError``: respuesta cortada (``max_tokens``) o que no
      cuadra (un ``stop_reason`` inesperado).
    - ``LlmRequestError``: la API rechaza la petición por cómo está hecha (400).
    """

    def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]: ...

    async def is_available(self) -> bool:
        """Comprobación barata para /api/health, sin llamar al modelo; nunca lanza."""
        ...
