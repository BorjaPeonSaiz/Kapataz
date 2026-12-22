"""El periodo, el nombre y el contenido del libro de facturas (RF-FA-09, ``docs/08`` §11.2)."""

import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.invoice_book import InvoiceBook, InvoiceBookFormat
from kapataz.application.use_cases.invoices import export_book
from kapataz.application.use_cases.invoices.export_book import (
    ExportInvoiceBook,
    GetInvoiceBook,
    InvalidBookPeriodError,
    book_filename,
    book_period,
)
from kapataz.application.use_cases.queries.common import TooManyDocumentsError
from kapataz.domain.billing.money import Money
from kapataz.infrastructure.clock import FrozenClock
from tests.billing_support import DirectIssue, create_account, issuable_drafts
from tests.demo_support import add_demo_space
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = pytest.mark.req("RF-FA-09")

NOW = datetime(2026, 11, 18, 10, 0, tzinfo=UTC)
Q4 = DateRange(date(2026, 10, 1), date(2026, 12, 31))
JANUARY_1 = date(2026, 1, 1)


def test_sin_fechas_es_el_trimestre_en_curso():
    assert book_period(None, None, NOW.date()) == Q4
    assert book_period(JANUARY_1, JANUARY_1, NOW.date()) == DateRange(JANUARY_1, JANUARY_1)


@pytest.mark.parametrize(
    ("start", "end"), [(JANUARY_1, None), (None, JANUARY_1), (date(2026, 1, 2), JANUARY_1)]
)
def test_un_periodo_a_medias_o_al_reves_no_vale(start, end):
    with pytest.raises(InvalidBookPeriodError):
        book_period(start, end, NOW.date())


@pytest.mark.parametrize(
    ("period", "is_demo", "expected"),
    [
        (Q4, False, "facturas-2026-T4.xlsx"),
        (Q4, True, "facturas-2026-T4-DEMOSTRACION.xlsx"),
        (DateRange(JANUARY_1, date(2026, 3, 31)), False, "facturas-2026-T1.xlsx"),
        (DateRange(date(2025, 1, 1), date(2025, 12, 31)), False, "facturas-2025.xlsx"),
        (
            DateRange(date(2026, 10, 1), date(2026, 10, 31)),
            False,
            "facturas-2026-10-01-a-2026-10-31.xlsx",
        ),
    ],
)
def test_el_nombre_dice_el_periodo(period, is_demo, expected):
    assert book_filename(period, InvoiceBookFormat.XLSX, is_demo=is_demo) == expected


class _Writer:
    def __init__(self) -> None:
        self.written: list[tuple[InvoiceBook, InvoiceBookFormat]] = []

    async def write(self, book: InvoiceBook, wanted: InvoiceBookFormat) -> bytes:
        self.written.append((book, wanted))
        return b"libro"


class Scene:
    def __init__(self, count: int = 2) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.clock = FrozenClock(NOW)
        self.tenant_id, self.drafts = asyncio.run(issuable_drafts(self.factory, count))

    def issue(self, position: int) -> None:
        use_case = DirectIssue(self.factory, self.clock)
        asyncio.run(use_case.execute(self.tenant_id, self.drafts[position]))

    def book(self, start: date | None = None, end: date | None = None) -> InvoiceBook:
        get_book = GetInvoiceBook(self.factory, self.clock)
        return asyncio.run(get_book.execute(self.tenant_id, start, end))


def test_solo_las_emitidas_del_periodo_y_un_borrador_no_entra():
    scene = Scene()
    scene.issue(0)
    book = scene.book()
    assert [str(entry.number) for entry in book.entries] == ["F-2026-0001"]
    assert (book.totals.base, book.totals.tax, book.totals.total) == (
        Money.of("1250.00"),
        Money.of("262.50"),
        Money.of("1512.50"),
    )
    assert not book.is_demo
    assert book.created_at == NOW
    assert scene.book(NOW.date(), NOW.date()).entries == book.entries
    assert scene.book(date(2026, 11, 19), date(2026, 12, 31)).entries == ()


def test_el_trimestre_es_el_de_espana():
    scene = Scene(0)
    # Las 23:30 UTC del 31 de diciembre ya son de 2027 en España.
    scene.clock = FrozenClock(datetime(2026, 12, 31, 23, 30, tzinfo=UTC))
    assert scene.book().period == DateRange(date(2027, 1, 1), date(2027, 3, 31))


def test_con_demasiadas_facturas_no_se_da_un_libro_a_medias(monkeypatch):
    monkeypatch.setattr(export_book, "MAX_SUMMED_DOCUMENTS", 1)
    scene = Scene()
    scene.issue(0)
    assert len(scene.book().entries) == 1
    scene.clock.advance(timedelta(minutes=1))
    scene.issue(1)
    with pytest.raises(TooManyDocumentsError):
        scene.book()


@pytest.mark.req("RN-13")
def test_exportar_escribe_el_libro_en_el_formato_pedido():
    scene = Scene(0)
    scene.tenant_id = asyncio.run(add_demo_space(scene.factory, scene.tenant_id))
    writer = _Writer()
    use_case = ExportInvoiceBook(GetInvoiceBook(scene.factory, scene.clock), writer)
    exported = asyncio.run(use_case.execute(scene.tenant_id, InvoiceBookFormat.CSV))
    assert exported.filename == "facturas-2026-T4-DEMOSTRACION.csv"
    assert exported.content == b"libro"
    [(book, wanted)] = writer.written
    assert book.is_demo
    assert wanted is InvoiceBookFormat.CSV


@pytest.mark.req("RN-10")
def test_las_de_otra_cuenta_no_entran():
    scene = Scene()
    scene.issue(0)
    scene.tenant_id = asyncio.run(create_account(scene.factory))
    assert scene.book().entries == ()
