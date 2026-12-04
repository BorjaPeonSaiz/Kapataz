"""``listar_presupuestos(filtros)``: presupuestos de la app y del histórico (RF-CO-04).

«Pendientes de respuesta» son los enviados (``QuoteStatus.SENT``). Los del
histórico no tienen estado: solo salen cuando no se filtra por estado.

La base de un presupuesto de la app no se guarda: la calcula el dominio con
las líneas de su versión vigente (``QuoteVersion.base``, RN-02). La de uno
histórico es la suma de su desglose impreso.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Final

from kapataz.application.ports.billing_queries import DateRange, SourceRef
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.queries.common import (
    PeriodSpec,
    check_limit,
    require_customer,
    resolve_period,
    today_in,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId

DEFAULT_QUOTE_PAGE: Final = 20
MAX_QUOTE_PAGE: Final = 50
PENDING_RESPONSE: Final = frozenset({QuoteStatus.SENT})


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteFilters:
    """Todos opcionales. Con ``statuses``, solo presupuestos de la app."""

    period: PeriodSpec | None = None
    customer_id: CustomerId | None = None
    statuses: frozenset[QuoteStatus] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteListItem:
    """``fully_priced`` es falso si alguna línea de la versión vigente aún no tiene precio."""

    ref: SourceRef
    customer_id: CustomerId
    customer_name: str = field(repr=False)
    status: QuoteStatus | None
    base: Money
    fully_priced: bool
    valid_until: date | None


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteListResult:
    period: DateRange | None
    items: tuple[QuoteListItem, ...]
    truncated: bool


class ListQuotes:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(
        self,
        tenant_id: TenantId,
        filters: QuoteFilters = QuoteFilters(),  # noqa: B008 - inmutable
        *,
        limit: int = DEFAULT_QUOTE_PAGE,
    ) -> QuoteListResult:
        check_limit(limit, MAX_QUOTE_PAGE)
        if filters.statuses is not None and not filters.statuses:
            msg = "Se filtra por al menos un estado."
            raise ValueError(msg)
        dates = (
            None
            if filters.period is None
            else resolve_period(filters.period, today_in(self._clock))
        )
        items: list[QuoteListItem] = []
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await require_customer(uow, filters.customer_id)
            rows = await uow.billing_queries.list_quotes(
                period=dates,
                customer_id=filters.customer_id,
                statuses=filters.statuses,
                include_historical=filters.statuses is None,
                limit=limit + 1,
            )
            for row in rows[:limit]:
                base, fully_priced = row.historical_base, True
                if row.current_version_id is not None:
                    version = await uow.quotes.get_version(row.current_version_id)
                    if version is None:  # pragma: no cover - la versión es de la misma consulta
                        continue
                    base, fully_priced = version.base, version.is_fully_priced
                if base is None:  # pragma: no cover - el puerto trae una de las dos
                    continue
                items.append(
                    QuoteListItem(
                        ref=row.ref,
                        customer_id=row.customer_id,
                        customer_name=row.customer_name,
                        status=row.status,
                        base=base,
                        fully_priced=fully_priced,
                        valid_until=row.valid_until,
                    )
                )
        return QuoteListResult(period=dates, items=tuple(items), truncated=len(rows) > limit)
