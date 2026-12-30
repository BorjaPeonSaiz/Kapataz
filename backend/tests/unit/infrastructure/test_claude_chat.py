"""ClaudeLlm contra un flujo SSE sintético: sin red y sin la API de pago (ADR-008).

El SDK real de Anthropic habla con un transporte simulado de httpx2 que
responde con eventos SSE como los de la Messages API. Se comprueba la
petición que saldría (modelo y ``effort`` de la configuración, pensamiento
adaptativo, caché del prefijo, herramientas estrictas, nada de
``temperature`` ni de ``tool_choice``), los eventos del puerto, cada
``stop_reason``, la traducción de los errores, los plazos y los logs.
"""

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any, cast

import anthropic
import httpx2
import pytest
from pydantic import SecretStr

from kapataz.application.ports.llm import (
    AgentStep,
    ChatEvent,
    ChatFinished,
    FinishReason,
    LlmUnavailableError,
    TextDelta,
    ToolCallRequested,
    ToolResult,
    UsageReported,
)
from kapataz.application.ports.model_turn import mint_model_turn
from kapataz.application.ports.structured_llm import (
    AiRouteSettings,
    Effort,
    LlmInvalidOutputError,
    LlmNotConfiguredError,
    LlmRefusalError,
    LlmRequestError,
    LlmRoute,
    LlmStreamTimeoutError,
    LlmUsage,
)
from kapataz.infrastructure.llm.claude_chat import ClaudeLlm
from kapataz.infrastructure.llm.static_ai_settings import StaticAiSettings
from tests.chat_support import (
    SEARCH_TOOL,
    chat_request,
    collect,
    collect_until_error,
    sanitized,
)

# El modelo de las pruebas es un nombre inventado: el de verdad solo sale de
# platform_settings (RF-SA-02).
SETTINGS = AiRouteSettings(model="modelo-de-prueba", effort=Effort.LOW)
API_KEY = "clave-de-prueba-no-real"
SECRET_TEXT = "texto-del-modelo-que-no-va-a-los-logs"


# ---------------------------------------------------------------- flujo SSE sintético


def _event(kind: str, data: dict[str, Any]) -> str:
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"


def _start(input_tokens: int = 1200, cache_read: int = 900) -> str:
    return _event(
        "message_start",
        {
            "message": {
                "id": "msg_prueba",
                "type": "message",
                "role": "assistant",
                "model": SETTINGS.model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": input_tokens,
                    "output_tokens": 1,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": cache_read,
                },
            }
        },
    )


def _thinking(index: int) -> list[str]:
    # Con display «omitted»: un thinking_delta vacío y la firma.
    return [
        _event(
            "content_block_start",
            {
                "index": index,
                "content_block": {"type": "thinking", "thinking": "", "signature": ""},
            },
        ),
        _event(
            "content_block_delta",
            {"index": index, "delta": {"type": "thinking_delta", "thinking": ""}},
        ),
        _event(
            "content_block_delta",
            {"index": index, "delta": {"type": "signature_delta", "signature": "firma-cifrada"}},
        ),
        _event("content_block_stop", {"index": index}),
    ]


def _text(index: int, *chunks: str) -> list[str]:
    return [
        _event(
            "content_block_start",
            {"index": index, "content_block": {"type": "text", "text": ""}},
        ),
        *(
            _event(
                "content_block_delta",
                {"index": index, "delta": {"type": "text_delta", "text": chunk}},
            )
            for chunk in chunks
        ),
        _event("content_block_stop", {"index": index}),
    ]


def _tool_use(index: int, call_id: str, arguments: dict[str, Any]) -> list[str]:
    encoded = json.dumps(arguments, ensure_ascii=False)
    return [
        _event(
            "content_block_start",
            {
                "index": index,
                "content_block": {
                    "type": "tool_use",
                    "id": call_id,
                    "name": SEARCH_TOOL.name,
                    "input": {},
                },
            },
        ),
        _event(
            "content_block_delta",
            {"index": index, "delta": {"type": "input_json_delta", "partial_json": encoded[:5]}},
        ),
        _event(
            "content_block_delta",
            {"index": index, "delta": {"type": "input_json_delta", "partial_json": encoded[5:]}},
        ),
        _event("content_block_stop", {"index": index}),
    ]


def _end(stop_reason: str, output_tokens: int = 85) -> list[str]:
    return [
        _event(
            "message_delta",
            {
                "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": output_tokens},
            },
        ),
        _event("message_stop", {}),
    ]


