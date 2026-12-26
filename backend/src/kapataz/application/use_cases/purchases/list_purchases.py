"""Listado de compras con el total del periodo (RF-CM-01, RN-16, ``docs/10`` §8).

De la más reciente a la más antigua, por proveedor, clase y periodo, con
paginación por clave. El total solo suma facturas, con los abonos restando, y
no depende de la clase elegida: es lo comprado en ese periodo a ese proveedor.
"""

from dataclasses import dataclass
from datetime import date
from typing import Final

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.purchases import (
    PurchaseCursor,
    PurchaseListItem,
    PurchaseUnitOfWorkFactory,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.model import PurchaseKind
from kapataz.domain.purchases.totals import PurchaseTotals

DEFAULT_PAGE_SIZE: Final = 30
MAX_PAGE_SIZE: Final = 100


class InvalidPurchasePeriodError(ApplicationError):
    """Falta una de las dos fechas o la primera es posterior a la segunda."""

    slug = "periodo-no-valido"


@dataclass(frozen=True, slots=True)
class PurchasePage:
    """``totals`` solo va en la primera página: no cambia al pedir las siguientes."""

    items: tuple[PurchaseListItem, ...]
    next_cursor: PurchaseCursor | None
    totals: PurchaseTotals | None


class ListPurchases:
    def __init__(self, uow_factory: PurchaseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self,
        tenant_id: TenantId,
        *,
        supplier_id: SupplierId | None = None,
        kind: PurchaseKind | None = None,
        start: date | None = None,
        end: date | None = None,
        after: PurchaseCursor | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> PurchasePage:
        if not 1 <= limit <= MAX_PAGE_SIZE:
            msg = f"Una página tiene de 1 a {MAX_PAGE_SIZE} compras."
            raise ValueError(msg)
        period = _period(start, end)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            rows = await uow.purchases.page(
                supplier_id=supplier_id, kind=kind, period=period, after=after, limit=limit + 1
            )
            totals = None
            if after is None:
                totals = await uow.purchases.totals(supplier_id=supplier_id, period=period)
        items = rows[:limit]
        return PurchasePage(items, items[-1].cursor if len(rows) > limit else None, totals)


def _period(start: date | None, end: date | None) -> DateRange | None:
    """Sin fechas, todas las compras."""
    if start is None and end is None:
        return None
    if start is None or end is None or start > end:
        raise InvalidPurchasePeriodError("El periodo va de una fecha a otra igual o posterior.")
    return DateRange(start, end)
