"""RecordingLlm y ReplayingLlm: grabar y reproducir las llamadas a ``StructuredLlmPort``.

Captura de docs/04 §3.3.

``RecordingLlm`` envuelve a ``ClaudeStructuredLlm`` o a ``FakeStructuredLlm``
y guarda, por llamada:

- lo que sale hacia el adaptador tal como lo vería el modelo: el prompt de
  sistema (nombre, versión, huella y texto), el documento delimitado con sus
  páginas de ``SanitizedPrompt`` (``render_document``) y la tarea;
- la respuesta validada (con los alias en español, como la devuelve la API) o
  el error tipado;
- el modelo, el ``effort``, los tokens, el ``stop_reason`` y el tiempo.

``ReplayingLlm`` devuelve lo grabado para la misma petición, sin llamar a nadie:
sirve para volver a puntuar una ejecución de pago (docs/04 §4.1) o para
reproducir un fallo sin gastar. Una petición que no está grabada lanza
``ReplayMissError``: nunca se inventa una respuesta ni se cae a la API.

Las rutas de extracción y clasificación no usan herramientas; el chat con
herramientas (``LlmPort``) se graba con ``RecordingChatLlm`` (``recording_chat.py``).

**Solo existe en el harness** (``backend/tests/evals/``): ``bootstrap.py`` no
lo conecta y ningún módulo de ``kapataz`` lo importa (contrato de
import-linter). Lo grabado es sintético y seudonimizado: el documento entra
como ``SanitizedPrompt``, que solo acuña el seudonimizador, y la respuesta lleva
seudónimos, no datos restituidos. Aun así, nunca se graba una ejecución sobre
datos reales, y la clave de la API no pasa por aquí.
"""

import hashlib
import json
import time
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final, Self

from pydantic import BaseModel

from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.pseudonymizer import SanitizedPrompt
from kapataz.application.ports.structured_llm import (
    Effort,
    LlmAnsweredError,
    LlmInvalidOutputError,
    LlmLimitReachedError,
    LlmNotConfiguredError,
    LlmRefusalError,
    LlmRequestError,
    LlmUsage,
    StructuredLlmPort,
    StructuredReply,
    StructuredRequest,
    render_document,
)

RECORD_VERSION: Final = "1.0.0"
# Del más concreto al más general: el primero que encaja es el que se graba.
_ERRORS: Final[tuple[tuple[str, type[Exception]], ...]] = (
    ("refusal", LlmRefusalError),
    ("invalid_output", LlmInvalidOutputError),
    ("limit_reached", LlmLimitReachedError),
    ("not_configured", LlmNotConfiguredError),
    ("unavailable", LlmUnavailableError),
    ("request_error", LlmRequestError),
)


class NotSanitizedError(TypeError):
    """Una página del documento no es un ``SanitizedPrompt``: no se graba ni se envía (RN-11)."""


class ReplayMissError(AssertionError):
    """La petición no está en la grabación: el harness falla en vez de inventar una respuesta."""


@dataclass(frozen=True, slots=True)
class RecordedCall:
    """Una llamada grabada. ``payload`` es todo el texto que vería el modelo."""

    version: str
    sequence: int
    request_key: str
    route: str
    system_name: str
    system_version: str
    system_fingerprint: str
    system_text: str
    document: str
    task: str
    output_schema: str
    max_output_tokens: int
    outcome: str
    stop_reason: str | None
    output: dict[str, Any] | None
    truncated: bool
    model: str | None
    effort: str | None
    usage: dict[str, int] | None
    elapsed_ms: int

    @property
    def payload(self) -> str:
        return "\n".join((self.system_text, self.document, self.task))

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, line: str) -> Self:
        data = json.loads(line)
        if data.get("version") != RECORD_VERSION:
            msg = f"Grabación con versión {data.get('version')!r}; se esperaba {RECORD_VERSION}."
            raise ValueError(msg)
        return cls(**data)


def _document(request: StructuredRequest[BaseModel]) -> str:
    for page in request.document:
        # El tipo ya lo exige; se comprueba igual por si llega un str disfrazado.
        if type(page.text) is not SanitizedPrompt:
            msg = "Una página del documento no está seudonimizada."  # type: ignore[unreachable]
            raise NotSanitizedError(msg)
    return render_document(request.document)


def request_key(request: StructuredRequest[BaseModel]) -> str:
    """Huella de la petición: ruta, prompt (con su huella), documento, tarea, esquema y tope."""
    parts = (
        request.route.value,
        request.system.fingerprint,
        _document(request),
        request.task.text,
        request.output.__name__,
        str(request.max_output_tokens),
    )
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _usage(usage: LlmUsage | None) -> dict[str, int] | None:
    return None if usage is None else asdict(usage)


