"""Admisión del turno del chat antes de guardar ni seudonimizar nada (S6-04, ADR-028, RNF-08).

Una cuenta sin cupo, con el tope global alcanzado, con la ruta sin modelo o
con el interruptor abierto no llega a guardar el mensaje, abrir la traza ni
seudonimizar el historial: el flujo del turno es solo el error.
"""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.application.agent.circuit_breaker import (
    CircuitBreakerSettings,
    LlmCircuitBreaker,
)
from kapataz.application.agent.events import AgentEvent, TurnFinished, TurnStarted
from kapataz.application.ai_usage.chat_admission import ChatAdmissionGate
from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus
from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasTable,
    SanitizedPrompt,
)
from kapataz.application.ports.structured_llm import (
    GlobalLimitReachedError,
    LlmLimitReachedError,
    LlmNotConfiguredError,
    LlmRoute,
    LlmUnavailableError,
)
from kapataz.application.use_cases.stream_chat_reply import StreamChatReply
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import TokenCount
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_llm import FakeReply
from kapataz.infrastructure.llm.static_ai_settings import StaticAiSettings
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.agent_support import NOW, TENANT, USER, agent
from tests.ai_usage_support import meter
from tests.fakes.memory_uow import AiUsageRecord, MemoryUnitOfWorkFactory
from tests.fakes.recording import RecordingLlm

pytestmark = [pytest.mark.req("RF-UC-02"), pytest.mark.owasp("LLM10")]


class _CountingPseudonymizer:
    """``FakePseudonymizer`` que cuenta las llamadas: si no hay ninguna, no se gastó CPU."""

    def __init__(self) -> None:
        self.calls = 0
        self._inner = FakePseudonymizer()

    async def pseudonymize(
        self,
        text: str,
        *,
        dictionary: AccountDictionary,
        aliases: AliasTable,
        ocr: bool = False,
        reuse_aliases: bool = False,
    ) -> SanitizedPrompt:
        self.calls += 1
        return await self._inner.pseudonymize(
            text, dictionary=dictionary, aliases=aliases, ocr=ocr, reuse_aliases=reuse_aliases
        )


class _Admission:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.tenants: list[TenantId] = []

    async def admit(self, tenant_id: TenantId) -> None:
        self.tenants.append(tenant_id)
        if self.error is not None:
            raise self.error


def _spend(factory: MemoryUnitOfWorkFactory, tenant: TenantId, input_tokens: int) -> None:
    entry = AiUsageEntry(
        id=uuid4(),
        tenant_id=tenant,
        route=LlmRoute.CHAT,
        source_document_id=None,
        reserved_tokens=0,
        started_at=NOW,
    )
    factory.state.ai_usage[entry.id] = AiUsageRecord(
        entry,
        status=AiUsageStatus.COMPLETED,
        model="fake-llm",
        tokens=TokenCount(input_tokens=input_tokens),
        finished_at=NOW,
    )


def _drain(use_case: StreamChatReply) -> tuple[list[AgentEvent], Exception | None]:
    async def run() -> tuple[list[AgentEvent], Exception | None]:
        events: list[AgentEvent] = []
        stream = await use_case.start(USER, "¿Cuánto le facturé a Marta?")
        try:
            async for event in stream:
                events.append(event)  # noqa: PERF401 - también los de antes del error
        except Exception as error:  # noqa: BLE001 - la prueba mira qué error llega
            return events, error
        return events, None

    return asyncio.run(run())


@pytest.mark.parametrize(
    "error",
    [
        LlmLimitReachedError("límite"),
        GlobalLimitReachedError("tope global"),
        LlmNotConfiguredError("sin modelo"),
        LlmUnavailableError("interruptor abierto"),
    ],
    ids=["limite", "tope-global", "sin-modelo", "interruptor"],
)
def test_sin_admision_el_turno_no_guarda_ni_seudonimiza_ni_llama_al_modelo(error):
    llm = RecordingLlm(script=[FakeReply(text="Hola.")])
    pseudonymizer = _CountingPseudonymizer()
    setup = agent(llm, pseudonymizer=pseudonymizer)
    admission = _Admission(error)
    use_case = StreamChatReply(setup.orchestrator, FakeSubscriptions(), admission=admission)

    events, raised = _drain(use_case)

    assert events == []
    assert raised is error
    assert admission.tenants == [TENANT]
    assert pseudonymizer.calls == 0
    assert setup.store.conversations == {}
    assert setup.store.runs == {}
    assert llm.received == []


