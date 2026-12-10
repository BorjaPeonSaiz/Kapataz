"""Admisión de un turno del chat antes de empezarlo (S6-04, ADR-028, RNF-08).

Un turno guarda el mensaje, abre su traza y seudonimiza el historial (spaCy,
CPU) antes de la primera petición al modelo, que es donde ``MeteredLlm``
reserva el uso. Si esa petición no va a poder salir, todo lo anterior es
trabajo tirado, y una cuenta sin cupo podría repetirlo en bucle y quitarles
CPU a las demás. ``ChatAdmissionGate`` lo comprueba antes, con lecturas:

1. el interruptor del modelo (``LlmCircuitBreaker``): abierto, el asistente
   no está disponible;
2. la ruta con modelo, el límite de la cuenta y el tope global
   (``AiUsageMeter.check_admission``), si el chat se cuenta.

Si algo falla, lanza el mismo error que lanzaría la primera petición
(``LlmUnavailableError`` o una de sus subclases) y la API responde con el
mismo evento ``error`` de siempre. No reserva nada: la reserva de cada
petición sigue siendo la barrera.
"""

from typing import Protocol

from kapataz.application.agent.circuit_breaker import LlmCircuitBreaker
from kapataz.application.ai_usage.metering import AiUsageMeter
from kapataz.application.ports.structured_llm import LlmRoute
from kapataz.domain.accounts.model import TenantId


class ChatAdmission(Protocol):
    async def admit(self, tenant_id: TenantId) -> None:
        """``LlmUnavailableError`` (o una subclase) si el turno no podría llamar al modelo."""
        ...


class ChatAdmissionGate:
    def __init__(
        self,
        *,
        breaker: LlmCircuitBreaker | None = None,
        meter: AiUsageMeter | None = None,
        route: LlmRoute = LlmRoute.CHAT,
    ) -> None:
        self._breaker = breaker
        self._meter = meter
        self._route = route

    async def admit(self, tenant_id: TenantId) -> None:
        if self._breaker is not None:
            self._breaker.check()
        if self._meter is not None:
            await self._meter.check_admission(tenant_id, self._route)
