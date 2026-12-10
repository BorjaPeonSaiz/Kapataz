"""Interruptor del chat ante fallos seguidos de Claude (RNF-08, D9 del Bloque 6).

Tras 5 fallos seguidos, 60 s sin llamar al modelo: el chat responde al
momento con ``LlmUnavailableError`` (el evento ``error`` con ``unavailable``).
Con el interruptor abierto no se reserva nada en ``ai_usage``. El tiempo lo da
``FrozenClock``.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from kapataz.application.agent.circuit_breaker import (
    OPEN_MESSAGE,
    CircuitBreakerSettings,
    GuardedBinder,
    LlmCircuitBreaker,
)
from kapataz.application.agent.orchestrator import UnmeteredBinder
from kapataz.application.ports.structured_llm import (
    LlmLimitReachedError,
    LlmNotConfiguredError,
    LlmStreamTimeoutError,
    LlmUnavailableError,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.assistant.ids import AgentRunId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_llm import FakeFailure, FakeReply
from tests.ai_usage_support import meter
from tests.chat_support import chat_request, collect, collect_until_error
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.fakes.recording import RecordingLlm

pytestmark = pytest.mark.req("RNF-08")

NOW = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
TENANT = TenantId(uuid4())
DOWN = FakeReply(failure=FakeFailure.SERVER_ERROR)
OK = FakeReply(text="Hola.")


def _breaker(clock: FrozenClock) -> LlmCircuitBreaker:
    return LlmCircuitBreaker(clock)


def _ask(breaker: LlmCircuitBreaker, llm: RecordingLlm) -> BaseException | None:
    _, error = collect_until_error(breaker.guard(llm).stream_chat(chat_request("hola")))
    return error


def test_cinco_fallos_seguidos_abren_el_interruptor_y_el_sexto_no_llama():
    clock = FrozenClock(NOW)
    breaker = _breaker(clock)
    llm = RecordingLlm(script=[DOWN] * 5)

    for _ in range(5):
        assert isinstance(_ask(breaker, llm), LlmUnavailableError)
    error = _ask(breaker, llm)

    assert isinstance(error, LlmUnavailableError)
    assert str(error) == OPEN_MESSAGE
    assert len(llm.received) == 5
    assert breaker.is_open


def test_cuatro_fallos_no_lo_abren():
    breaker = _breaker(FrozenClock(NOW))
    llm = RecordingLlm(script=[*[DOWN] * 4, OK])

    for _ in range(4):
        _ask(breaker, llm)

    assert not breaker.is_open
    assert _ask(breaker, llm) is None
    assert len(llm.received) == 5


def test_una_respuesta_buena_reinicia_la_racha():
    breaker = _breaker(FrozenClock(NOW))
    llm = RecordingLlm(script=[*[DOWN] * 4, OK, *[DOWN] * 4])

    for _ in range(9):
        _ask(breaker, llm)

    assert not breaker.is_open
    assert breaker.failures == 4


def test_una_respuesta_que_no_sirve_tambien_dice_que_la_api_responde():
    breaker = _breaker(FrozenClock(NOW))
    llm = RecordingLlm(script=[*[DOWN] * 4, FakeReply(failure=FakeFailure.REFUSAL), DOWN])

    for _ in range(6):
        _ask(breaker, llm)

    assert breaker.failures == 1
    assert not breaker.is_open


def test_un_corte_a_mitad_del_flujo_cuenta_como_fallo():
    breaker = _breaker(FrozenClock(NOW))
    cut = FakeReply(text="uno dos tres", failure=FakeFailure.CUT, fail_after_chunks=1)
    llm = RecordingLlm(script=[cut] * 5)

    for _ in range(5):
        _ask(breaker, llm)

    assert breaker.is_open


def test_el_plazo_total_de_una_respuesta_que_ya_llegaba_no_cuenta_como_fallo():
    """S6-07: la API respondía; una respuesta larga no dice que el proveedor esté caído."""
    breaker = _breaker(FrozenClock(NOW))
    slow = FakeReply(text="uno dos tres", failure=FakeFailure.TIMEOUT, fail_after_chunks=2)
    llm = RecordingLlm(script=[*[DOWN] * 4, slow, DOWN, *[slow] * 5])

    errors = [_ask(breaker, llm) for _ in range(11)]

    assert all(isinstance(error, LlmUnavailableError) for error in errors)
    assert isinstance(errors[4], LlmStreamTimeoutError)
    assert breaker.failures == 0
    assert not breaker.is_open
    assert len(llm.received) == 11


def test_pasado_el_minuto_vuelve_a_llamar_y_si_responde_se_cierra():
    clock = FrozenClock(NOW)
    breaker = _breaker(clock)
    llm = RecordingLlm(script=[*[DOWN] * 5, OK])
    for _ in range(5):
        _ask(breaker, llm)

    clock.advance(timedelta(seconds=59))
    assert isinstance(_ask(breaker, llm), LlmUnavailableError)
    assert len(llm.received) == 5

    clock.advance(timedelta(seconds=1))
    assert _ask(breaker, llm) is None
    assert len(llm.received) == 6
    assert not breaker.is_open
    assert breaker.failures == 0


def test_pasado_el_minuto_un_solo_fallo_lo_vuelve_a_abrir():
    clock = FrozenClock(NOW)
    breaker = _breaker(clock)
    llm = RecordingLlm(script=[DOWN] * 6)
    for _ in range(5):
        _ask(breaker, llm)

    clock.advance(timedelta(seconds=60))
    _ask(breaker, llm)

    assert breaker.is_open
    assert str(_ask(breaker, llm)) == OPEN_MESSAGE
    assert len(llm.received) == 6


@pytest.mark.parametrize(
    "error",
    [LlmLimitReachedError("límite"), LlmNotConfiguredError("sin modelo")],
)
def test_ni_el_limite_ni_la_ruta_sin_modelo_cuentan_como_fallo_de_claude(error):
    class Refusing:
        async def is_available(self) -> bool:
            return True

        async def stream_chat(self, request):
            events: tuple[object, ...] = ()  # generador asíncrono que falla sin dar ningún evento
            for event in events:
                yield event
            raise error

    breaker = _breaker(FrozenClock(NOW))
    for _ in range(6):
        _, raised = collect_until_error(breaker.guard(Refusing()).stream_chat(chat_request("a")))
        assert raised is error

    assert breaker.failures == 0
    assert not breaker.is_open


@pytest.mark.req("RF-UC-01")
def test_con_el_interruptor_abierto_no_se_reserva_nada_en_ai_usage():
    clock = FrozenClock(NOW)
    breaker = _breaker(clock)
    factory = MemoryUnitOfWorkFactory()
    binder = GuardedBinder(meter(factory), breaker)
    llm = RecordingLlm(script=[DOWN] * 5)
    for _ in range(5):
        bound = binder.bind_chat(llm, TENANT, agent_run_id=AgentRunId(uuid4()))
        collect_until_error(bound.stream_chat(chat_request("hola")))
    rows = len(factory.state.ai_usage)

    bound = binder.bind_chat(llm, TENANT, agent_run_id=AgentRunId(uuid4()))
    _, error = collect_until_error(bound.stream_chat(chat_request("hola")))

    assert isinstance(error, LlmUnavailableError)
    assert rows == 5
    assert len(factory.state.ai_usage) == rows


def test_el_estado_lo_comparten_todos_los_turnos():
    breaker = _breaker(FrozenClock(NOW))
    binder = GuardedBinder(UnmeteredBinder(), breaker)
    llm = RecordingLlm(script=[DOWN] * 5)

    for _ in range(5):
        bound = binder.bind_chat(llm, TENANT, agent_run_id=AgentRunId(uuid4()))
        collect_until_error(bound.stream_chat(chat_request("hola")))

    assert breaker.is_open


def test_con_el_interruptor_abierto_el_modelo_no_esta_disponible():
    breaker = _breaker(FrozenClock(NOW))
    llm = RecordingLlm(script=[DOWN] * 5)
    for _ in range(5):
        _ask(breaker, llm)

    assert asyncio.run(breaker.guard(llm).is_available()) is False


def test_umbral_y_espera_configurables_y_positivos():
    clock = FrozenClock(NOW)
    breaker = LlmCircuitBreaker(
        clock, CircuitBreakerSettings(failure_threshold=2, cooldown=timedelta(seconds=5))
    )
    llm = RecordingLlm(script=[DOWN, DOWN, OK])
    _ask(breaker, llm)
    _ask(breaker, llm)
    assert breaker.is_open
    clock.advance(timedelta(seconds=5))
    assert collect(breaker.guard(llm).stream_chat(chat_request("hola")))

    with pytest.raises(ValueError, match="positivos"):
        CircuitBreakerSettings(failure_threshold=0)
    with pytest.raises(ValueError, match="positivos"):
        CircuitBreakerSettings(cooldown=timedelta(0))
