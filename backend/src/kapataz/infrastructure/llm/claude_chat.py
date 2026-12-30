"""ClaudeLlm: ``LlmPort`` con la API de Claude en streaming (ADR-005, ADR-006, ADR-028, ADR-030).

Comprobado el 04/12/2026 en la documentación oficial de la Messages API y en el
SDK fijado en ``uv.lock`` (``anthropic`` 2.13.0, ``messages.stream``):

- **Streaming** con ``messages.stream``: el SDK acumula la respuesta y da el
  mensaje final con sus bloques. El texto se emite a medida que llega
  (eventos ``text``); las llamadas a herramientas, solo cuando la respuesta ha
  terminado bien, para que nadie ejecute una llamada de una respuesta que
  acaba rechazada o cortada.
- **Pensamiento adaptativo** con ``thinking: {type: adaptive, display: omitted}``.
  En ``claude-opus-5-6`` ya está activo y ``omitted`` es su valor por
  defecto; se envía explícito para que no cambie con el modelo que fije el
  superadministrador. Con ``omitted`` no se transmite el texto del
  pensamiento, solo su firma: el primer texto llega antes y no se muestra
  nunca al usuario.
- **``effort`` explícito** en ``output_config.effort``, con el modelo, leídos
  de ``platform_settings`` (``AiSettingsPort``). Sin ``temperature`` y sin
  ``tool_choice`` (``auto`` por defecto): ``claude-opus-5-6`` no admite forzar
  una herramienta. Cada herramienta va con ``strict: true``.
- **Prompt caching** con ``cache_control`` en el último bloque del sistema: el
  prefijo cacheado son las herramientas y el sistema, en ese orden, iguales
  para todas las cuentas (ADR-028). Mínimo cacheable de ``claude-opus-5-6``:
  512 tokens. El ``effort`` de la ruta es fijo, así que no invalida la caché.
- **Bloques del modelo dentro del turno** (excepción de ADR-030): la respuesta
  con llamadas a herramientas vuelve completa y sin cambios en la iteración
  siguiente (pensamiento con firma, ``redacted_thinking``, texto y
  ``tool_use``), como exige la API. Se guarda en un ``ModelTurn`` que solo
  crea este adaptador. Dentro del turno solo se añade: ``claude-opus-5-6``
  devuelve 400 si cambian el sistema, las herramientas o un mensaje anterior.
- **``stop_reason``** se comprueba antes de entregar nada que no sea texto:
  ``end_turn`` y ``tool_use`` terminan bien; ``refusal`` es
  ``LlmRefusalError`` (lo ya emitido se descarta, según la documentación);
  ``max_tokens`` y ``model_context_window_exceeded`` son
  ``LlmInvalidOutputError`` cortado; ``pause_turn`` solo aparece con
  herramientas de servidor, que no se usan, ``stop_sequence`` sin
  secuencias de parada y ``schema_enforcement_failed`` cuando una llamada no
  cumple su esquema, así que los tres son ``LlmInvalidOutputError``.
- **No se usa el fallback de modelo** del servidor: el modelo solo lo elige el
  superadministrador (RF-SA-02).

Tiempos (RNF-08): 20 s hasta el primer evento del flujo y 60 s en total. El
SDK reintenta (dos veces, con espera) los 408, 409, 429, 5xx y los fallos de
conexión solo antes de abrir el flujo, dentro de esos 20 s; un corte a mitad
no se reintenta. Errores: 429, 5xx, conexión, tiempo agotado, clave rechazada,
un error a mitad del flujo o un flujo incompleto → ``LlmUnavailableError``;
el plazo total con la respuesta ya llegando → ``LlmStreamTimeoutError`` (que
lo es, pero el interruptor no lo cuenta como fallo; S6-07);
400 → ``LlmRequestError``. Ningún mensaje ni log lleva nada de la petición ni
de la respuesta: solo la ruta, el modelo, el prompt, los tokens, el tipo de
error, el código HTTP, el ``request-id`` y los tiempos.

La clave de la API solo existe en el servidor y solo la recibe este adaptador.
"""

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final, cast

import anthropic
import structlog
from pydantic import SecretStr

from kapataz.application.ports.llm import (
    ChatEvent,
    ChatFinished,
    ChatRequest,
    FinishReason,
    LlmUnavailableError,
    TextDelta,
    ToolCallRequested,
    ToolResult,
    UsageReported,
)
from kapataz.application.ports.model_turn import mint_model_turn, model_turn_payload
from kapataz.application.ports.structured_llm import (
    AiRouteSettings,
    AiSettingsPort,
    LlmInvalidOutputError,
    LlmNotConfiguredError,
    LlmRefusalError,
    LlmRequestError,
    LlmRoute,
    LlmStreamTimeoutError,
    LlmUsage,
)

