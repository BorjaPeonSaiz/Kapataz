"""StreamChatReply: lo que se comprueba antes de abrir el flujo y la restitución (RN-11)."""

import asyncio
from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from kapataz.application.agent.events import AgentEvent, AnswerText, TurnFinished, TurnStarted
from kapataz.application.ai_usage.metering import AiUsagePolicy
from kapataz.application.ai_usage.monthly_usage import MonthlyUsageReader, UsageStatus
from kapataz.application.ports.agent import ConversationNotFoundError
from kapataz.application.use_cases.stream_chat_reply import (
    InvalidChatMessageError,
    StreamChatReply,
)
from kapataz.domain.accounts.errors import SubscriptionInactiveError
from kapataz.domain.ai_usage.model import AiLimits, MonthlyTokenLimit
from kapataz.domain.assistant.ids import ConversationId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_llm import FakeReply
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.agent_support import TENANT, USER, agent
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.fakes.recording import RecordingLlm
from tests.interpretation_support import CUSTOMER_NAME, CUSTOMER_NIF, StaticDictionary


def _use_case(
    llm: RecordingLlm,
    dictionaries: StaticDictionary | None = None,
    subscriptions: FakeSubscriptions | None = None,
) -> StreamChatReply:
    setup = agent(llm, dictionaries=dictionaries)
    return StreamChatReply(setup.orchestrator, subscriptions or FakeSubscriptions())


def _events(use_case: StreamChatReply, message: str, conversation_id=None) -> list[AgentEvent]:
    async def run() -> list[AgentEvent]:
        stream = await use_case.start(USER, message, conversation_id)
        return [event async for event in stream]

    return asyncio.run(run())


def _text(events: list[AgentEvent]) -> str:
    return "".join(event.text for event in events if isinstance(event, AnswerText))


@pytest.mark.req("RN-11")
@pytest.mark.req("RNF-17")
@pytest.mark.owasp("LLM02")
def test_los_datos_registrados_de_la_cuenta_no_llegan_al_modelo():
    dictionaries = StaticDictionary()
    llm = RecordingLlm(script=[FakeReply(text="Hecho para [CLIENTE_1].")])

    events = _events(
        _use_case(llm, dictionaries), f"Factura para {CUSTOMER_NAME}, NIF {CUSTOMER_NIF}"
    )

    [request] = llm.received
    assert CUSTOMER_NAME not in request.message.text
    assert CUSTOMER_NIF not in request.message.text
    assert dictionaries.tenants == [TENANT]
    # El usuario lee el dato real, restituido en el servidor.
    assert _text(events) == f"Hecho para {CUSTOMER_NAME}."
    assert isinstance(events[0], TurnStarted)
    assert isinstance(events[-1], TurnFinished)


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM05")
def test_un_seudonimo_que_no_es_de_esta_peticion_no_se_restituye():
    llm = RecordingLlm(script=[FakeReply(text="Hablé con [CLIENTE_7].")])

    assert _text(_events(_use_case(llm), "hola")) == "Hablé con [CLIENTE_7]."


@pytest.mark.req("RF-CO-01")
@pytest.mark.parametrize("message", ["", "   ", "x" * 4001])
def test_un_mensaje_vacio_o_largo_se_rechaza_antes_de_abrir_el_flujo(message):
    llm = RecordingLlm(script=[])

    with pytest.raises(InvalidChatMessageError):
        _events(_use_case(llm), message)
    assert llm.received == []


@pytest.mark.req("RN-12")
def test_sin_suscripcion_activa_no_se_abre_el_flujo():
    subscriptions = FakeSubscriptions()
    subscriptions.deactivate(TENANT)
    llm = RecordingLlm(script=[])

    with pytest.raises(SubscriptionInactiveError):
        _events(_use_case(llm, subscriptions=subscriptions), "hola")
    assert llm.received == []


@pytest.mark.req("RF-CO-01")
def test_una_conversacion_ajena_o_inexistente_se_rechaza_antes_de_abrir_el_flujo():
    llm = RecordingLlm(script=[])

    with pytest.raises(ConversationNotFoundError):
        _events(_use_case(llm), "hola", ConversationId(UUID(int=404)))
    assert llm.received == []


class _FailingUsage:
    async def status(self, tenant_id):
        raise RuntimeError(tenant_id)


@pytest.mark.req("RF-UC-01")
def test_tras_el_turno_llega_el_uso_del_mes_y_si_no_se_lee_el_turno_termina_igual(caplog):
    clock = FrozenClock(datetime(2026, 12, 8, 10, 0, tzinfo=UTC))
    factory = MemoryUnitOfWorkFactory()
    reader = MonthlyUsageReader(factory, clock, AiUsagePolicy(AiLimits(MonthlyTokenLimit(1_000))))
    working = StreamChatReply(
        agent(RecordingLlm(script=[FakeReply(text="Hola.")])).orchestrator,
        FakeSubscriptions(),
        reader,
    )
    broken = StreamChatReply(
        agent(RecordingLlm(script=[FakeReply(text="Hola.")])).orchestrator,
        FakeSubscriptions(),
        _FailingUsage(),  # type: ignore[arg-type]
    )

    events = _events(working, "hola")
    without_usage = _events(broken, "hola")

    assert isinstance(events[-2], TurnFinished)
    assert events[-1] == UsageStatus(
        percent_used=0,
        near_limit=False,
        limit_reached=False,
        period_end=datetime(2027, 1, 1, tzinfo=ZoneInfo("Europe/Madrid")),
        used_tokens=0,
        limit_tokens=1_000,
    )
    assert isinstance(without_usage[-1], TurnFinished)
    assert "uso_de_ia_no_leido tipo=RuntimeError" in caplog.text
