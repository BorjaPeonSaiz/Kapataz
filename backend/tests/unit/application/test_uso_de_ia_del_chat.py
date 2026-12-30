"""Uso de IA del chat: cada petición del turno se cuenta en la cuenta y en su traza (ADR-028).

``MeteredLlm`` envuelve el ``LlmPort`` del chat: comprueba el límite antes de
cada petición del bucle, reserva su entrada estimada y su tope de salida
ponderados, y la cierra con los tokens que informa la API, también si falla.
"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
from uuid import uuid4

import pytest

from kapataz.application.agent.events import AnswerText
from kapataz.application.agent.results import ToolOutput
from kapataz.application.ai_usage.metering import (
    LIMIT_REACHED_MESSAGE,
    MeteredLlm,
    estimated_chat_input_tokens,
)
from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus
from kapataz.application.ports.llm import TextDelta
from kapataz.application.ports.structured_llm import (
    LlmLimitReachedError,
    LlmRefusalError,
    LlmRoute,
    LlmUnavailableError,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import CostWeights, TokenCount
from kapataz.domain.assistant.ids import AgentRunId
from kapataz.domain.assistant.tools import ToolName
from kapataz.infrastructure.llm.fake_llm import FakeFailure, FakeReply, FakeToolCall
from tests.agent_support import USER, ScriptedExecutor, agent, run_turn
from tests.ai_usage_support import NOW, meter
from tests.chat_support import chat_request, collect, collect_until_error
from tests.fakes.memory_uow import AiUsageRecord, MemoryUnitOfWorkFactory
from tests.fakes.recording import RecordingLlm

pytestmark = [pytest.mark.req("RF-UC-01"), pytest.mark.owasp("LLM10")]

TENANT = TenantId(uuid4())
RUN = AgentRunId(uuid4())


def _rows(factory: MemoryUnitOfWorkFactory) -> list[AiUsageRecord]:
    return [row for row in factory.state.ai_usage.values() if row.tenant_id == TENANT]


def _spend(factory: MemoryUnitOfWorkFactory, tokens: TokenCount) -> None:
    entry = AiUsageEntry(
        id=uuid4(),
        tenant_id=TENANT,
        route=LlmRoute.CHAT,
        source_document_id=None,
        reserved_tokens=0,
        started_at=NOW,
    )
    factory.state.ai_usage[entry.id] = AiUsageRecord(
        entry, status=AiUsageStatus.COMPLETED, model="fake-llm", tokens=tokens, finished_at=NOW
    )


def test_cada_peticion_del_chat_queda_con_su_cuenta_ruta_turno_y_tokens():
    factory = MemoryUnitOfWorkFactory()
    llm = RecordingLlm(script=[FakeReply(text="Hola, ¿qué tal?")])
    metered = MeteredLlm(llm, meter(factory), TENANT, RUN)
    request = chat_request("hola")

    collect(metered.stream_chat(request))

    [row] = _rows(factory)
    assert row.entry.route is LlmRoute.CHAT
    assert row.entry.agent_run_id == RUN
    assert row.entry.source_document_id is None
    assert row.status is AiUsageStatus.COMPLETED
    assert row.model == "fake-llm"
    assert row.tokens.output_tokens > 0
    # La reserva es la entrada estimada y el tope de salida, ponderados.
    assert row.entry.reserved_tokens == CostWeights().cost(
        input_tokens=estimated_chat_input_tokens(request),
        output_tokens=request.max_output_tokens,
    )


@pytest.mark.req("RF-UC-02")
def test_con_el_limite_agotado_el_chat_no_llama_al_modelo():
    factory = MemoryUnitOfWorkFactory()
    _spend(factory, TokenCount(input_tokens=10_000))
    llm = RecordingLlm(script=[FakeReply(text="No debería salir.")])
    metered = MeteredLlm(llm, meter(factory, limit=10_000), TENANT, RUN)

    _, error = collect_until_error(metered.stream_chat(chat_request("hola")))

    assert isinstance(error, LlmLimitReachedError)
    assert str(error) == LIMIT_REACHED_MESSAGE
    assert llm.received == []


@pytest.mark.req("RF-UC-02")
def test_el_limite_cuenta_el_coste_ponderado_no_los_tokens_sin_mas():
    # 2.100 tokens de salida cuestan como 10.500 de entrada: agotan un límite de 10.000.
    factory = MemoryUnitOfWorkFactory()
    _spend(factory, TokenCount(output_tokens=2_100))
    llm = RecordingLlm(script=[FakeReply(text="No debería salir.")])
    metered = MeteredLlm(llm, meter(factory, limit=10_000), TENANT, RUN)

    _, error = collect_until_error(metered.stream_chat(chat_request("hola")))

    assert isinstance(error, LlmLimitReachedError)


@pytest.mark.req("RNF-08")
@pytest.mark.parametrize(
    ("reply", "error_type"),
    [
        (FakeReply(text="uno dos tres", failure=FakeFailure.CUT, fail_after_chunks=2), None),
        (FakeReply(text="uno dos", failure=FakeFailure.REFUSAL), LlmRefusalError),
        (FakeReply(failure=FakeFailure.SERVER_ERROR), LlmUnavailableError),
    ],
)
def test_una_peticion_que_falla_se_cierra_con_lo_que_informo_la_api(reply, error_type):
    factory = MemoryUnitOfWorkFactory()
    metered = MeteredLlm(RecordingLlm(script=[reply]), meter(factory), TENANT, RUN)

    _, error = collect_until_error(metered.stream_chat(chat_request("hola")))

    assert error is not None
    if error_type is not None:
        assert isinstance(error, error_type)
    [row] = _rows(factory)
    assert row.status is AiUsageStatus.FAILED
    assert row.finished_at is not None


def test_cada_iteracion_del_turno_se_cuenta_y_lleva_el_mismo_turno():
    factory = MemoryUnitOfWorkFactory()
    llm = RecordingLlm(
        script=[
            FakeReply(tool_calls=(FakeToolCall("buscar_clientes", {"texto": "Marta"}),)),
            FakeReply(text="Hecho."),
        ]
    )
    usage_meter = meter(factory)
    setup = agent(
        llm,
        binder=usage_meter,
        executors={ToolName.SEARCH_CUSTOMERS: ScriptedExecutor(ToolOutput({"clientes": []}))},
    )

    run_turn(setup.orchestrator, "busca a Marta")

    rows = list(factory.state.ai_usage.values())
    run_id = setup.store.only_run().record.id
    assert len(rows) == 2
    assert {row.entry.agent_run_id for row in rows} == {run_id}
    assert all(row.status is AiUsageStatus.COMPLETED for row in rows)


def test_la_segunda_peticion_reserva_tambien_lo_que_vuelve_del_modelo():
    factory = MemoryUnitOfWorkFactory()
    llm = RecordingLlm(script=[FakeReply(text="uno dos tres cuatro"), FakeReply(text="cinco")])
    metered = MeteredLlm(llm, meter(factory), TENANT, RUN)
    request = chat_request("hola")

    async def twice() -> None:
        async for _ in metered.stream_chat(request):
            pass
        async for _ in metered.stream_chat(request):
            pass

    asyncio.run(twice())

    first, second = (row.entry.reserved_tokens for row in _rows(factory))
    assert second > first


def test_llm10_parar_la_respuesta_cuenta_la_entrada_y_lo_ya_emitido():
    factory = MemoryUnitOfWorkFactory()
    text = "palabra " * 30
    metered = MeteredLlm(RecordingLlm(script=[FakeReply(text=text)]), meter(factory), TENANT, RUN)

    async def stop_halfway() -> str:
        shown = ""
        events = metered.stream_chat(chat_request("hola"))
        async for event in events:
            if isinstance(event, TextDelta):
                shown += event.text
                if len(shown) > len(text) / 2:
                    break
        assert isinstance(events, AsyncGenerator)
        await events.aclose()
        return shown

    shown = asyncio.run(stop_halfway())

    [row] = _rows(factory)
    assert row.status is AiUsageStatus.FAILED
    assert row.model == "fake-llm"
    assert row.tokens.input_tokens > 0
    assert row.tokens.output_tokens >= len(shown) / 4


def test_llm10_parar_el_turno_entero_tambien_lo_cuenta():
    factory = MemoryUnitOfWorkFactory()
    setup = agent(
        RecordingLlm(script=[FakeReply(text="uno dos tres " * 20)]), binder=meter(factory)
    )

    async def stop_at_first_word() -> None:
        prepared = await setup.orchestrator.prepare(USER, "hola", None)
        async with aclosing(setup.orchestrator.run(prepared)) as events:
            async for event in events:
                if isinstance(event, AnswerText):
                    break
        # El generador del modelo lo cierra el bucle de eventos al soltarlo.
        for _ in range(20):
            await asyncio.sleep(0)

    asyncio.run(stop_at_first_word())

    [row] = factory.state.ai_usage.values()
    assert row.status is AiUsageStatus.FAILED
    assert row.tokens.input_tokens > 0
    assert row.tokens.output_tokens > 0
