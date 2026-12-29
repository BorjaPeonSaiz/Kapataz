"""Uso de IA de la cuenta en el mes, para Ajustes y para el final de cada turno del chat.

ADR-028 («Avisos previos») y RF-UC-01: la interfaz avisa al 80 % del límite
mensual (Borja, 08/12/2026) y dice cuándo se renueva. Es una lectura: no
reserva ni cambia nada. La unidad es la del límite (tokens de entrada
equivalentes, ``CostWeights``): el chat solo enseña el porcentaje y Ajustes, además,
los tokens (``GET /api/usage``, D5 del Bloque 10).

Cuenta como ``AiUsageMeter`` (fase 2.3 del Bloque 6):

- **El espacio de demostración comparte el límite de su cuenta padre:** el
  porcentaje es el de las dos juntas, lo pida la cuenta o su espacio.
- **El tope global no entra:** ``limit_reached`` es solo el límite de la
  cuenta. Con el tope de la plataforma alcanzado, el usuario no ha gastado
  el suyo, y el chat se lo dice como «el asistente no está disponible»
  (error ``unavailable``; Borja, 08/12/2026), no como límite alcanzado. El
  uso de las demás cuentas tampoco se enseña.
"""

from dataclasses import dataclass
from datetime import datetime

from kapataz.application.ai_usage.metering import (
    AiUsagePolicy,
    group_totals,
    usage_group,
)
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
    used_tokens: int
    limit_tokens: int


class MonthlyUsageReader:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock, policy: AiUsagePolicy) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._policy = policy

    async def status(self, tenant_id: TenantId) -> UsageStatus:
        """Lo consumido en el mes por la cuenta y su espacio, ponderado como el límite."""
        now = self._clock.now()
        start = usage_month_start(now, self._policy.zone)
        pending_since = now - self._policy.pending_ttl
        async with self._uow_factory() as uow:
            group = await usage_group(uow, tenant_id)
            limits = await self._policy.limits(uow, group)
            totals = await group_totals(uow, group, start, pending_since=pending_since)
        consumed = totals.consumed.weighted(limits.weights)
        limit = limits.account
        return UsageStatus(
            percent_used=limit.percent_used(consumed),
            near_limit=limit.near(consumed),
            limit_reached=limit.reached(consumed),
            period_end=usage_month_end(now, self._policy.zone),
            used_tokens=consumed,
            limit_tokens=limit.tokens,
        )
