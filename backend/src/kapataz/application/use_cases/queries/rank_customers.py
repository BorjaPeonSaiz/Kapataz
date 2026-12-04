"""``ranking_clientes(desde, hasta, limite)``: quién ha facturado más en el periodo (RF-CO-04).

Ordena por base neta (sin IVA) con las dos fuentes, como ``total_facturado``.
Un cliente con lo facturado anulado por rectificativas (base neta cero o
negativa) no entra en el ranking.
"""

from dataclasses import dataclass, field
from typing import Final

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.queries.common import (
    PeriodSpec,
    check_limit,
    resolve_period,
    today_in,
)
from kapataz.application.use_cases.queries.total_invoiced import (
    InvoicedBreakdown,
    InvoicedSource,
    breakdown,
    by_customer,
    cited,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId

DEFAULT_RANKING_SIZE: Final = 5
MAX_RANKING_SIZE: Final = 20
# Documentos citados por cliente; el resto se ve en ``listar_facturas``.
MAX_CITED_PER_CUSTOMER: Final = 10


@dataclass(frozen=True, slots=True, kw_only=True)
class RankedCustomer:
    position: int
    customer_id: CustomerId
    customer_name: str = field(repr=False)
    amounts: InvoicedBreakdown
    sources: tuple[InvoicedSource, ...]
    sources_truncated: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class CustomerRankingResult:
    """``customer_count`` es cuántos clientes facturaron algo, aunque no quepan en el ranking."""

    period: DateRange
    ranking: tuple[RankedCustomer, ...]
    customer_count: int


class RankCustomers:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(
        self, tenant_id: TenantId, *, period: PeriodSpec, limit: int = DEFAULT_RANKING_SIZE
    ) -> CustomerRankingResult:
        check_limit(limit, MAX_RANKING_SIZE)
        dates = resolve_period(period, today_in(self._clock))
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            documents = await uow.billing_queries.invoiced_documents(period=dates, customer_id=None)
        candidates = [
            (members, amounts)
            for members in by_customer(documents).values()
            if (amounts := breakdown(members)).total.base.is_positive()
        ]
        # De mayor a menor base; a igual base, el mismo orden siempre.
        candidates.sort(key=lambda item: (-item[1].total.base.amount, str(item[0][0].customer_id)))
        ranking = tuple(
            RankedCustomer(
                position=position,
                customer_id=members[0].customer_id,
                customer_name=members[0].customer_name,
                amounts=amounts,
                sources=tuple(cited(members[:MAX_CITED_PER_CUSTOMER])),
                sources_truncated=len(members) > MAX_CITED_PER_CUSTOMER,
            )
            for position, (members, amounts) in enumerate(candidates[:limit], start=1)
        )
        return CustomerRankingResult(period=dates, ranking=ranking, customer_count=len(candidates))
