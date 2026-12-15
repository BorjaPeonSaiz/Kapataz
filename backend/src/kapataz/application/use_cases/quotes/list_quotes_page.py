"""Listado de presupuestos, del más reciente al más antiguo (RF-PR-01, §4 de ``docs/07``).

Filtro por estados, búsqueda en el número, el cliente y el asunto (sin
acentos ni mayúsculas), paginación por clave (``QuoteCursor``) y el recuento
de cada estado con la misma búsqueda, para los botones del filtro.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.repositories import (
    MAX_QUOTE_SEARCH_LENGTH,
    QuoteCursor,
    QuoteListItem,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.quote import QuoteStatus

DEFAULT_PAGE_SIZE: Final = 30
MAX_PAGE_SIZE: Final = 100


@dataclass(frozen=True, slots=True)
class QuotePage:
    items: tuple[QuoteListItem, ...]
    next_cursor: QuoteCursor | None
    counts: Mapping[QuoteStatus, int]


class ListQuotesPage:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self,
        tenant_id: TenantId,
        *,
        statuses: frozenset[QuoteStatus] | None = None,
        search: str | None = None,
        after: QuoteCursor | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> QuotePage:
        if not 1 <= limit <= MAX_PAGE_SIZE:
            msg = f"Una página tiene de 1 a {MAX_PAGE_SIZE} presupuestos."
            raise ValueError(msg)
        wanted = " ".join(search.split()) if search else None
        if wanted is not None and len(wanted) > MAX_QUOTE_SEARCH_LENGTH:
            msg = f"La búsqueda tiene como mucho {MAX_QUOTE_SEARCH_LENGTH} caracteres."
            raise ValueError(msg)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            rows = await uow.quotes.list_page(
                statuses=statuses or None, search=wanted or None, after=after, limit=limit + 1
            )
            counts = await uow.quotes.count_by_status(search=wanted or None)
        items = rows[:limit]
        if len(rows) <= limit:
            return QuotePage(items, None, counts)
        last = items[-1].quote
        return QuotePage(items, QuoteCursor(last.created_at, last.id), counts)
