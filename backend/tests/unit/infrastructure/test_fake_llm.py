"""FakeLlm guionizable: el gemelo de ClaudeLlm para el CI cumple el mismo contrato (ADR-008)."""

import asyncio

import pytest

from kapataz.application.ports.llm import (
    AgentStep,
    ChatFinished,
    FinishReason,
    LlmUnavailableError,
    TextDelta,
    ToolCallRequested,
    ToolResult,
    UsageReported,
)
from kapataz.application.ports.model_turn import mint_model_turn, model_turn_payload
from kapataz.application.ports.structured_llm import (
    LlmInvalidOutputError,
    LlmNotConfiguredError,
    LlmRefusalError,
    LlmRequestError,
)
from kapataz.infrastructure.llm.fake_llm import (
    DEFAULT_REPLY,
    FakeFailure,
    FakeLlm,
    FakeReply,
    FakeToolCall,
)
from tests.chat_support import SEARCH_TOOL, chat_request, collect, collect_until_error, sanitized

pytestmark = pytest.mark.infra("doble FakeLlm guionizable (ADR-008)")


def _texts(events) -> list[str]:
    return [event.text for event in events if isinstance(event, TextDelta)]


def test_sin_guion_responde_la_demo_palabra_a_palabra():
    llm = FakeLlm()
    events = collect(llm.stream_chat(chat_request("hola")))

    assert "".join(_texts(events)) == DEFAULT_REPLY
    assert _texts(events) == list(llm.chunks)
    assert isinstance(events[-2], UsageReported)
    assert isinstance(events[-1], ChatFinished)
    assert events[-1].stop_reason is FinishReason.END_TURN
    # Sin guion, responde lo mismo siempre.
    assert _texts(collect(llm.stream_chat(chat_request("otra")))) == _texts(events)


def test_el_guion_sigue_un_bucle_con_herramienta_y_respuesta_final():
    llm = FakeLlm(
        script=[
            FakeReply(
                text="Busco.",
                tool_calls=(FakeToolCall("buscar_clientes", {"texto": "[CLIENTE_1]"}),),
            ),
            FakeReply(text="Lo tengo."),
        ]
    )
    first = collect(llm.stream_chat(chat_request("Busca", tools=[SEARCH_TOOL])))

    assert [type(event).__name__ for event in first] == [
        "UsageReported",
        "TextDelta",
        "ToolCallRequested",
        "UsageReported",
        "ChatFinished",
    ]
    call, finished = first[2], first[-1]
    assert isinstance(call, ToolCallRequested)
    assert isinstance(finished, ChatFinished)
    assert finished.stop_reason is FinishReason.TOOL_USE
    assert finished.model_turn.tool_call_ids == (call.call_id,)
    assert model_turn_payload(finished.model_turn) == [
        {"type": "text", "text": "Busco."},
        {
            "type": "tool_use",
            "id": call.call_id,
            "name": "buscar_clientes",
            "input": {"texto": "[CLIENTE_1]"},
        },
    ]

    step = AgentStep(finished.model_turn, (ToolResult(call.call_id, sanitized("1 cliente")),))
    second = collect(llm.stream_chat(chat_request("Busca", tools=[SEARCH_TOOL], steps=[step])))
    assert _texts(second) == ["Lo ", "tengo."]
    assert isinstance(second[-1], ChatFinished)

    with pytest.raises(AssertionError, match="guion"):
        collect(llm.stream_chat(chat_request("otra más")))


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (FakeFailure.RATE_LIMITED, LlmUnavailableError),
        (FakeFailure.SERVER_ERROR, LlmUnavailableError),
        (FakeFailure.BAD_REQUEST, LlmRequestError),
        (FakeFailure.NOT_CONFIGURED, LlmNotConfiguredError),
    ],
)
def test_los_fallos_antes_del_flujo_no_emiten_nada(failure, error):
    llm = FakeLlm(script=[FakeReply(text="no sale", failure=failure)])

    events, caught = collect_until_error(llm.stream_chat(chat_request("h")))

    assert type(caught) is error
    assert events == []


def test_corte_a_mitad_rechazo_y_max_tokens_como_el_adaptador_real():
    llm = FakeLlm(
        script=[
            FakeReply(text="uno dos tres", failure=FakeFailure.CUT, fail_after_chunks=2),
            FakeReply(text="uno dos tres", failure=FakeFailure.REFUSAL, fail_after_chunks=1),
            FakeReply(text="uno dos tres", failure=FakeFailure.MAX_TOKENS),
        ]
    )

    events, error = collect_until_error(llm.stream_chat(chat_request("h")))
    assert type(error) is LlmUnavailableError
    assert _texts(events) == ["uno ", "dos "]
    assert isinstance(events[-1], UsageReported)
    assert events[-1].complete is False

    events, error = collect_until_error(llm.stream_chat(chat_request("h")))
    assert isinstance(error, LlmRefusalError)
    assert error.stop_reason == "refusal"
    assert _texts(events) == ["uno "]
    assert isinstance(events[-1], UsageReported)

    events, error = collect_until_error(llm.stream_chat(chat_request("h")))
    assert isinstance(error, LlmInvalidOutputError)
    assert error.truncated is True
    assert "".join(_texts(events)) == "uno dos tres"


def test_rechaza_los_bloques_de_otro_adaptador():
    turn = mint_model_turn([], producer="claude", model="x", tool_call_ids=("toolu_1",))
    step = AgentStep(turn, (ToolResult("toolu_1", sanitized("ok")),))

    with pytest.raises(LlmRequestError):
        collect(FakeLlm().stream_chat(chat_request("h", steps=[step])))


def test_modo_demo_con_caida_y_api_no_disponible():
    events, error = collect_until_error(
        FakeLlm("a b c", fail_after_chunks=1).stream_chat(chat_request("h"))
    )
    assert type(error) is LlmUnavailableError
    assert _texts(events) == ["a "]
    assert asyncio.run(FakeLlm(available=False).is_available()) is False
    assert asyncio.run(FakeLlm().is_available()) is True


def test_los_tokens_son_una_estimacion_determinista():
    llm = FakeLlm(script=[FakeReply(text="Hola"), FakeReply(text="Hola")])
    first = collect(llm.stream_chat(chat_request("Un mensaje bastante largo")))
    second = collect(llm.stream_chat(chat_request("Un mensaje bastante largo")))

    assert first[-2] == second[-2]
    usage = first[-2]
    assert isinstance(usage, UsageReported)
    assert usage.usage.input_tokens > 0
