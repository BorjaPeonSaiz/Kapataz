"""RecordingChatLlm: la captura del chat de docs/04 §3.3, sin la API de pago (ADR-008).

Graba lo que sale hacia el modelo (solo texto seudonimizado y los bloques del
propio modelo), la respuesta o el error. Corre en CI: no es ``llm``.
"""

import asyncio
from typing import TYPE_CHECKING, cast
from uuid import UUID

import pytest

from kapataz.application.agent.events import AnswerText
from kapataz.application.ports.llm import (
    AgentStep,
    ChatEvent,
    ChatFinished,
    ToolCallRequested,
    ToolResult,
)
from kapataz.application.ports.structured_llm import LlmRefusalError
from kapataz.application.use_cases.stream_chat_reply import StreamChatReply
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId, TenantId, UserId
from kapataz.infrastructure.llm.fake_llm import FakeFailure, FakeLlm, FakeReply, FakeToolCall
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.agent_support import agent
from tests.chat_support import (
    SEARCH_TOOL,
    chat_request,
    collect,
    collect_until_error,
    sanitized,
)
from tests.evals.recording_chat import RecordingChatLlm, read_chat_recording
from tests.interpretation_support import (
    CUSTOMER_ADDRESS,
    CUSTOMER_NAME,
    CUSTOMER_NIF,
    StaticDictionary,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

pytestmark = [pytest.mark.req("RNF-17"), pytest.mark.owasp("LLM02")]

USER = AuthenticatedUser(
    user_id=UserId(UUID(int=2)),
    tenant_id=TenantId(UUID(int=1)),
    email="ana@example.com",
    session_id=SessionId(UUID(int=3)),
)


def test_la_captura_del_chat_no_lleva_datos_registrados():
    recording = RecordingChatLlm(FakeLlm(script=[FakeReply(text="Vale, [CLIENTE_1].")]))
    use_case = StreamChatReply(
        agent(
            recording, pseudonymizer=FakePseudonymizer(), dictionaries=StaticDictionary()
        ).orchestrator,
        FakeSubscriptions(),
    )
    message = f"Presupuesto para {CUSTOMER_NAME} ({CUSTOMER_NIF}), obra en {CUSTOMER_ADDRESS}"

    async def run() -> str:
        events = await use_case.start(USER, message)
        return "".join([event.text async for event in events if isinstance(event, AnswerText)])

    shown = asyncio.run(run())

    [call] = recording.calls
    for leaked in (CUSTOMER_NAME, CUSTOMER_NIF, CUSTOMER_ADDRESS):
        assert leaked not in call.payload
        assert leaked not in call.to_json()
    assert "[CLIENTE_1]" in call.message
    assert call.reply_text == "Vale, [CLIENTE_1]."
    assert shown == f"Vale, {CUSTOMER_NAME}."
    assert (call.outcome, call.stop_reason, call.system_name) == ("ok", "end_turn", "chat")


def test_graba_las_iteraciones_del_turno_y_se_relee(tmp_path):
    path = tmp_path / "chat.jsonl"
    recording = RecordingChatLlm(
        FakeLlm(
            script=[
                FakeReply(tool_calls=(FakeToolCall("buscar_clientes", {"texto": "[CLIENTE_1]"}),)),
                FakeReply(text="Encontrado."),
            ]
        ),
        path=path,
    )
    first = collect(recording.stream_chat(chat_request("Busca", tools=[SEARCH_TOOL])))
    call = next(event for event in first if isinstance(event, ToolCallRequested))
    finished = first[-1]
    assert isinstance(finished, ChatFinished)
    step = AgentStep(finished.model_turn, (ToolResult(call.call_id, sanitized("<dato>1</dato>")),))
    collect(recording.stream_chat(chat_request("Busca", tools=[SEARCH_TOOL], steps=[step])))

    calls = read_chat_recording(path)
    assert calls == recording.calls
    assert calls[0].tool_calls == [
        {"call_id": call.call_id, "name": "buscar_clientes", "arguments": {"texto": "[CLIENTE_1]"}}
    ]
    assert calls[0].tools[0]["name"] == "buscar_clientes"
    [step_record] = calls[1].steps
    assert step_record["results"] == [
        {"call_id": call.call_id, "content": "<dato>1</dato>", "is_error": False}
    ]
    assert "<dato>1</dato>" in calls[1].payload
    assert calls[1].usage is not None
    assert calls[1].reply_text == "Encontrado."


def test_graba_los_errores_y_las_respuestas_abandonadas():
    recording = RecordingChatLlm(
        FakeLlm(
            script=[
                FakeReply(text="uno dos", failure=FakeFailure.REFUSAL),
                FakeReply(failure=FakeFailure.RATE_LIMITED),
                FakeReply(text="uno dos tres"),
            ]
        )
    )
    _, error = collect_until_error(recording.stream_chat(chat_request("h")))
    assert isinstance(error, LlmRefusalError)
    collect_until_error(recording.stream_chat(chat_request("h")))

    async def first_event_only() -> None:
        stream = cast("AsyncGenerator[ChatEvent]", recording.stream_chat(chat_request("h")))
        await anext(stream)
        await stream.aclose()

    asyncio.run(first_event_only())

    refusal, unavailable, abandoned = recording.calls
    assert (refusal.outcome, refusal.stop_reason, refusal.usage is not None) == (
        "refusal",
        "refusal",
        True,
    )
    assert (unavailable.outcome, unavailable.usage) == ("unavailable", None)
    assert abandoned.outcome == "abandoned"