def _sse(*parts: str | list[str]) -> httpx2.Response:
    body = "".join(part if isinstance(part, str) else "".join(part) for part in parts)
    return httpx2.Response(
        200,
        content=body.encode(),
        headers={"content-type": "text/event-stream", "request-id": "req_prueba"},
    )


def _answer(*chunks: str, stop_reason: str = "end_turn") -> httpx2.Response:
    return _sse(_start(), _thinking(0), _text(1, *chunks), _end(stop_reason))


def _error(status: int, kind: str, **headers: str) -> httpx2.Response:
    return httpx2.Response(
        status,
        json={"type": "error", "error": {"type": kind, "message": "error simulado"}},
        headers={"request-id": "req_prueba", **headers},
    )


class _Body(httpx2.AsyncByteStream):
    """Cuerpo en streaming: trozos con pausas opcionales y, al final, un error opcional."""

    def __init__(
        self,
        *parts: str,
        pause: float = 0.0,
        pause_after: int = 0,
        fail: Exception | None = None,
    ) -> None:
        self._parts = parts
        self._pause = pause
        self._pause_after = pause_after
        self._fail = fail

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for index, part in enumerate(self._parts):
            if index == self._pause_after and self._pause:
                await asyncio.sleep(self._pause)
            yield part.encode()
        if self._pause and self._pause_after >= len(self._parts):
            await asyncio.sleep(self._pause)
        if self._fail is not None:
            raise self._fail


def _streaming(body: _Body) -> httpx2.Response:
    return httpx2.Response(
        200,
        stream=body,
        headers={"content-type": "text/event-stream", "request-id": "req_prueba"},
    )


class Api:
    """Transporte simulado: guarda cada petición y responde lo preparado."""

    def __init__(self, *responses: httpx2.Response | Exception) -> None:
        self._responses = list(responses)
        self.bodies: list[dict[str, Any]] = []

    async def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.bodies.append(json.loads(request.content))
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def llm(
        self,
        settings: StaticAiSettings | None = None,
        *,
        max_retries: int = 0,
        first_event_timeout: float = 20.0,
        total_timeout: float = 60.0,
    ) -> ClaudeLlm:
        client = anthropic.AsyncAnthropic(
            api_key=API_KEY,
            max_retries=max_retries,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler)),
        )
        return ClaudeLlm(
            SecretStr(API_KEY),
            settings or StaticAiSettings({LlmRoute.CHAT: SETTINGS}),
            first_event_timeout_seconds=first_event_timeout,
            total_timeout_seconds=total_timeout,
            client=client,
        )


# ---------------------------------------------------------------- la petición