if TYPE_CHECKING:
    from anthropic.types import MessageParam, TextBlockParam, ToolParam

_log = structlog.get_logger(__name__)

PRODUCER: Final = "claude"
DEFAULT_FIRST_EVENT_TIMEOUT_SECONDS: Final = 20.0
DEFAULT_TOTAL_TIMEOUT_SECONDS: Final = 60.0
DEFAULT_MAX_RETRIES: Final = 2
_FINISH: Final = {"end_turn": FinishReason.END_TURN, "tool_use": FinishReason.TOOL_USE}
_TRUNCATED: Final = frozenset({"max_tokens", "model_context_window_exceeded"})


@dataclass(slots=True)
class _Progress:
    """Lo que se sabe de la respuesta mientras llega, para los logs y la contabilidad."""

    model: str
    started: float
    usage: LlmUsage | None = None
    request_id: str | None = None
    first_event_ms: int | None = None
    final: Any = None
    failure: Exception | None = None

    def elapsed_ms(self) -> int:
        return round((asyncio.get_running_loop().time() - self.started) * 1000)


class ClaudeLlm:
    def __init__(
        self,
        api_key: SecretStr,
        settings: AiSettingsPort,
        *,
        first_event_timeout_seconds: float = DEFAULT_FIRST_EVENT_TIMEOUT_SECONDS,
        total_timeout_seconds: float = DEFAULT_TOTAL_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        self._settings = settings
        self._first_event_timeout = first_event_timeout_seconds
        self._total_timeout = total_timeout_seconds
        self._client = client or anthropic.AsyncAnthropic(
            api_key=api_key.get_secret_value(),
            timeout=total_timeout_seconds,
            max_retries=max_retries,
        )

    def __repr__(self) -> str:
        return "ClaudeLlm()"

    async def is_available(self) -> bool:
        """El chat tiene modelo fijado. No llama a la API: /api/health no gasta."""
        try:
            return await self._settings.for_route(LlmRoute.CHAT) is not None
        except Exception:  # noqa: BLE001 - /api/health nunca falla por esto
            _log.warning("llm_estado_desconocido")
            return False

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        settings = await self._settings.for_route(request.route)
        if settings is None:
            _log.warning("llm_sin_configurar", ruta=request.route.value)
            msg = "El superadministrador no ha fijado el modelo de esta ruta."
            raise LlmNotConfiguredError(msg)
        messages = _messages(request, settings.model)
        progress = _Progress(model=settings.model, started=asyncio.get_running_loop().time())
        # aclosing: si quien consume deja la respuesta a medias, el flujo HTTP se cierra ya.
        async with contextlib.aclosing(self._read(request, settings, messages, progress)) as reader:
            async for delta in reader:
                yield delta
        if progress.failure is None and progress.final is None:
            _log.warning(
                "llm_error",
                ruta=request.route.value,
                modelo=progress.model,
                tipo="flujo_incompleto",
                request_id=progress.request_id,
                duracion_ms=progress.elapsed_ms(),
            )
            progress.failure = LlmUnavailableError("La respuesta de Claude se ha cortado.")
        if progress.failure is not None:
            # Con el flujo abierto, la entrada ya se ha gastado (ADR-028).
            if progress.usage is not None:
                yield UsageReported(progress.usage, progress.model, complete=False)
            raise progress.failure
        async for item in _finish(request, settings, progress):
            yield item

    async def _read(
        self,
        request: ChatRequest,
        settings: AiRouteSettings,
        messages: list[dict[str, Any]],
        progress: _Progress,
    ) -> AsyncGenerator[TextDelta | UsageReported]:
        """Abre el flujo y emite la entrada y el texto. ``progress`` queda con el final o el error.

        Los plazos solo cuentan mientras se espera al SDK, nunca durante un
        ``yield``: así el tiempo agotado no cae nunca en el código de quien consume.
        """
        first_deadline = progress.started + self._first_event_timeout
        total_deadline = progress.started + self._total_timeout
        manager = self._client.messages.stream(**_params(request, settings, messages))
        async with contextlib.AsyncExitStack() as stack:
            try:
                async with asyncio.timeout_at(first_deadline):
                    stream = await stack.enter_async_context(manager)
            except Exception as error:  # noqa: BLE001 - se traduce sin encadenar
                progress.failure = _translated(error, request, progress, phase="conexion")
                return
            progress.request_id = stream.request_id
            events = aiter(stream)
            while True:
                waiting_first = progress.first_event_ms is None
                try:
                    async with asyncio.timeout_at(
                        first_deadline if waiting_first else total_deadline
                    ):
                        event = await anext(events, None)
                except Exception as error:  # noqa: BLE001 - se traduce sin encadenar
                    phase = "primer_evento" if waiting_first else "flujo"
                    progress.failure = _translated(error, request, progress, phase=phase)
                    return
                if event is None:
                    return
                if waiting_first:
                    progress.first_event_ms = progress.elapsed_ms()
                if event.type == "message_start":
                    progress.model = event.message.model
                    progress.usage = _usage(event.message.usage)
                    # Ya, y no al final: si quien consume corta la respuesta
                    # («Parar»), después no habría a quién decírselo.
                    yield UsageReported(progress.usage, progress.model, complete=False)
                elif event.type == "message_delta" and progress.usage is not None:
                    # Los tokens de salida del message_delta son el total acumulado.
                    progress.usage = replace(
                        progress.usage, output_tokens=event.usage.output_tokens
                    )
                elif event.type == "text" and event.text:
                    yield TextDelta(event.text)
                elif event.type == "message_stop":
                    progress.final = event.message


def _params(
    request: ChatRequest, settings: AiRouteSettings, messages: list[dict[str, Any]]
) -> dict[str, Any]:
    system: list[TextBlockParam] = [
        {"type": "text", "text": request.system.text, "cache_control": {"type": "ephemeral"}}
    ]
    params: dict[str, Any] = {
        "model": settings.model,
        "max_tokens": request.max_output_tokens,
        "system": system,
        "messages": cast("list[MessageParam]", messages),
        "thinking": {"type": "adaptive", "display": "omitted"},
        "output_config": {"effort": settings.effort.value},
    }
    if request.tools:
        tools: list[ToolParam] = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": dict(tool.input_schema),
                "strict": True,
            }
            for tool in request.tools
        ]
        params["tools"] = tools
    return params


