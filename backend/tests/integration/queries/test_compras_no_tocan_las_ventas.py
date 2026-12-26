"""Una compra no cambia ninguna cifra de ventas (RN-14, verificación de ADR-036).

Se confirma, por el camino de la app, una factura de proveedor con el mismo
concepto, unidad y periodo que las ventas del escenario (``conftest.py``): lo
facturado, el precio habitual y el precio propuesto tienen que ser los mismos.
"""

import asyncio
from datetime import date, timedelta
from decimal import Decimal

import pytest

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.use_cases.documents.approve_document import ApproveDocument
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.prices.propose_quote_lines import (
    LinePriceRequest,
    ProposeQuoteLines,
)
from kapataz.application.use_cases.queries.common import RelativePeriod
from kapataz.application.use_cases.queries.total_invoiced import TotalInvoiced
from kapataz.application.use_cases.queries.usual_price import GetUsualPrice
from kapataz.domain.billing.money import Money
from kapataz.domain.documents.source_document import TextSource
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.documents_api_support import model_supplier_extraction
from tests.documents_support import add_document, new_document
from tests.integration.queries.conftest import CUADRO, TODAY
from tests.unit.domain.document_factories import PROFESSIONAL, ext_line, money, ok, vat_row

_THIS_YEAR = DateRange(date(2026, 1, 1), date(2026, 12, 31))


def _sales(app_factory, tenant_id):
    """Todo lo que RN-14 dice que una compra no toca."""
    clock = FrozenClock(TODAY)

    async def read():
        return (
            await TotalInvoiced(app_factory, clock).execute(
                tenant_id, period=RelativePeriod.THIS_YEAR
            ),
            await GetUsualPrice(app_factory, clock).execute(tenant_id, CUADRO),
            await ProposeQuoteLines(app_factory, clock).execute(
                tenant_id, [LinePriceRequest(description=CUADRO, unit="ud")]
            ),
        )

    return asyncio.run(read())


def _bought(app_factory, tenant_id):
    async def read():
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.purchases.totals(supplier_id=None, period=_THIS_YEAR)

    return asyncio.run(read())


def _buy_the_same_concept(app_factory, tenant_id):
    """Una factura de proveedor de «cuadro eléctrico», confirmada con el caso de uso."""
    document = new_document(tenant_id)
    asyncio.run(add_document(app_factory, document))
    invoice = model_supplier_extraction(
        issue_date=ok(date(2026, 11, 18)),
        lines=(ext_line(CUADRO, "2", "500.00", "1000.00"),),
        vat_breakdown=(vat_row("21", "1000.00", "210.00"),),
        total=ok(money("1210.00")),
        amount_due=ok(money("1210.00")),
    )
    reviewed = document.mark_read(TextSource.PDF_TEXT).record_extraction(
        invoice, professional_tax_id=PROFESSIONAL
    )

    async def confirm():
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.documents.save(reviewed)
            await uow.commit()
        clock = FrozenClock(TODAY + timedelta(minutes=1))
        await ApproveDocument(app_factory, clock, FakeSubscriptions()).execute(
            tenant_id, document.id
        )

    asyncio.run(confirm())
    return document


@pytest.mark.req("RN-14")
@pytest.mark.req("RN-08")
def test_confirmar_y_excluir_una_compra_no_cambia_ninguna_cifra_de_ventas(app_factory, scenario):
    tenant_id = scenario.a.tenant_id
    before = _sales(app_factory, tenant_id)
    invoiced, usual, _ = before
    # El escenario tiene ventas del mismo concepto y del mismo año que la compra.
    assert invoiced.amounts.total.base == Money(Decimal("2800.00"))
    assert usual.price is not None

    document = _buy_the_same_concept(app_factory, tenant_id)

    assert _sales(app_factory, tenant_id) == before
    bought = _bought(app_factory, tenant_id)
    assert (bought.base, bought.tax) == (Money(Decimal("1000.00")), Money(Decimal("210.00")))

    asyncio.run(ExcludeDocument(app_factory, FakeSubscriptions()).execute(tenant_id, document.id))

    assert _bought(app_factory, tenant_id).base == Money(Decimal("0.00"))
    assert _sales(app_factory, tenant_id) == before
