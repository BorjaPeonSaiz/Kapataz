"""``listar_facturas(filtros)``: facturas emitidas y del histórico aprobado (RF-CO-04, ADR-017).

Solo las emitidas (un borrador no es una factura) y el histórico de
documentos aprobados (RN-08), de la más reciente a la más antigua. Cada una
con su origen y su enlace (RF-CO-03). Los importes son los del documento: una
rectificativa sale con los suyos, sin restarlos de nada.
"""

from dataclasses import dataclass
from typing import Final

from kapataz.application.ports.billing_queries import DateRange, InvoiceSource, InvoiceSummary
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.queries.common import (
    PeriodSpec,
    check_limit,
    require_customer,
    resolve_period,
    today_in,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId

DEFAULT_INVOICE_PAGE: Final = 20
MAX_INVOICE_PAGE: Final = 50


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceFilters:
    """Todos opcionales; sin ``source``, las dos fuentes."""

    period: PeriodSpec | None = None
    customer_id: CustomerId | None = None
    source: InvoiceSource | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceListResult:
    """``truncated``: hay más facturas que las que caben con ese límite."""

    period: DateRange | None
    items: tuple[InvoiceSummary, ...]
    truncated: bool


class ListInvoices:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(
        self,
        tenant_id: TenantId,
        filters: InvoiceFilters = InvoiceFilters(),  # noqa: B008 - inmutable
        *,
        limit: int = DEFAULT_INVOICE_PAGE,
    ) -> InvoiceListResult:
        check_limit(limit, MAX_INVOICE_PAGE)
        dates = (
            None
            if filters.period is None
            else resolve_period(filters.period, today_in(self._clock))
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await require_customer(uow, filters.customer_id)
            rows = await uow.billing_queries.list_invoices(
                period=dates,
                customer_id=filters.customer_id,
                source=filters.source,
                limit=limit + 1,
            )
        return InvoiceListResult(period=dates, items=rows[:limit], truncated=len(rows) > limit)
