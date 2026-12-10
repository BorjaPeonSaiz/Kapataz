"""Interruptor del chat ante fallos seguidos de Claude (RNF-08, D9 de la propuesta del Bloque 6).

Si Claude no responde, cada mensaje del chat esperaría hasta 20 s (el tiempo
hasta el primer evento de ``ClaudeLlm``) para acabar igual en «el asistente
no está disponible». Tras ``failure_threshold`` fallos **seguidos** (5), el
interruptor se abre: durante ``cooldown`` (60 s) no se llama a Claude y cada
petición falla al momento con ``LlmUnavailableError``, que la API convierte en
el evento ``error`` con ``code: unavailable``. Lo que no usa IA sigue igual.

- **Qué es un fallo:** ``LlmUnavailableError`` que viene de la API (429, 5xx,
  red, tiempo agotado hasta el primer evento, un corte a mitad). No lo es el
  plazo total de 60 s de una respuesta que ya estaba llegando
  (``LlmStreamTimeoutError``, S6-07): la API respondía, y una respuesta larga
  no dice que el proveedor esté caído. Tampoco el límite de la cuenta
  (``LlmLimitReachedError``) ni la ruta sin modelo (``LlmNotConfiguredError``):
  Claude no ha llegado a recibir nada. Tampoco una respuesta que no sirve
  (``LlmAnsweredError``) ni una petición mal hecha (``LlmRequestError``):
  la API ha contestado, así que está disponible y la racha se reinicia.
- **Al pasar el minuto** el interruptor deja pasar peticiones otra vez
  (semiabierto). Una que termina bien lo cierra y pone la racha a cero; una
  que falla lo vuelve a abrir otros 60 s, sin esperar a otros cinco fallos.
- **Va por fuera de la contabilidad** (``GuardedBinder``): con el interruptor
  abierto no se reserva nada en ``ai_usage``, como con la ruta sin modelo.
- **El tiempo entra por ``Clock``** (ADR-001): se prueba con ``FrozenClock``.

El estado es del proceso (cada proceso de la api tiene el suyo) y no guarda
nada de las peticiones: solo la racha y la hora de apertura. Los logs llevan
solo el número de fallos y el estado.
"""

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from kapataz.application.agent.orchestrator import LlmBinder
from kapataz.application.ports.llm import ChatEvent, ChatRequest, LlmPort
from kapataz.application.ports.structured_llm import (
    LlmAnsweredError,
    LlmLimitReachedError,
    LlmNotConfiguredError,
    LlmRequestError,
    LlmStreamTimeoutError,
    LlmUnavailableError,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.assistant.ids import AgentRunId
from kapataz.domain.clock import Clock

_log = logging.getLogger(__name__)

DEFAULT_FAILURE_THRESHOLD: Final = 5
DEFAULT_COOLDOWN: Final = timedelta(seconds=60)
OPEN_MESSAGE: Final = "Claude ha fallado varias veces seguidas: se reintenta en un minuto."


@dataclass(frozen=True, slots=True)
class CircuitBreakerSettings:
    failure_threshold: int = DEFAULT_FAILURE_THRESHOLD
    cooldown: timedelta = DEFAULT_COOLDOWN

    def __post_init__(self) -> None:
        if self.failure_threshold < 1 or self.cooldown <= timedelta(0):
            msg = "El interruptor necesita un umbral y una espera positivos."
            raise ValueError(msg)


class LlmCircuitBreaker:
    """Estado compartido del interruptor: una instancia por proceso, para todos los turnos."""

    def __init__(self, clock: Clock, settings: CircuitBreakerSettings | None = None) -> None:
        self._clock = clock
        self._settings = settings or CircuitBreakerSettings()
        self._failures = 0
        self._opened_at: datetime | None = None

    def __repr__(self) -> str:
        return f"LlmCircuitBreaker(failures={self._failures}, open={self.is_open})"

    @property
    def is_open(self) -> bool:
        """Si ahora mismo las peticiones fallan sin llamar a Claude."""
        if self._opened_at is None:
            return False
        return self._clock.now() < self._opened_at + self._settings.cooldown

    @property
    def failures(self) -> int:
        """Fallos seguidos desde la última respuesta de la API."""
        return self._failures

    def check(self) -> None:
        """``LlmUnavailableError`` al momento si el interruptor está abierto."""
        if self.is_open:
            raise LlmUnavailableError(OPEN_MESSAGE)

    def record_success(self) -> None:
        if self._failures or self._opened_at is not None:
            _log.info("llm_interruptor_cerrado fallos_previos=%d", self._failures)
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failures += 1
        half_open = self._opened_at is not None
        if half_open or self._failures >= self._settings.failure_threshold:
            self._opened_at = self._clock.now()
            _log.warning(
                "llm_interruptor_abierto fallos_seguidos=%d espera_s=%d",
                self._failures,
                int(self._settings.cooldown.total_seconds()),
            )

    def guard(self, llm: LlmPort) -> LlmPort:
        """``llm`` detrás del interruptor."""
        return GuardedLlm(llm, self)


class GuardedLlm:
    """``LlmPort`` que consulta el interruptor antes de cada petición y le cuenta cómo acaba."""

    def __init__(self, inner: LlmPort, breaker: LlmCircuitBreaker) -> None:
        self._inner = inner
        self._breaker = breaker

    def __repr__(self) -> str:
        return f"GuardedLlm({self._inner!r})"

    async def is_available(self) -> bool:
        return not self._breaker.is_open and await self._inner.is_available()

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        self._breaker.check()
        try:
            async for event in self._inner.stream_chat(request):
                yield event
        except (LlmLimitReachedError, LlmNotConfiguredError):
            # Claude no ha recibido nada: ni falla ni responde.
            raise
        except LlmStreamTimeoutError:
            # La respuesta estaba llegando cuando se acabó el plazo total: la API responde.
            self._breaker.record_success()
            raise
        except LlmUnavailableError:
            self._breaker.record_failure()
            raise
        except (LlmAnsweredError, LlmRequestError):
            # La API ha respondido (aunque la respuesta no sirva): está disponible.
            self._breaker.record_success()
            raise
        # Las demás excepciones (un fallo nuestro, como la base de datos de la
        # contabilidad, o el cliente que se va) siguen sin contar: no dicen nada de Claude.
        self._breaker.record_success()


class GuardedBinder:
    """``LlmBinder`` con el interruptor por fuera de la contabilidad.

    Con el interruptor abierto, la petición falla antes de que ``MeteredLlm``
    reserve nada en ``ai_usage``.
    """

    def __init__(self, inner: LlmBinder, breaker: LlmCircuitBreaker) -> None:
        self._inner = inner
        self._breaker = breaker

    def bind_chat(self, llm: LlmPort, tenant_id: TenantId, *, agent_run_id: AgentRunId) -> LlmPort:
        return self._breaker.guard(self._inner.bind_chat(llm, tenant_id, agent_run_id=agent_run_id))