def _messages(request: ChatRequest, model: str) -> list[dict[str, Any]]:
    """Historial, mensaje e iteraciones del turno. Une los turnos seguidos del mismo papel."""
    messages: list[dict[str, Any]] = []

    def add(role: str, blocks: Sequence[dict[str, Any]]) -> None:
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"].extend(blocks)
        else:
            messages.append({"role": role, "content": list(blocks)})

    for turn in request.history:
        if turn.text.text.strip():
            add(turn.role, [{"type": "text", "text": turn.text.text}])
    add("user", [{"type": "text", "text": request.message.text}])
    for step in request.steps:
        if step.model_turn.producer != PRODUCER:
            msg = "Los bloques del modelo son de otro adaptador."
            raise LlmRequestError(msg)
        if step.model_turn.model != model:
            # La firma del pensamiento es de otro modelo: el superadministrador
            # lo ha cambiado a mitad del turno. El turno siguiente ya irá bien.
            msg = "El modelo ha cambiado a mitad del turno."
            raise LlmUnavailableError(msg)
        add("assistant", model_turn_payload(step.model_turn))
        add("user", [_tool_result(result) for result in step.results])
    return messages


def _tool_result(result: ToolResult) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": result.call_id}
    if result.content.text:
        block["content"] = result.content.text
    if result.is_error:
        block["is_error"] = True
    return block


def _usage(usage: Any) -> LlmUsage:  # noqa: ANN401 - Usage del SDK
    return LlmUsage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_creation_input_tokens=usage.cache_creation_input_tokens or 0,
        cache_read_input_tokens=usage.cache_read_input_tokens or 0,
    )


