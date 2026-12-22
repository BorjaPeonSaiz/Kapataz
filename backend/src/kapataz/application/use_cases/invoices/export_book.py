"""Exportar el libro de facturas emitidas (RF-FA-09, D10, ``docs/08`` §11.2).

Sin fechas, el periodo es el trimestre en curso en España. No se trunca: un
libro al que le falten facturas daría una cifra falsa, así que un periodo con
demasiadas se rechaza y se pide acotarlo. No exige la suscripción (RN-12).
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Final

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.invoice_book import (
    InvoiceBook,
    InvoiceBookFormat,
    InvoiceBookTotals,
    InvoiceBookWriter,
)
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.commercial_document import is_demo_space
from kapataz.application.use_cases.queries.common import (
    MAX_SUMMED_DOCUMENTS,
    InvoicedGrouping,
    RelativePeriod,
    TooManyDocumentsError,
    bucket_of,
    resolve_period,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import sum_money
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date

_MONTHS_PER_QUARTER: Final = 3


class InvalidBookPeriodError(ApplicationError):
    """Falta una de las dos fechas o la primera es posterior a la segunda."""

    slug = "periodo-no-valido"


@dataclass(frozen=True, slots=True)
class ExportedBook:
    """``filename`` es el periodo: sin datos personales."""

    filename: str = field(repr=False)
    content: bytes = field(repr=False)


def book_period(start: date | None, end: date | None, today: date) -> DateRange:
    if start is None and end is None:
        return resolve_period(RelativePeriod.THIS_QUARTER, today)
    if start is None or end is None or start > end:
        raise InvalidBookPeriodError("El periodo va de una fecha a otra igual o posterior.")
    return DateRange(start, end)


def book_filename(period: DateRange, wanted: InvoiceBookFormat, *, is_demo: bool) -> str:
    """«facturas-2026-T4.xlsx», «facturas-2026.csv» o con las dos fechas."""
    start = period.start
    if period == bucket_of(start, InvoicedGrouping.QUARTER):
        name = f"{start.year}-T{(start.month - 1) // _MONTHS_PER_QUARTER + 1}"
    elif period == bucket_of(start, InvoicedGrouping.YEAR):
        name = f"{start.year}"
    else:
        name = f"{start.isoformat()}-a-{period.end.isoformat()}"
    return f"facturas-{name}{'-DEMOSTRACION' if is_demo else ''}.{wanted.value}"


class GetInvoiceBook:
    """El libro de un periodo: cuántas facturas entran y cuánto suman, antes de descargarlo."""

    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(
        self, tenant_id: TenantId, start: date | None = None, end: date | None = None
    ) -> InvoiceBook:
        now = self._clock.now()
        period = book_period(start, end, spain_date(now))
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            entries = await uow.invoice_book.entries(period, limit=MAX_SUMMED_DOCUMENTS + 1)
            is_demo = await is_demo_space(uow, tenant_id)
        if len(entries) > MAX_SUMMED_DOCUMENTS:
            msg = f"El periodo tiene más de {MAX_SUMMED_DOCUMENTS} facturas."
            raise TooManyDocumentsError(msg)
        return InvoiceBook(
            period=period,
            entries=entries,
            totals=InvoiceBookTotals(
                base=sum_money(entry.net.base for entry in entries),
                tax=sum_money(entry.net.tax for entry in entries),
                withholding=sum_money(entry.net_withholding for entry in entries),
            ),
            is_demo=is_demo,
            created_at=now,
        )


class ExportInvoiceBook:
    def __init__(self, get_book: GetInvoiceBook, writer: InvoiceBookWriter) -> None:
        self._get_book = get_book
        self._writer = writer

    async def execute(
        self,
        tenant_id: TenantId,
        wanted: InvoiceBookFormat,
        start: date | None = None,
        end: date | None = None,
    ) -> ExportedBook:
        book = await self._get_book.execute(tenant_id, start, end)
        # Fuera de la transacción: escribir el fichero no necesita la base de datos.
        content = await self._writer.write(book, wanted)
        return ExportedBook(book_filename(book.period, wanted, is_demo=book.is_demo), content)