@pytest.mark.req("RF-SA-02")
@pytest.mark.req("RF-CO-01")
def test_la_peticion_usa_la_configuracion_el_pensamiento_la_cache_y_herramientas_estrictas():
    api = Api(_answer("Hola"))
    collect(api.llm().stream_chat(chat_request("hola", tools=[SEARCH_TOOL])))

    [body] = api.bodies
    assert body["model"] == SETTINGS.model
    assert body["stream"] is True
    assert body["output_config"] == {"effort": "low"}
    assert body["thinking"] == {"type": "adaptive", "display": "omitted"}
    assert body["max_tokens"] == 4000
    # Prefijo estable: herramientas y sistema, con la marca de caché al final del sistema.
    assert body["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert body["system"][-1]["text"].startswith("Eres el asistente de Kapataz")
    assert body["tools"] == [
        {
            "name": SEARCH_TOOL.name,
            "description": SEARCH_TOOL.description,
            "input_schema": dict(SEARCH_TOOL.input_schema),
            "strict": True,
        }
    ]
    for absent in ("temperature", "tool_choice", "top_p", "top_k", "cache_control"):
        assert absent not in body
    assert body["messages"] == [{"role": "user", "content": [{"type": "text", "text": "hola"}]}]


@pytest.mark.req("RF-CO-01")
def test_el_historial_se_une_por_papel_y_sin_herramientas_no_se_envian():
    api = Api(_answer("Vale"))
    request = chat_request(
        "¿Y el de [CLIENTE_1]?",
        history=[("user", "uno"), ("user", "dos"), ("assistant", "tres"), ("assistant", " ")],
    )
    collect(api.llm().stream_chat(request))

    [body] = api.bodies
    assert "tools" not in body
    assert body["messages"] == [
        {
            "role": "user",
            "content": [{"type": "text", "text": "uno"}, {"type": "text", "text": "dos"}],
        },
        {"role": "assistant", "content": [{"type": "text", "text": "tres"}]},
        {"role": "user", "content": [{"type": "text", "text": "¿Y el de [CLIENTE_1]?"}]},
    ]


@pytest.mark.req("RF-SA-02")
def test_sin_modelo_configurado_no_se_envia_nada():
    api = Api()
    settings = StaticAiSettings()

    with pytest.raises(LlmNotConfiguredError):
        collect(api.llm(settings).stream_chat(chat_request("hola")))

    assert api.bodies == []
    assert settings.reads == [LlmRoute.CHAT]


# ---------------------------------------------------------------- los eventos


@pytest.mark.req("RF-CO-01")
def test_el_texto_llega_por_trozos_y_termina_con_el_uso_y_el_fin():
    events = collect(
        Api(_answer("Hola, ", "[CLIEN", "TE_1].")).llm().stream_chat(chat_request("h"))
    )

    texts = [event.text for event in events if isinstance(event, TextDelta)]
    assert texts == ["Hola, ", "[CLIEN", "TE_1]."]
    usage, finished = events[-2:]
    assert usage == UsageReported(
        LlmUsage(
            input_tokens=1200,
            output_tokens=85,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=900,
        ),
        SETTINGS.model,
    )
    assert isinstance(finished, ChatFinished)
    assert finished.stop_reason is FinishReason.END_TURN
    assert (finished.model, finished.effort) == (SETTINGS.model, SETTINGS.effort)
    assert finished.model_turn.producer == "claude"
    assert finished.model_turn.tool_call_ids == ()


@pytest.mark.req("RF-CO-01")
@pytest.mark.req("RN-04")
def test_las_llamadas_llegan_al_final_y_la_respuesta_vuelve_tal_cual_al_modelo():
    arguments = {"texto": "[CLIENTE_1]"}
    first = _sse(
        _start(),
        _thinking(0),
        _text(1, "Busco al cliente."),
        _tool_use(2, "toolu_1", arguments),
        _end("tool_use"),
    )
    api = Api(first, _answer("Encontrado."))
    llm = api.llm()

    events = collect(llm.stream_chat(chat_request("Busca a [CLIENTE_1]", tools=[SEARCH_TOOL])))

    kinds = [type(event).__name__ for event in events]
    assert kinds == [
        "UsageReported",
        "TextDelta",
        "ToolCallRequested",
        "UsageReported",
        "ChatFinished",
    ]
    call, finished = events[2], events[-1]
    assert isinstance(call, ToolCallRequested)
    assert (call.call_id, call.name, dict(call.arguments)) == (
        "toolu_1",
        "buscar_clientes",
        arguments,
    )
    assert isinstance(finished, ChatFinished)
    assert finished.stop_reason is FinishReason.TOOL_USE
    assert finished.model_turn.tool_call_ids == ("toolu_1",)

    step = AgentStep(
        finished.model_turn,
        (ToolResult("toolu_1", sanitized('<resultado>{"clientes": 1}</resultado>')),),
    )
    collect(llm.stream_chat(chat_request("Busca a [CLIENTE_1]", tools=[SEARCH_TOOL], steps=[step])))

    second = api.bodies[1]["messages"]
    assert second[1] == {
        "role": "assistant",
        "content": [
            {"type": "thinking", "thinking": "", "signature": "firma-cifrada"},
            {"type": "text", "text": "Busco al cliente."},
            {"type": "tool_use", "id": "toolu_1", "name": "buscar_clientes", "input": arguments},
        ],
    }
    assert second[2] == {
        "role": "user",
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": "toolu_1",
                "content": '<resultado>{"clientes": 1}</resultado>',
            }
        ],
    }
    # La caché del prefijo es la misma en las dos iteraciones.
    assert api.bodies[0]["system"] == api.bodies[1]["system"]
    assert api.bodies[0]["tools"] == api.bodies[1]["tools"]


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM05")
def test_los_bloques_de_otro_adaptador_o_de_otro_modelo_no_se_envian():
    def step(producer: str, model: str) -> AgentStep:
        turn = mint_model_turn([], producer=producer, model=model, tool_call_ids=("toolu_1",))
        return AgentStep(turn, (ToolResult("toolu_1", sanitized("ok")),))

    api = Api()
    with pytest.raises(LlmRequestError):
        collect(api.llm().stream_chat(chat_request("h", steps=[step("fake", SETTINGS.model)])))
    with pytest.raises(LlmUnavailableError):
        collect(api.llm().stream_chat(chat_request("h", steps=[step("claude", "otro-modelo")])))
    assert api.bodies == []


# ---------------------------------------------------------------- stop_reason


