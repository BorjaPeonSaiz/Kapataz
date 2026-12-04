"""StreamChatReply: lo que se comprueba antes de abrir el flujo y la restitución (RN-11)."""

import asyncio
from uuid import UUID

import pytest

from kapataz.application.agent.events import AgentEvent, AnswerText, TurnFinished, TurnStarted
from kapataz.application.ports.agent import ConversationNotFoundError
from kapataz.application.use_cases.stream_chat_reply import (
    InvalidChatMessageError,
    StreamChatReply,
)
from kapataz.domain.accounts.errors import SubscriptionInactiveError
from kapataz.domain.assistant.ids import ConversationId
from kapataz.infrastructure.llm.fake_llm import FakeReply
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.agent_support import TENANT, USER, agent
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