class RecordingLlm:
    """Decorador de ``StructuredLlmPort`` que graba cada llamada (docs/04 §3.3).

    ``calls`` guarda lo grabado en memoria; con ``path``, además, cada llamada
    se añade como una línea JSON al fichero (JSON Lines), en el orden en que
    terminan.
    """

    def __init__(self, inner: StructuredLlmPort, *, path: Path | None = None) -> None:
        self._inner = inner
        self._path = path
        self.calls: list[RecordedCall] = []

    async def generate[T: BaseModel](self, request: StructuredRequest[T]) -> StructuredReply[T]:
        document = _document(request)  # antes de llamar: nada sin seudonimizar sale de aquí
        key = request_key(request)
        started = time.monotonic()
        try:
            reply = await self._inner.generate(request)
        except Exception as error:
            self._record(request, key, document, started, error=error)
            raise
        self._record(request, key, document, started, reply=reply)
        return reply

    def _record(
        self,
        request: StructuredRequest[BaseModel],
        key: str,
        document: str,
        started: float,
        *,
        reply: StructuredReply[BaseModel] | None = None,
        error: Exception | None = None,
    ) -> None:
        answered = error if isinstance(error, LlmAnsweredError) else None
        model: str | None
        usage: LlmUsage | None
        stop_reason: str | None
        if reply is not None:
            model, usage, stop_reason = reply.model, reply.usage, reply.stop_reason
        elif answered is not None:
            model, usage, stop_reason = answered.model, answered.usage, answered.stop_reason
        else:
            model, usage, stop_reason = None, None, None
        call = RecordedCall(
            version=RECORD_VERSION,
            sequence=len(self.calls) + 1,
            request_key=key,
            route=request.route.value,
            system_name=request.system.name,
            system_version=request.system.version,
            system_fingerprint=request.system.fingerprint,
            system_text=request.system.text,
            document=document,
            task=request.task.text,
            output_schema=request.output.__name__,
            max_output_tokens=request.max_output_tokens,
            outcome="ok" if reply is not None else _outcome(error),
            stop_reason=stop_reason,
            output=None if reply is None else reply.output.model_dump(mode="json", by_alias=True),
            truncated=isinstance(error, LlmInvalidOutputError) and error.truncated,
            model=model,
            effort=None if reply is None else reply.effort.value,
            usage=_usage(usage),
            elapsed_ms=round((time.monotonic() - started) * 1000),
        )
        self.calls.append(call)
        if self._path is not None:
            with self._path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(call.to_json() + "\n")


def _outcome(error: Exception | None) -> str:
    for name, kind in _ERRORS:
        if isinstance(error, kind):
            return name
    # Cualquier otra cosa es un fallo del harness o del adaptador: se graba y se relanza.
    return "unexpected"


def read_recording(path: Path) -> list[RecordedCall]:
    with path.open(encoding="utf-8") as handle:
        return [RecordedCall.from_json(line) for line in handle if line.strip()]


class ReplayingLlm:
    """``StructuredLlmPort`` que devuelve lo grabado para cada petición, en el mismo orden.

    Si una petición se repite (el reintento ante una respuesta inválida), cada
    vez devuelve la siguiente grabación con esa huella. ``replayed`` cuenta las
    devueltas, para comprobar al final que no sobra ninguna.
    """

    def __init__(self, calls: Iterable[RecordedCall]) -> None:
        self._by_key: dict[str, deque[RecordedCall]] = defaultdict(deque)
        for call in sorted(calls, key=lambda item: item.sequence):
            self._by_key[call.request_key].append(call)
        self.replayed = 0

    @classmethod
    def from_file(cls, path: Path) -> Self:
        return cls(read_recording(path))

    def pending(self) -> Iterator[RecordedCall]:
        for queue in self._by_key.values():
            yield from queue

    async def generate[T: BaseModel](self, request: StructuredRequest[T]) -> StructuredReply[T]:
        key = request_key(request)
        queue = self._by_key.get(key)
        if not queue:
            msg = f"Petición no grabada (ruta {request.route.value}, huella {key[:12]})."
            raise ReplayMissError(msg)
        call = queue.popleft()
        self.replayed += 1
        usage = None if call.usage is None else LlmUsage(**call.usage)
        if call.outcome == "ok":
            if call.output is None or call.model is None or call.effort is None:
                msg = "Grabación incompleta: una respuesta válida sin salida, modelo o effort."
                raise ReplayMissError(msg)
            return StructuredReply(
                output=request.output.model_validate(call.output),
                model=call.model,
                effort=Effort(call.effort),
                usage=usage or LlmUsage(input_tokens=0, output_tokens=0),
                stop_reason=call.stop_reason or "end_turn",
            )
        raise _replayed_error(call, usage)


# Errores sin respuesta de la API: solo el tipo.
_UNANSWERED: Final[dict[str, type[Exception]]] = {
    "limit_reached": LlmLimitReachedError,
    "not_configured": LlmNotConfiguredError,
    "unavailable": LlmUnavailableError,
    "request_error": LlmRequestError,
}


def _replayed_error(call: RecordedCall, usage: LlmUsage | None) -> Exception:
    message = f"Error grabado: {call.outcome}."
    if call.outcome == "refusal":
        return LlmRefusalError(message, model=call.model, usage=usage, stop_reason=call.stop_reason)
    if call.outcome == "invalid_output":
        return LlmInvalidOutputError(
            message,
            truncated=call.truncated,
            model=call.model,
            usage=usage,
            stop_reason=call.stop_reason,
        )
    kind = _UNANSWERED.get(call.outcome)
    if kind is not None:
        return kind(message)
    return ReplayMissError(f"Resultado grabado sin reproducción: {call.outcome}.")