@pytest.mark.req("RF-CO-01")
@pytest.mark.owasp("LLM05")
def test_un_rechazo_es_un_error_con_los_tokens_y_lo_emitido_se_descarta():
    api = Api(_answer("Empiezo a", stop_reason="refusal"))

    events, error = collect_until_error(api.llm().stream_chat(chat_request("h")))

    assert isinstance(error, LlmRefusalError)
    assert error.stop_reason == "refusal"
    assert error.usage is not None
    assert error.usage.output_tokens == 85
    assert [type(event).__name__ for event in events] == [
        "UsageReported",
        "TextDelta",
        "UsageReported",
    ]


@pytest.mark.req("RNF-08")
@pytest.mark.parametrize(
    ("stop_reason", "truncated"),
    [
        ("max_tokens", True),
        ("model_context_window_exceeded", True),
        ("pause_turn", False),
        ("stop_sequence", False),
        # claude-opus-5-6: una llamada que no cumple su esquema termina así, con un 200.
        ("schema_enforcement_failed", False),
    ],
)
def test_un_final_inesperado_es_respuesta_no_valida(stop_reason, truncated):
    events, error = collect_until_error(
        Api(_answer("texto", stop_reason=stop_reason)).llm().stream_chat(chat_request("h"))
    )

    assert isinstance(error, LlmInvalidOutputError)
    assert error.truncated is truncated
    assert error.stop_reason == stop_reason
    assert isinstance(events[-1], UsageReported)
    assert not any(isinstance(event, ChatFinished | ToolCallRequested) for event in events)


@pytest.mark.req("RN-04")
def test_tool_use_sin_llamadas_o_llamadas_con_end_turn_no_cuadran():
    with_calls = _sse(_start(), _tool_use(0, "toolu_1", {"texto": "x"}), _end("end_turn"))
    without_calls = _sse(_start(), _text(0, "nada"), _end("tool_use"))

    for response in (with_calls, without_calls):
        events, error = collect_until_error(Api(response).llm().stream_chat(chat_request("h")))
        assert isinstance(error, LlmInvalidOutputError)
        assert not any(isinstance(event, ToolCallRequested) for event in events)


# ---------------------------------------------------------------- errores y plazos


@pytest.mark.req("RNF-08")
@pytest.mark.parametrize(
    ("response", "error"),
    [
        (_error(429, "rate_limit_error"), LlmUnavailableError),
        (_error(529, "overloaded_error"), LlmUnavailableError),
        (_error(500, "api_error"), LlmUnavailableError),
        (_error(503, "api_error"), LlmUnavailableError),
        (_error(401, "authentication_error"), LlmUnavailableError),
        (_error(400, "invalid_request_error"), LlmRequestError),
        (httpx2.ReadTimeout("tiempo agotado"), LlmUnavailableError),
        (httpx2.ConnectError("sin red"), LlmUnavailableError),
    ],
)
def test_los_errores_al_abrir_el_flujo_se_traducen(response, error):
    events, caught = collect_until_error(Api(response).llm().stream_chat(chat_request("h")))

    assert type(caught) is error
    assert caught is not None
    assert caught.__cause__ is None
    assert "error simulado" not in str(caught)
    # Sin flujo abierto no hay tokens que contar.
    assert events == []


@pytest.mark.req("RNF-08")
def test_un_error_a_mitad_del_flujo_cuenta_la_entrada_y_no_se_reintenta():
    overloaded = _event(
        "error", {"error": {"type": "overloaded_error", "message": "error simulado"}}
    )
    api = Api(_sse(_start(), _text(0, "Hola")[:2], overloaded), _answer("no se usa"))

    events, error = collect_until_error(api.llm(max_retries=2).stream_chat(chat_request("h")))

    assert type(error) is LlmUnavailableError
    assert [type(event).__name__ for event in events] == [
        "UsageReported",
        "TextDelta",
        "UsageReported",
    ]
    usage = events[-1]
    assert isinstance(usage, UsageReported)
    assert usage.complete is False
    assert usage.usage.input_tokens == 1200
    assert len(api.bodies) == 1


@pytest.mark.req("RNF-08")
def test_un_corte_de_la_conexion_o_un_flujo_incompleto_es_no_disponible():
    cut = _streaming(_Body(_start(), *_text(0, "Hola")[:2], fail=httpx2.ReadError("corte")))
    incomplete = _sse(_start(), _text(0, "Hola"))

    for response in (cut, incomplete):
        events, error = collect_until_error(Api(response).llm().stream_chat(chat_request("h")))
        assert type(error) is LlmUnavailableError
        assert error.__cause__ is None
        # La entrada, ya; el texto; y lo gastado hasta el corte.
        assert [type(event) for event in events[:2]] == [UsageReported, TextDelta]
        assert isinstance(events[-1], UsageReported)
        assert events[-1].complete is False


