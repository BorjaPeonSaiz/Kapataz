"""``total_comprado(proveedor_id?, desde, hasta, agrupar_por?)`` (RF-CM-03, RN-16).

Suma las facturas de compra del periodo, con los abonos restando; los
albaranes y las ofertas no suman. Cada total va con las facturas de las que
sale. No se trunca: con más de ``MAX_SUMMED_DOCUMENTS`` sería una cifra falsa,
y se pide acotar, como en ``total_facturado``.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.purchase_queries import PurchaseSummary
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.application.use_cases.purchases.common import require_supplier
from kapataz.application.use_cases.queries.common import (
    MAX_SUMMED_DOCUMENTS,
    InvoicedGrouping,
    TooManyDocumentsError,
    bucket_of,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.totals import PurchaseTotals, purchase_totals

# Facturas que se citan como mucho; todas se ven en la pantalla de compras.
MAX_CITED_PURCHASES: Final = 50
# Proveedores del desglose, los de mayor base (OWASP LLM10): el total no cambia.
MAX_SUPPLIER_GROUPS: Final = 50


class PurchaseGrouping(StrEnum):
    """Cómo se reparte lo comprado (``agrupar_por``). Valores trazables."""

    SUPPLIER = "proveedor"
    MONTH = "mes"
    QUARTER = "trimestre"
    YEAR = "anio"


@dataclass(frozen=True, slots=True, kw_only=True)
class PurchasedGroup:
    """Un grupo de ``agrupar_por``: un periodo natural o un proveedor."""

    period: DateRange | None
    supplier_id: SupplierId | None
    supplier_name: str | None = field(repr=False)
    totals: PurchaseTotals


@dataclass(frozen=True, slots=True, kw_only=True)
class TotalPurchasedResult:
    """``groups`` va vacío sin ``agrupar_por``; por periodos, en orden de fechas, y por
    proveedor, de mayor a menor base.
    """

    period: DateRange
    supplier_id: SupplierId | None
    totals: PurchaseTotals
    groups: tuple[PurchasedGroup, ...]
    groups_truncated: bool
    sources: tuple[PurchaseSummary, ...]
    sources_truncated: bool


class TotalPurchased:
    def __init__(self, uow_factory: PurchaseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self,
        tenant_id: TenantId,
        *,
        period: DateRange,
        supplier_id: SupplierId | None = None,
        group_by: PurchaseGrouping | None = None,
    ) -> TotalPurchasedResult:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await require_supplier(uow, supplier_id)
            purchases = await uow.purchase_queries.counted_purchases(
                period=period, supplier_id=supplier_id, limit=MAX_SUMMED_DOCUMENTS + 1
            )
        if len(purchases) > MAX_SUMMED_DOCUMENTS:
            msg = f"El periodo tiene más de {MAX_SUMMED_DOCUMENTS} documentos."
            raise TooManyDocumentsError(msg)
        groups = _groups(purchases, group_by)
        shown = MAX_SUPPLIER_GROUPS if group_by is PurchaseGrouping.SUPPLIER else len(groups)
        return TotalPurchasedResult(
            period=period,
            supplier_id=supplier_id,
            totals=purchase_totals(purchases),
            groups=groups[:shown],
            groups_truncated=len(groups) > shown,
            sources=purchases[:MAX_CITED_PURCHASES],
            sources_truncated=len(purchases) > MAX_CITED_PURCHASES,
        )


def _groups(
    purchases: Sequence[PurchaseSummary], group_by: PurchaseGrouping | None
) -> tuple[PurchasedGroup, ...]:
    if group_by is None:
        return ()
    if group_by is PurchaseGrouping.SUPPLIER:
        by_supplier: dict[SupplierId, list[PurchaseSummary]] = defaultdict(list)
        for purchase in purchases:
            by_supplier[purchase.supplier_id].append(purchase)
        groups = [
            PurchasedGroup(
                period=None,
                supplier_id=supplier_id,
                supplier_name=members[0].supplier_name,
                totals=purchase_totals(members),
            )
            for supplier_id, members in by_supplier.items()
        ]
        # De mayor a menor base; a igual base, el mismo orden siempre.
        return tuple(sorted(groups, key=lambda g: (-g.totals.base.amount, str(g.supplier_id))))
    # Los mismos meses, trimestres y años naturales que lo facturado.
    span = InvoicedGrouping(group_by.value)
    by_period: dict[DateRange, list[PurchaseSummary]] = defaultdict(list)
    for purchase in purchases:
        by_period[bucket_of(purchase.ref.issue_date, span)].append(purchase)
    return tuple(
        PurchasedGroup(
            period=bucket, supplier_id=None, supplier_name=None, totals=purchase_totals(members)
        )
        for bucket, members in sorted(by_period.items(), key=lambda item: item[0].start)
    )
