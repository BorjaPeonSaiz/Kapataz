"""El libro exportado contra PostgreSQL, con el escenario de las consultas (RF-FA-09).

- Su total es lo facturado con la app que dice el chat en el mismo periodo (CA-FA-50).
- El doble en memoria da las mismas filas.
- Nada de otra cuenta (RN-10).
"""

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.invoice_book import InvoiceBookFormat
from kapataz.application.use_cases.invoices.export_book import ExportInvoiceBook, GetInvoiceBook
from kapataz.application.use_cases.queries.common import RelativePeriod
from kapataz.application.use_cases.queries.total_invoiced import TotalInvoiced
from kapataz.domain.billing.codes import CorrectionType
from kapataz.domain.billing.money import Money
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.export.invoice_book_files import InvoiceBookFiles
from tests.book_support import sheet_rows
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.integration.queries.conftest import TODAY, build_scenario

pytestmark = pytest.mark.req("RF-FA-09")


def _book(factory, tenant_id, start=None, end=None):
    get_book = GetInvoiceBook(factory, FrozenClock(TODAY))
    return asyncio.run(get_book.execute(tenant_id, start, end))


@pytest.mark.req("RF-CO-03", "RN-F-03")
def test_el_total_del_excel_es_lo_facturado_del_chat(app_factory, scenario):
    chat = asyncio.run(
        TotalInvoiced(app_factory, FrozenClock(TODAY)).execute(
            scenario.a.tenant_id, period=RelativePeriod.THIS_QUARTER
        )
    ).amounts.issued
    export = ExportInvoiceBook(GetInvoiceBook(app_factory, FrozenClock(TODAY)), InvoiceBookFiles())
    content = asyncio.run(export.execute(scenario.a.tenant_id, InvoiceBookFormat.XLSX)).content

    # R2 sustituye a F2: suma solo los 50,00 € que baja.
    assert chat.base == Money.of("1800.00")
    *_, totals, _note = sheet_rows(content)
    assert (Decimal(totals["H"]), Decimal(totals["J"]), Decimal(totals["N"])) == (
        chat.base.amount,
        chat.tax.amount,
        chat.total.amount,
    )


def test_una_fila_por_emitida_con_lo_que_se_guardo_al_emitir(app_factory, scenario):
    entries = _book(app_factory, scenario.a.tenant_id).entries

    # Ni el borrador ni el histórico; por fecha, serie y número.
    assert [str(entry.number) for entry in entries] == [
        "F-2026-0001",
        "F-2026-0002",
        "R-2026-0001",
        "R-2026-0002",
    ]
    first, _, difference, substitution = entries
    assert (first.customer_name, first.customer_tax_id) == ("Construcciones Ruiz", "B12345674")
    assert (first.base, first.tax, first.total) == (
        Money.of("1250.00"),
        Money.of("262.50"),
        Money.of("1512.50"),
    )
    assert (difference.correction_type, difference.rectified) == (CorrectionType.DIFFERENCE, None)
    assert [str(number) for number in difference.rectifies] == ["F-2026-0001"]
    assert substitution.rectified == (Money.of("850.00"), Money.of("178.50"))
    assert [str(number) for number in substitution.rectifies] == ["F-2026-0002"]
    assert substitution.net.base == Money.of("-50.00")


def test_el_doble_en_memoria_da_las_mismas_filas(app_factory, scenario):
    memory = MemoryUnitOfWorkFactory()
    copy = asyncio.run(build_scenario(memory))
    assert (
        _book(memory, copy.a.tenant_id).entries == _book(app_factory, scenario.a.tenant_id).entries
    )


def test_el_periodo_incluye_sus_dos_dias_y_el_limite_recorta(app_factory, scenario):
    day = date(2026, 11, 18)
    tenant_id = scenario.a.tenant_id
    assert len(_book(app_factory, tenant_id, day, day).entries) == 4
    assert _book(app_factory, tenant_id, date(2026, 10, 1), date(2026, 11, 17)).entries == ()
    assert _book(app_factory, tenant_id, date(2026, 11, 19), date(2026, 12, 31)).entries == ()

    async def first_two():
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.invoice_book.entries(DateRange(day, day), limit=2)

    assert [entry.number.sequence for entry in asyncio.run(first_two())] == [1, 2]


@pytest.mark.req("RN-10")
def test_cada_cuenta_exporta_solo_lo_suyo(app_factory, scenario):
    [entry] = _book(app_factory, scenario.b.tenant_id).entries
    assert entry.base == Money.of("5000.00")
    assert all(
        found.base != entry.base for found in _book(app_factory, scenario.a.tenant_id).entries
    )
