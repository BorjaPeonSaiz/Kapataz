"""FakeLlm: el gemelo determinista de ``ClaudeLlm`` para CI, pruebas y la demo sin clave (ADR-008).

Sigue el mismo contrato que ``LlmPort``: un ``UsageReported`` con la entrada,
texto por trozos, llamadas a herramientas solo al terminar bien, otro
``UsageReported`` con el total y el ``ChatFinished``
con su ``ModelTurn``, o el error tipado que daría el adaptador real.

- **Modo de demostración** (``LLM_BACKEND=fake``): sin guion, responde siempre
  ``reply`` palabra a palabra. ``fail_after_chunks`` simula una caída a mitad y
  ``available``, una API que no responde (RNF-08).
- **Guion** (pruebas): ``script`` es la lista de respuestas, una por llamada a
  ``stream_chat`` y en orden, con texto, llamadas a herramientas o un fallo
  (``FakeFailure``: 429, 5xx, 400, sin configurar, ``refusal``,
  ``max_tokens``, un corte a mitad del flujo o el plazo total). Si el guion se acaba, la
  siguiente llamada falla con ``AssertionError``: nunca se inventa una
  respuesta.

No guarda lo que recibe: también corre en la app. Las pruebas que miran lo
que llega al puerto usan ``tests/fakes/recording.py`` (M-05 del Bloque 1) o
``tests/evals/recording_chat.py``.
"""

import asyncio
import json
import re
from collections import deque
from collections.abc import AsyncIterator, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from kapataz.application.ports.llm import (
    ChatEvent,
    ChatFinished,
    ChatRequest,
    FinishReason,
    LlmUnavailableError,
    ModelTurn,
    TextDelta,
    ToolCallRequested,
    UsageReported,
)
from kapataz.application.ports.model_turn import mint_model_turn, model_turn_payload
from kapataz.application.ports.structured_llm import (
    Effort,
    LlmInvalidOutputError,
    LlmNotConfiguredError,
    LlmRefusalError,
    LlmRequestError,
    LlmStreamTimeoutError,
    LlmUsage,
)

DEFAULT_REPLY = (
    "Hola, soy el asistente de Kapataz en modo de prueba. "
    "La IA está simulada: sin una clave de la API de Claude no puedo consultar tus datos."
)
PRODUCER: Final = "fake"
FAKE_MODEL: Final = "fake-llm"
FAKE_EFFORT: Final = Effort.MEDIUM
# Caracteres por token de la estimación: solo para que los tokens no sean cero.
_CHARS_PER_TOKEN: Final = 4

_WORD_CHUNK = re.compile(r"\S+\s*")


class FakeFailure(StrEnum):
    """Cómo falla una respuesta del guion, con el error que daría ``ClaudeLlm``."""

    # Antes de abrir el flujo: sin texto ni tokens.
    RATE_LIMITED = "429"
    SERVER_ERROR = "5xx"
    BAD_REQUEST = "400"
    NOT_CONFIGURED = "sin_configurar"
    # Con el flujo abierto: emite el texto (o ``fail_after_chunks`` trozos), los tokens y el error.
    CUT = "corte"
    # El plazo total con la respuesta ya llegando (S6-07): como ``CUT``, pero
    # con ``LlmStreamTimeoutError``, que el interruptor no cuenta como fallo.
    TIMEOUT = "tiempo_total"
    REFUSAL = "refusal"
    MAX_TOKENS = "max_tokens"


_BEFORE_STREAM: Final = frozenset(
    {
        FakeFailure.RATE_LIMITED,
        FakeFailure.SERVER_ERROR,
        FakeFailure.BAD_REQUEST,
        FakeFailure.NOT_CONFIGURED,
    }
)


@dataclass(frozen=True, slots=True)
class FakeToolCall:
    name: str
    arguments: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FakeReply:
    """Una respuesta del guion.

    ``fail_after_chunks`` cuenta los trozos de texto que salen antes del fallo;
    sin él, salen todos (``REFUSAL`` y ``MAX_TOKENS``) o ninguno (``CUT``).
    """

    text: str = ""
    tool_calls: tuple[FakeToolCall, ...] = ()
    failure: FakeFailure | None = None
    fail_after_chunks: int | None = None

    @property
    def chunks(self) -> tuple[str, ...]:
        return tuple(_WORD_CHUNK.findall(self.text)) or ((self.text,) if self.text else ())


