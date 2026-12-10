"""``total_facturado(cliente_id?, desde, hasta, agrupar_por?)`` (RF-CO-04, ADR-017).

Suma lo facturado en el periodo con las dos fuentes: las facturas emitidas
por la app (las rectificativas restan) y el histórico aprobado (RN-08). Cada
cifra va con su desglose por origen y con los documentos de los que sale
(RF-CO-03). Base, cuota y total: el modelo elige cuál nombra, pero ninguna la
calcula él (RN-02).
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from kapataz.application.ports.billing_queries import (
    DateRange,
    InvoicedDocument,
    InvoiceSource,
    SourceRef,
)
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.queries.common import (
    InvoicedGrouping,
    PeriodSpec,
    bucket_of,
    invoiced_to_add_up,
    require_customer,
    resolve_period,
    today_in,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.invoiced import InvoicedAmounts, add_up_invoiced
from kapataz.domain.billing.money import Money
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId

# Documentos que se citan como mucho; el resto se ve en ``listar_facturas``.
MAX_CITED_SOURCES: Final = 50


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoicedSource:
    """Un documento citado y lo que aporta, ya neto (la rectificativa, en lo que resta)."""

    ref: SourceRef
    customer_id: CustomerId
    base: Money
    tax: Money

    @property
    def total(self) -> Money:
        return self.base + self.tax


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoicedBreakdown:
    """Lo facturado, en total y por origen (emitidas con la app e importadas).

    ``imported`` y no ``historical``: la guarda del histórico (RF-IN-09) trata todo
    ``.historical`` como el repositorio del histórico.
    """

    total: InvoicedAmounts
    issued: InvoicedAmounts
    imported: InvoicedAmounts


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoicedGroup:
    """Un grupo de ``agrupar_por``: un periodo natural o un cliente."""

    period: DateRange | None
    customer_id: CustomerId | None
    customer_name: str | None = field(repr=False)
    amounts: InvoicedBreakdown


@dataclass(frozen=True, slots=True, kw_only=True)
class TotalInvoicedResult:
    """``groups`` va vacío sin ``agrupar_por``; por periodos, en orden de fechas, y por
    cliente, de mayor a menor base.
    """

    period: DateRange
    customer_id: CustomerId | None
    group_by: InvoicedGrouping | None
    amounts: InvoicedBreakdown
    groups: tuple[InvoicedGroup, ...]
    sources: tuple[InvoicedSource, ...]
    sources_truncated: bool


class TotalInvoiced:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(
        self,
        tenant_id: TenantId,
        *,
        period: PeriodSpec,
        customer_id: CustomerId | None = None,
        group_by: InvoicedGrouping | None = None,
    ) -> TotalInvoicedResult:
        dates = resolve_period(period, today_in(self._clock))
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await require_customer(uow, customer_id)
            documents = await invoiced_to_add_up(uow, dates, customer_id)
        return TotalInvoicedResult(
            period=dates,
            customer_id=customer_id,
            group_by=group_by,
            amounts=breakdown(documents),
            groups=_groups(documents, group_by),
            sources=tuple(cited(documents[:MAX_CITED_SOURCES])),
            sources_truncated=len(documents) > MAX_CITED_SOURCES,
        )


def breakdown(documents: Sequence[InvoicedDocument]) -> InvoicedBreakdown:
    """Suma neta total y por origen (``domain.billing.invoiced``)."""
    return InvoicedBreakdown(
        total=add_up_invoiced(d.net for d in documents),
        issued=_add_up_from(documents, InvoiceSource.ISSUED),
        imported=_add_up_from(documents, InvoiceSource.HISTORICAL),
    )


def _add_up_from(documents: Sequence[InvoicedDocument], source: InvoiceSource) -> InvoicedAmounts:
    return add_up_invoiced(d.net for d in documents if d.ref.kind.source is source)


def cited(documents: Sequence[InvoicedDocument]) -> list[InvoicedSource]:
    sources = []
    for document in documents:
        net = document.net
        sources.append(
            InvoicedSource(
                ref=document.ref, customer_id=document.customer_id, base=net.base, tax=net.tax
            )
        )
    return sources


def by_customer(documents: Sequence[InvoicedDocument]) -> dict[CustomerId, list[InvoicedDocument]]:
    """Las facturas de cada cliente, en el orden en que llegan."""
    grouped: dict[CustomerId, list[InvoicedDocument]] = defaultdict(list)
    for document in documents:
        grouped[document.customer_id].append(document)
    return grouped


def _groups(
    documents: Sequence[InvoicedDocument], group_by: InvoicedGrouping | None
) -> tuple[InvoicedGroup, ...]:
    if group_by is None:
        return ()
    if group_by is InvoicedGrouping.CUSTOMER:
        groups = [
            InvoicedGroup(
                period=None,
                customer_id=members[0].customer_id,
                customer_name=members[0].customer_name,
                amounts=breakdown(members),
            )
            for members in by_customer(documents).values()
        ]
        # De mayor a menor base; a igual base, el mismo orden siempre.
        return tuple(
            sorted(groups, key=lambda g: (-g.amounts.total.base.amount, str(g.customer_id)))
        )
    by_period: dict[DateRange, list[InvoicedDocument]] = defaultdict(list)
    for document in documents:
        by_period[bucket_of(document.ref.issue_date, group_by)].append(document)
    return tuple(
        InvoicedGroup(
            period=bucket, customer_id=None, customer_name=None, amounts=breakdown(members)
        )
        for bucket, members in sorted(by_period.items(), key=lambda item: item[0].start)
    )