@pytest.mark.req("RNF-08")
def test_el_sdk_reintenta_solo_antes_del_primer_byte():
    api = Api(_error(529, "overloaded_error", **{"retry-after-ms": "1"}), _answer("Hola"))

    events = collect(api.llm(max_retries=1).stream_chat(chat_request("h")))

    assert isinstance(events[-1], ChatFinished)
    assert len(api.bodies) == 2


@pytest.mark.req("RNF-08")
def test_tiempo_agotado_hasta_el_primer_evento():
    slow = _streaming(_Body(_start(), *_end("end_turn"), pause=1.0, pause_after=0))

    events, error = collect_until_error(
        Api(slow).llm(first_event_timeout=0.05).stream_chat(chat_request("h"))
    )

    assert type(error) is LlmUnavailableError
    assert events == []


@pytest.mark.req("RNF-08")
def test_tiempo_agotado_en_total_con_el_flujo_ya_abierto():
    parts = (_start(), *_text(0, "Hola"), *_end("end_turn"))
    slow = _streaming(_Body(*parts, pause=1.0, pause_after=3))

    events, error = collect_until_error(
        Api(slow).llm(first_event_timeout=0.5, total_timeout=0.1).stream_chat(chat_request("h"))
    )

    # Sigue siendo «no disponible», pero el interruptor no lo cuenta como fallo (S6-07).
    assert type(error) is LlmStreamTimeoutError
    assert isinstance(error, LlmUnavailableError)
    assert isinstance(events[-1], UsageReported)
    assert events[-1].complete is False


@pytest.mark.req("RNF-08")
def test_is_available_mira_la_configuracion_sin_llamar_a_la_api():
    api = Api()
    assert asyncio.run(api.llm().is_available()) is True
    assert asyncio.run(api.llm(StaticAiSettings()).is_available()) is False
    assert api.bodies == []


# ---------------------------------------------------------------- logs


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM02")
def test_los_logs_solo_llevan_metadatos(captured_logs):
    message = "Presupuesto para [CLIENTE_1] en [DIRECCION_1]"
    collect(Api(_answer(SECRET_TEXT)).llm().stream_chat(chat_request(message)))
    collect_until_error(Api(_error(500, "api_error")).llm().stream_chat(chat_request(message)))
    collect_until_error(
        Api(_answer(SECRET_TEXT, stop_reason="refusal")).llm().stream_chat(chat_request(message))
    )

    logs = captured_logs.getvalue()
    events = [json.loads(line) for line in logs.splitlines()]
    assert {event["event"] for event in events} >= {"llm_peticion", "llm_error"}
    request_log = next(event for event in events if event["event"] == "llm_peticion")
    assert request_log["tokens_cache_lectura"] == 900
    assert request_log["prompt"] == "chat/5"
    assert request_log["request_id"] == "req_prueba"
    for forbidden in (
        "[CLIENTE_1]",
        "Presupuesto",
        SECRET_TEXT,
        API_KEY,
        "error simulado",
        "firma",
    ):
        assert forbidden not in logs


@pytest.mark.owasp("LLM02")
@pytest.mark.req("RN-11")
def test_la_clave_y_el_contenido_no_aparecen_en_las_representaciones():
    assert API_KEY not in repr(Api().llm())
    request = chat_request("Presupuesto para [CLIENTE_1]", history=[("user", "Hola [CLIENTE_1]")])
    assert "CLIENTE" not in repr(request)
    events = collect(Api(_answer(SECRET_TEXT)).llm().stream_chat(request))
    for event in events:
        assert SECRET_TEXT not in repr(event)
        assert "firma" not in repr(event)


@pytest.mark.req("RNF-08")
def test_si_quien_consume_abandona_la_respuesta_el_flujo_se_cierra():
    closed: list[bool] = []

    class _Tracked(_Body):
        async def aclose(self) -> None:
            closed.append(True)

    response = _streaming(_Tracked(_start(), *_text(0, "uno", "dos"), *_end("end_turn")))

    async def first_text_only() -> None:
        stream = cast(
            "AsyncGenerator[ChatEvent]", Api(response).llm().stream_chat(chat_request("h"))
        )
        # La entrada se sabe antes que el texto: al parar ya no habría a quién decírsela.
        first = await anext(stream)
        assert isinstance(first, UsageReported)
        assert (first.usage.input_tokens, first.complete) == (1200, False)
        assert isinstance(await anext(stream), TextDelta)
        await stream.aclose()

    asyncio.run(first_text_only())

    assert closed == [True]