class FakeLlm:
    def __init__(
        self,
        reply: str = DEFAULT_REPLY,
        *,
        script: Iterable[FakeReply] = (),
        delay_seconds: float = 0.0,
        fail_after_chunks: int | None = None,
        available: bool = True,
    ) -> None:
        self._default = FakeReply(
            text=reply,
            failure=None if fail_after_chunks is None else FakeFailure.CUT,
            fail_after_chunks=fail_after_chunks,
        )
        self._script = deque(script)
        self._scripted = bool(self._script)
        self._delay = delay_seconds
        self._available = available
        self._call_count = 0

    @property
    def chunks(self) -> tuple[str, ...]:
        """Los trozos de la respuesta del modo de demostración."""
        return self._default.chunks

    async def is_available(self) -> bool:
        return self._available

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        reply = self._next()
        _check_steps(request)
        if reply.failure in _BEFORE_STREAM:
            raise _before_stream_error(reply.failure)
        usage = LlmUsage(input_tokens=_input_tokens(request), output_tokens=0)
        yield UsageReported(usage, FAKE_MODEL, complete=False)
        chunks = reply.chunks
        limit = reply.fail_after_chunks
        if limit is None and reply.failure in {FakeFailure.CUT, FakeFailure.TIMEOUT}:
            limit = 0
        emitted = ""
        for index, chunk in enumerate(chunks):
            if limit is not None and index >= limit:
                break
            if self._delay:
                await asyncio.sleep(self._delay)
            emitted += chunk
            yield TextDelta(chunk)
        usage = LlmUsage(
            input_tokens=usage.input_tokens,
            output_tokens=_tokens(emitted)
            + sum(_tokens(json.dumps(c.arguments)) for c in reply.tool_calls),
        )
        if reply.failure is FakeFailure.CUT:
            yield UsageReported(usage, FAKE_MODEL, complete=False)
            msg = "FakeLlm: fallo simulado."
            raise LlmUnavailableError(msg)
        if reply.failure is FakeFailure.TIMEOUT:
            yield UsageReported(usage, FAKE_MODEL, complete=False)
            msg = "FakeLlm: plazo total simulado."
            raise LlmStreamTimeoutError(msg)
        if reply.failure is FakeFailure.REFUSAL:
            yield UsageReported(usage, FAKE_MODEL)
            msg = "FakeLlm: rechazo simulado."
            raise LlmRefusalError(msg, model=FAKE_MODEL, usage=usage, stop_reason="refusal")
        if reply.failure is FakeFailure.MAX_TOKENS:
            yield UsageReported(usage, FAKE_MODEL)
            msg = "FakeLlm: respuesta cortada."
            raise LlmInvalidOutputError(
                msg, truncated=True, model=FAKE_MODEL, usage=usage, stop_reason="max_tokens"
            )
        calls = [self._call(tool_call) for tool_call in reply.tool_calls]
        for call in calls:
            yield call
        yield UsageReported(usage, FAKE_MODEL)
        yield ChatFinished(
            stop_reason=FinishReason.TOOL_USE if calls else FinishReason.END_TURN,
            model=FAKE_MODEL,
            effort=FAKE_EFFORT,
            model_turn=_model_turn(reply.text, calls),
        )

    def _next(self) -> FakeReply:
        if not self._scripted:
            return self._default
        if not self._script:
            msg = "FakeLlm: el guion no tiene más respuestas."
            raise AssertionError(msg)
        return self._script.popleft()

    def _call(self, tool_call: FakeToolCall) -> ToolCallRequested:
        self._call_count += 1
        # Copia JSON pura, como la del adaptador real.
        arguments = json.loads(json.dumps(dict(tool_call.arguments)))
        return ToolCallRequested(
            call_id=f"toolu_fake_{self._call_count}", name=tool_call.name, arguments=arguments
        )


def _check_steps(request: ChatRequest) -> None:
    for step in request.steps:
        if step.model_turn.producer != PRODUCER:
            msg = "Los bloques del modelo son de otro adaptador."
            raise LlmRequestError(msg)


def _before_stream_error(failure: FakeFailure | None) -> Exception:
    match failure:
        case FakeFailure.BAD_REQUEST:
            return LlmRequestError("FakeLlm: petición rechazada (400).")
        case FakeFailure.NOT_CONFIGURED:
            return LlmNotConfiguredError("FakeLlm: ruta sin modelo.")
        case _:
            return LlmUnavailableError(f"FakeLlm: la API no está disponible ({failure}).")


def _model_turn(text: str, calls: list[ToolCallRequested]) -> ModelTurn:
    blocks: list[dict[str, object]] = []
    if text:
        blocks.append({"type": "text", "text": text})
    blocks.extend(
        {"type": "tool_use", "id": call.call_id, "name": call.name, "input": dict(call.arguments)}
        for call in calls
    )
    return mint_model_turn(
        blocks,
        producer=PRODUCER,
        model=FAKE_MODEL,
        tool_call_ids=tuple(call.call_id for call in calls),
    )


def _tokens(text: str) -> int:
    return len(text) // _CHARS_PER_TOKEN


def _input_tokens(request: ChatRequest) -> int:
    """Estimación por caracteres de todo lo que el adaptador real enviaría."""
    parts = [request.system.text, request.message.text]
    parts.extend(json.dumps(dict(tool.input_schema)) + tool.description for tool in request.tools)
    parts.extend(turn.text.text for turn in request.history)
    for step in request.steps:
        parts.append(json.dumps(model_turn_payload(step.model_turn)))
        parts.extend(result.content.text for result in step.results)
    return sum(_tokens(part) for part in parts)
