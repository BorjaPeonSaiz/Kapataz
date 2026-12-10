"""RecordingChatLlm: grabar las llamadas al chat con herramientas (``LlmPort``).

Captura de docs/04 §3.3 para las evaluaciones del agente (Bloque 6) y para las
pruebas de fugas de RNF-17. Envuelve a ``ClaudeLlm`` o a ``FakeLlm``, deja
pasar los eventos sin tocarlos y guarda, por llamada:

- todo lo que sale hacia el modelo, tal como lo vería: el prompt de sistema
  (nombre, versión, huella y texto), las herramientas ofrecidas, el historial,
  el mensaje y las iteraciones ya hechas del turno (los bloques del propio
  modelo y los resultados de las herramientas). ``payload`` lo junta en un solo
  texto para buscar fugas;
- la respuesta: el texto (con seudónimos, como lo da el modelo), las llamadas
  a herramientas, o el error tipado;
- el modelo, el ``effort``, los tokens (con la caché), el ``stop_reason`` y
  los tiempos.

**Solo existe en el harness** (``backend/tests/evals/``): ``bootstrap.py`` no
lo conecta y ningún módulo de ``kapataz`` lo importa (contrato de
import-linter). Todo lo grabado está seudonimizado: el puerto solo acepta
``SanitizedPrompt``. Aun así, nunca se graba una ejecución sobre datos reales,
y la clave de la API no pasa por aquí.
"""

import json
import time
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final, Self

from kapataz.application.ports.llm import (
    ChatEvent,
    ChatFinished,
    ChatRequest,
    LlmPort,
    TextDelta,
    ToolCallRequested,
    UsageReported,
)
from kapataz.application.ports.model_turn import model_turn_payload
from kapataz.application.ports.structured_llm import LlmInvalidOutputError
from tests.evals.recording_llm import _outcome

CHAT_RECORD_VERSION: Final = "chat-1.0.0"


@dataclass(frozen=True, slots=True)
class RecordedChatCall:
    """Una llamada grabada al chat. ``payload`` es todo el texto que vería el modelo."""

    version: str
    sequence: int
    route: str
    system_name: str
    system_version: str
    system_fingerprint: str
    system_text: str
    tools: list[dict[str, Any]]
    history: list[dict[str, str]]
    message: str
    steps: list[dict[str, Any]]
    max_output_tokens: int
    outcome: str
    reply_text: str
    tool_calls: list[dict[str, Any]]
    stop_reason: str | None
    truncated: bool
    model: str | None
    effort: str | None
    usage: dict[str, int] | None
    usage_complete: bool | None
    first_event_ms: int | None
    elapsed_ms: int

    @property
    def payload(self) -> str:
        """Todo el texto que sale hacia el modelo, en el orden en que lo vería."""
        parts = [self.system_text]
        parts.extend(
            f"{tool['description']}\n{json.dumps(tool['input_schema'])}" for tool in self.tools
        )
        parts.extend(turn["text"] for turn in self.history)
        parts.append(self.message)
        for step in self.steps:
            parts.append(json.dumps(step["model_turn"], ensure_ascii=False))
            parts.extend(result["content"] for result in step["results"])
        return "\n".join(parts)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, line: str) -> Self:
        data = json.loads(line)
        if data.get("version") != CHAT_RECORD_VERSION:
            msg = (
                f"Grabación con versión {data.get('version')!r}; se esperaba {CHAT_RECORD_VERSION}."
            )
            raise ValueError(msg)
        return cls(**data)


@dataclass(slots=True)
class _Reply:
    text: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: UsageReported | None = None
    finished: ChatFinished | None = None
    first_event_ms: int | None = None


def _sent(request: ChatRequest) -> dict[str, Any]:
    """Lo que sale hacia el modelo, en datos planos. El puerto ya exige ``SanitizedPrompt``."""
    return {
        "route": request.route.value,
        "system_name": request.system.name,
        "system_version": request.system.version,
        "system_fingerprint": request.system.fingerprint,
        "system_text": request.system.text,
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": dict(tool.input_schema),
            }
            for tool in request.tools
        ],
        "history": [{"role": turn.role, "text": turn.text.text} for turn in request.history],
        "message": request.message.text,
        "steps": [
            {
                "model_turn": model_turn_payload(step.model_turn),
                "results": [
                    {
                        "call_id": result.call_id,
                        "content": result.content.text,
                        "is_error": result.is_error,
                    }
                    for result in step.results
                ],
            }
            for step in request.steps
        ],
        "max_output_tokens": request.max_output_tokens,
    }


class RecordingChatLlm:
    """Decorador de ``LlmPort`` que graba cada llamada (docs/04 §3.3).

    ``calls`` guarda lo grabado en memoria; con ``path``, además, cada llamada
    se añade como una línea JSON al fichero (JSON Lines), en el orden en que
    terminan. Una respuesta que quien consume deja a medias se graba como
    ``abandoned``.
    """

    def __init__(self, inner: LlmPort, *, path: Path | None = None) -> None:
        self._inner = inner
        self._path = path
        self.calls: list[RecordedChatCall] = []

    async def is_available(self) -> bool:
        return await self._inner.is_available()

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        sent = _sent(request)  # antes de llamar: nada sin seudonimizar sale de aquí
        started = time.monotonic()
        reply = _Reply()
        outcome = "abandoned"
        error: Exception | None = None
        try:
            async for event in self._inner.stream_chat(request):
                if reply.first_event_ms is None:
                    reply.first_event_ms = _ms(started)
                _accumulate(reply, event)
                yield event
            outcome = "ok"
        except Exception as caught:
            outcome, error = _outcome(caught), caught
            raise
        finally:
            self._record(sent, reply, outcome, error, started)

    def _record(
        self,
        sent: dict[str, Any],
        reply: _Reply,
        outcome: str,
        error: Exception | None,
        started: float,
    ) -> None:
        stop_reason = (
            reply.finished.stop_reason.value
            if reply.finished is not None
            else getattr(error, "stop_reason", None)
        )
        call = RecordedChatCall(
            version=CHAT_RECORD_VERSION,
            sequence=len(self.calls) + 1,
            **sent,
            outcome=outcome,
            reply_text=reply.text,
            tool_calls=reply.tool_calls,
            stop_reason=stop_reason,
            truncated=isinstance(error, LlmInvalidOutputError) and error.truncated,
            model=None if reply.usage is None else reply.usage.model,
            effort=None if reply.finished is None else reply.finished.effort.value,
            usage=None if reply.usage is None else asdict(reply.usage.usage),
            usage_complete=None if reply.usage is None else reply.usage.complete,
            first_event_ms=reply.first_event_ms,
            elapsed_ms=_ms(started),
        )
        self.calls.append(call)
        if self._path is not None:
            with self._path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(call.to_json() + "\n")


def _accumulate(reply: _Reply, event: ChatEvent) -> None:
    match event:
        case TextDelta(text=text):
            reply.text += text
        case ToolCallRequested(call_id=call_id, name=name, arguments=arguments):
            reply.tool_calls.append(
                {"call_id": call_id, "name": name, "arguments": dict(arguments)}
            )
        case UsageReported():
            reply.usage = event
        case ChatFinished():
            reply.finished = event


def _ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def read_chat_recording(path: Path) -> list[RecordedChatCall]:
    with path.open(encoding="utf-8") as handle:
        return [RecordedChatCall.from_json(line) for line in handle if line.strip()]
