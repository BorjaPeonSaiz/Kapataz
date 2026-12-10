"""Utilidades para las pruebas del chat con ``LlmPort`` (Bloque 6).

``sanitized`` acuña un ``SanitizedPrompt`` sin pasar por el seudonimizador:
solo vale en pruebas, con texto que ya lleva seudónimos o que no tiene datos.
"""

import asyncio
from collections.abc import AsyncIterator, Sequence

from kapataz.application.agent.prompts import chat_prompt
from kapataz.application.ports.llm import (
    AgentStep,
    ChatEvent,
    ChatRequest,
    ChatTurn,
    ToolDefinition,
)
from kapataz.application.ports.pseudonymizer import SanitizedPrompt
from kapataz.application.ports.sanitized_prompt import mint_sanitized_prompt
from kapataz.application.ports.structured_llm import LlmRoute

SEARCH_TOOL = ToolDefinition(
    name="buscar_clientes",
    description="Busca clientes de la cuenta por nombre o NIF.",
    input_schema={
        "type": "object",
        "properties": {"texto": {"type": "string"}},
        "required": ["texto"],
        "additionalProperties": False,
    },
)


def sanitized(text: str) -> SanitizedPrompt:
    return mint_sanitized_prompt(text)


def chat_request(
    message: str,
    *,
    history: Sequence[tuple[str, str]] = (),
    tools: Sequence[ToolDefinition] = (),
    steps: Sequence[AgentStep] = (),
    max_output_tokens: int = 4000,
) -> ChatRequest:
    return ChatRequest(
        route=LlmRoute.CHAT,
        system=chat_prompt(),
        tools=tuple(tools),
        history=tuple(
            ChatTurn(role="user" if role == "user" else "assistant", text=sanitized(text))
            for role, text in history
        ),
        message=sanitized(message),
        max_output_tokens=max_output_tokens,
        steps=tuple(steps),
    )


async def _drain(stream: AsyncIterator[ChatEvent]) -> list[ChatEvent]:
    return [event async for event in stream]


def collect(stream: AsyncIterator[ChatEvent]) -> list[ChatEvent]:
    """Todos los eventos del flujo; si el flujo acaba en error, lo lanza."""
    return asyncio.run(_drain(stream))


async def _drain_until_error(
    stream: AsyncIterator[ChatEvent],
) -> tuple[list[ChatEvent], BaseException | None]:
    events: list[ChatEvent] = []
    try:
        async for event in stream:
            events.append(event)  # noqa: PERF401 - hay que guardar lo llegado antes del error
    except Exception as error:  # noqa: BLE001 - la prueba mira el error
        return events, error
    return events, None


def collect_until_error(
    stream: AsyncIterator[ChatEvent],
) -> tuple[list[ChatEvent], BaseException | None]:
    """Los eventos que llegaron antes del error, y el error (None si terminó bien)."""
    return asyncio.run(_drain_until_error(stream))
