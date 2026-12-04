"""StreamChatReply con LlmPort: diccionario de la cuenta y restitución (RN-11, ADR-030)."""

import asyncio
from uuid import UUID

import pytest

from kapataz.application.ports.structured_llm import LlmInvalidOutputError
from kapataz.application.use_cases.stream_chat_reply import StreamChatReply
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId, TenantId, UserId
from kapataz.infrastructure.llm.fake_llm import FakeReply, FakeToolCall
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.fakes.recording import RecordingLlm
from tests.interpretation_support import CUSTOMER_NAME, CUSTOMER_NIF, StaticDictionary

TENANT = TenantId(UUID(int=1))
USER = AuthenticatedUser(
    user_id=UserId(UUID(int=2)),
    tenant_id=TENANT,
    email="ana@example.com",
    session_id=SessionId(UUID(int=3)),
)


def _reply(llm: RecordingLlm, message: str, dictionaries: StaticDictionary | None = None) -> str:
    use_case = StreamChatReply(
        llm, FakePseudonymizer(), dictionaries or StaticDictionary(), FakeSubscriptions()
    )

    async def run() -> str:
        chunks = await use_case.start(USER, message)
        return "".join([chunk async for chunk in chunks])

    return asyncio.run(run())


@pytest.mark.req("RN-11")
@pytest.mark.req("RNF-17")
@pytest.mark.owasp("LLM02")
def test_los_datos_registrados_de_la_cuenta_no_llegan_al_modelo():
    dictionaries = StaticDictionary()
    llm = RecordingLlm(script=[FakeReply(text="Hecho para [CLIENTE_1].")])

    shown = _reply(llm, f"Factura para {CUSTOMER_NAME}, NIF {CUSTOMER_NIF}", dictionaries)

    [request] = llm.received
    assert CUSTOMER_NAME not in request.message.text
    assert CUSTOMER_NIF not in request.message.text
    assert dictionaries.tenants == [TENANT]
    # El usuario lee el dato real, restituido en el servidor.
    assert shown == f"Hecho para {CUSTOMER_NAME}."


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM05")
def test_un_seudonimo_que_no_es_de_esta_peticion_no_se_restituye():
    llm = RecordingLlm(script=[FakeReply(text="Hablé con [CLIENTE_7].")])

    assert _reply(llm, "hola") == "Hablé con [CLIENTE_7]."


@pytest.mark.req("RF-CO-01")
@pytest.mark.owasp("LLM06")
def test_una_llamada_a_herramienta_no_ofrecida_corta_la_respuesta():
    llm = RecordingLlm(script=[FakeReply(tool_calls=(FakeToolCall("buscar_clientes"),))])

    with pytest.raises(LlmInvalidOutputError):
        _reply(llm, "hola")
