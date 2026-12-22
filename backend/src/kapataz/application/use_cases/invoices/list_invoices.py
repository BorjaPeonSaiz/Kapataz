"""Listado de facturas con su saldo y aviso de vencidas (RF-FA-06, RF-FA-14, ``docs/08`` §7).

Borradores primero y después las emitidas, de la más reciente a la más antigua.
Filtro por estado de cobro, búsqueda en el número y el cliente (sin acentos ni
mayúsculas), paginación por clave y el recuento de cada filtro con esa búsqueda.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Final

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.receivables import (
    MAX_INVOICE_SEARCH_LENGTH,
    InvoiceCursor,
    InvoiceFilter,
    InvoiceListItem,
    OverdueSummary,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date

DEFAULT_PAGE_SIZE: Final = 30
MAX_PAGE_SIZE: Final = 100


@dataclass(frozen=True, slots=True)
class InvoicePage:
    items: tuple[InvoiceListItem, ...]
    next_cursor: InvoiceCursor | None
    counts: Mapping[InvoiceFilter, int]
    today: date


class ListInvoicesPage:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(
        self,
        tenant_id: TenantId,
        *,
        wanted: InvoiceFilter = InvoiceFilter.ALL,
        search: str | None = None,
        after: InvoiceCursor | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> InvoicePage:
        if not 1 <= limit <= MAX_PAGE_SIZE:
            msg = f"Una página tiene de 1 a {MAX_PAGE_SIZE} facturas."
            raise ValueError(msg)
        text = " ".join(search.split()) if search else None
        if text is not None and len(text) > MAX_INVOICE_SEARCH_LENGTH:
            msg = f"La búsqueda tiene como mucho {MAX_INVOICE_SEARCH_LENGTH} caracteres."
            raise ValueError(msg)
        today = spain_date(self._clock.now())
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            rows = await uow.receivables.page(
                wanted=wanted, search=text or None, after=after, limit=limit + 1, today=today
            )
            counts = await uow.receivables.counts(search=text or None, today=today)
        items = rows[:limit]
        cursor = items[-1].cursor if len(rows) > limit else None
        return InvoicePage(items, cursor, counts, today)


class GetOverdueSummary:
    """Cuánto hay vencido en la cuenta, para el aviso al abrir la app (RF-FA-14)."""

    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, tenant_id: TenantId) -> OverdueSummary:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.receivables.overdue(today=spain_date(self._clock.now()))