def test_con_admision_el_turno_sigue_como_siempre():
    llm = RecordingLlm(script=[FakeReply(text="Hola.")])
    pseudonymizer = _CountingPseudonymizer()
    setup = agent(llm, pseudonymizer=pseudonymizer)
    admission = _Admission()
    use_case = StreamChatReply(setup.orchestrator, FakeSubscriptions(), admission=admission)

    events, raised = _drain(use_case)

    assert raised is None
    assert isinstance(events[0], TurnStarted)
    assert isinstance(events[-1], TurnFinished)
    assert admission.tenants == [TENANT]
    assert pseudonymizer.calls > 0
    assert len(llm.received) == 1


# --------------------------------------------------------- AiUsageMeter.check_admission


def test_la_admision_del_contador_no_reserva_nada():
    factory = MemoryUnitOfWorkFactory()

    asyncio.run(meter(factory).check_admission(TENANT, LlmRoute.CHAT))

    assert factory.state.ai_usage == {}


def test_la_admision_del_contador_rechaza_la_cuenta_sin_cupo_con_su_renovacion():
    factory = MemoryUnitOfWorkFactory()
    _spend(factory, TENANT, input_tokens=1_000)

    with pytest.raises(LlmLimitReachedError) as raised:
        asyncio.run(meter(factory, limit=1_000).check_admission(TENANT, LlmRoute.CHAT))

    assert not isinstance(raised.value, GlobalLimitReachedError)
    assert raised.value.period_end is not None


def test_la_admision_del_contador_rechaza_con_el_tope_global_aunque_la_cuenta_tenga_cupo():
    factory = MemoryUnitOfWorkFactory()
    _spend(factory, TenantId(uuid4()), input_tokens=1_000)

    with pytest.raises(GlobalLimitReachedError):
        asyncio.run(
            meter(factory, limit=100_000, global_limit=1_000).check_admission(TENANT, LlmRoute.CHAT)
        )


def test_la_admision_del_contador_rechaza_la_ruta_sin_modelo():
    factory = MemoryUnitOfWorkFactory()

    with pytest.raises(LlmNotConfiguredError):
        asyncio.run(
            meter(factory, settings=StaticAiSettings({})).check_admission(TENANT, LlmRoute.CHAT)
        )


# ------------------------------------------------------------------ ChatAdmissionGate


@pytest.mark.req("RNF-08")
def test_la_puerta_rechaza_con_el_interruptor_abierto_sin_mirar_el_contador():
    clock = FrozenClock(NOW)
    breaker = LlmCircuitBreaker(
        clock, CircuitBreakerSettings(failure_threshold=1, cooldown=timedelta(seconds=60))
    )
    breaker.record_failure()
    factory = MemoryUnitOfWorkFactory()
    _spend(factory, TENANT, input_tokens=1_000)
    gate = ChatAdmissionGate(breaker=breaker, meter=meter(factory, limit=1_000))

    with pytest.raises(LlmUnavailableError) as raised:
        asyncio.run(gate.admit(TENANT))

    # El del interruptor, no el del límite: no ha llegado a leer el uso.
    assert not isinstance(raised.value, LlmLimitReachedError)


def test_la_puerta_con_el_interruptor_cerrado_pasa_al_contador():
    breaker = LlmCircuitBreaker(FrozenClock(NOW))
    factory = MemoryUnitOfWorkFactory()
    _spend(factory, TENANT, input_tokens=1_000)
    gate = ChatAdmissionGate(breaker=breaker, meter=meter(factory, limit=1_000))

    with pytest.raises(LlmLimitReachedError):
        asyncio.run(gate.admit(TENANT))


def test_la_puerta_sin_contador_ni_interruptor_deja_pasar():
    asyncio.run(ChatAdmissionGate().admit(TENANT))