async def _finish(
    request: ChatRequest, settings: AiRouteSettings, progress: _Progress
) -> AsyncIterator[ChatEvent]:
    """Comprueba ``stop_reason`` y los bloques, y emite las llamadas, el uso y el fin."""
    message = progress.final
    usage = _usage(message.usage)
    model: str = message.model
    stop_reason: str | None = message.stop_reason
    stop_details = getattr(message, "stop_details", None)
    _log.info(
        "llm_peticion",
        ruta=request.route.value,
        modelo=model,
        effort=settings.effort.value,
        prompt=f"{request.system.name}/{request.system.version}",
        stop_reason=stop_reason,
        categoria_rechazo=getattr(stop_details, "category", None),
        tokens_entrada=usage.input_tokens,
        tokens_salida=usage.output_tokens,
        tokens_cache_escritura=usage.cache_creation_input_tokens,
        tokens_cache_lectura=usage.cache_read_input_tokens,
        herramientas=len(request.tools),
        turnos=len(request.history),
        pasos=len(request.steps),
        request_id=progress.request_id,
        primer_evento_ms=progress.first_event_ms,
        duracion_ms=progress.elapsed_ms(),
    )
    finish = _FINISH.get(stop_reason or "")
    blocks: list[dict[str, object]] = []
    calls: list[ToolCallRequested] = []
    problem: str | None = None
    if stop_reason == "refusal":
        yield UsageReported(usage, model)
        msg = "El modelo ha rehusado responder."
        raise LlmRefusalError(msg, model=model, usage=usage, stop_reason=stop_reason)
    if stop_reason in _TRUNCATED:
        yield UsageReported(usage, model)
        msg = "La respuesta del modelo se ha cortado."
        raise LlmInvalidOutputError(
            msg, truncated=True, model=model, usage=usage, stop_reason=stop_reason
        )
    if finish is None:
        problem = "El modelo no ha terminado su respuesta."
    else:
        try:
            blocks, calls = _model_blocks(message.content)
        except LlmInvalidOutputError:
            problem = "La respuesta trae un bloque inesperado."
        else:
            if (finish is FinishReason.TOOL_USE) != bool(calls):
                problem = "Las llamadas a herramientas no cuadran con el final de la respuesta."
    if problem is not None or finish is None:
        yield UsageReported(usage, model)
        raise LlmInvalidOutputError(
            problem or "", model=model, usage=usage, stop_reason=stop_reason
        )
    for call in calls:
        yield call
    yield UsageReported(usage, model)
    yield ChatFinished(
        stop_reason=finish,
        model=model,
        effort=settings.effort,
        model_turn=mint_model_turn(
            blocks,
            producer=PRODUCER,
            model=model,
            tool_call_ids=tuple(call.call_id for call in calls),
        ),
    )


def _model_blocks(
    content: Sequence[Any],
) -> tuple[list[dict[str, object]], list[ToolCallRequested]]:
    """Los bloques tal como vuelven a la API, en su orden, y las llamadas a herramientas."""
    blocks: list[dict[str, object]] = []
    calls: list[ToolCallRequested] = []
    for block in content:
        if block.type == "text":
            # Un bloque de texto vacío no se puede devolver a la API.
            if block.text:
                blocks.append({"type": "text", "text": block.text})
        elif block.type == "thinking":
            blocks.append(
                {"type": "thinking", "thinking": block.thinking, "signature": block.signature}
            )
        elif block.type == "redacted_thinking":
            blocks.append({"type": "redacted_thinking", "data": block.data})
        elif block.type == "tool_use":
            # Copia JSON pura: ni el evento ni el ModelTurn comparten objetos con el SDK.
            arguments = json.loads(json.dumps(block.input))
            tool_use: dict[str, object] = {
                "type": "tool_use",
                "id": block.id,
                "name": block.name,
                "input": arguments,
            }
            if block.caller is not None:
                tool_use["caller"] = block.caller.to_dict()
            blocks.append(tool_use)
            calls.append(ToolCallRequested(call_id=block.id, name=block.name, arguments=arguments))
        else:
            # Herramientas de servidor u otros bloques que no pedimos.
            msg = "Bloque inesperado en la respuesta."
            raise LlmInvalidOutputError(msg)
    return blocks, calls


def _translated(
    error: Exception, request: ChatRequest, progress: _Progress, *, phase: str
) -> Exception:
    status = getattr(error, "status_code", None)
    _log.warning(
        "llm_error",
        ruta=request.route.value,
        modelo=progress.model,
        tipo=type(error).__name__,
        estado=status,
        fase=phase,
        request_id=getattr(error, "request_id", None) or progress.request_id,
        duracion_ms=progress.elapsed_ms(),
    )
    if isinstance(error, LlmUnavailableError | LlmRequestError):
        return error
    if isinstance(error, anthropic.BadRequestError):
        return LlmRequestError("La API ha rechazado la petición.")
    if phase == "flujo" and isinstance(error, TimeoutError):
        # El plazo total con la respuesta ya llegando: la API respondía (S6-07).
        return LlmStreamTimeoutError("La respuesta de Claude ha pasado del tiempo total.")
    return LlmUnavailableError("La API de Claude no está disponible.")
