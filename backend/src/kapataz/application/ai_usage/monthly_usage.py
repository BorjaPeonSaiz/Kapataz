"""Uso de IA de la cuenta en el mes, para enseñarlo al terminar cada turno del chat.

ADR-028 («Avisos previos») y RF-UC-01: la interfaz avisa al 80 % del límite
mensual (Borja, 08/12/2026) y dice cuándo se renueva. Es una lectura: no
reserva ni cambia nada. La unidad es la del límite (tokens de entrada
equivalentes, ``CostWeights``), pero hacia fuera solo sale el porcentaje.

Lo que hay: el límite de la propia cuenta (``AiUsagePolicy``). Lo que aún no
(ADR-028, «Pendiente para cerrar»): que el espacio de demostración cuente
contra el de su cuenta padre y el tope global; tampoco los comprueba hoy
``AiUsageMeter``.
"""

from dataclasses import dataclass
from datetime import datetime

from kapataz.application.ai_usage.metering import AiUsagePolicy
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import usage_month_end, usage_month_start
from kapataz.domain.clock import Clock


@dataclass(frozen=True, slots=True)
class UsageStatus:
    """Uso del mes de la cuenta: porcentaje del límite, aviso, límite y renovación.

    ``percent_used`` va redondeado hacia abajo y puede pasar de 100.
    ``period_end`` es cuándo empieza el periodo siguiente (excluido).
    """

    percent_used: int
    near_limit: bool
    limit_reached: bool
    period_end: datetime


class MonthlyUsageReader:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock, policy: AiUsagePolicy) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._policy = policy

    async def status(self, tenant_id: TenantId) -> UsageStatus:
        """Lo consumido en el mes por la cuenta, ponderado como el límite."""
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            totals = await uow.ai_usage.totals_since(
                usage_month_start(now, self._policy.zone),
                pending_since=now - self._policy.pending_ttl,
            )
        consumed = totals.consumed.weighted(self._policy.weights)
        limit = self._policy.limit
        return UsageStatus(
            percent_used=limit.percent_used(consumed),
            near_limit=limit.near(consumed),
            limit_reached=limit.reached(consumed),
            period_end=usage_month_end(now, self._policy.zone),
        )
