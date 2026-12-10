"""Lo que el adaptador calcula en SQL coincide con la regla del dominio (R6-02, ADR-017).

Dos reglas del dinero se repiten en SQL por rendimiento, para no leer cada
factura con sus líneas y sus cobros:

- ``unpaid_invoices`` filtra en la base de datos las facturas cuyos cobros no
  llegan a lo cobrable, para que el ``LIMIT`` cuente solo las pendientes. La
  regla es ``collectible_amount`` y ``pending_balance`` (``domain.billing``).
- ``invoiced_documents`` suma en SQL lo que sustituye cada rectificativa. La
  regla es ``CorrectiveInvoice.rectified_totals`` y el neto,
  ``Invoice.net_invoiced``.

Estas pruebas leen las mismas facturas por los dos caminos (el adaptador de
consultas y el agregado reconstruido por su repositorio, con sus cobros) y
comparan. Al escenario de ``conftest.py`` se le añaden los casos que allí no
están: retención de IRPF cobrada del todo y a medias, garantía y una
sustitución de dos facturas.
"""

import asyncio
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from kapataz.application.ports.billing_queries import DateRange, SourceKind
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import CorrectionType, InvoiceType, RecipientType
from kapataz.domain.billing.ids import InvoiceId, PaymentId
from kapataz.domain.billing.invoice import (
    CorrectiveInvoice,
    Guarantee,
    Invoice,
    RectifiedInvoice,
)
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import Series
from kapataz.domain.billing.payment import (
    Payment,
    PaymentMethod,
    pending_amount,
    pending_balance,
)
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.customers.model import CustomerId
from tests.billing_support import GENERAL, SEED_AT
from tests.integration.queries.conftest import ISSUE_AT, Scenario, issue

pytestmark = pytest.mark.req("RF-CO-04")

YEAR = DateRange(date(2026, 1, 1), date(2026, 12, 31))
# Más que todas las facturas de la cuenta: aquí no se prueba el límite.
LIMIT = 100


def _money(amount: str) -> Money:
    return Money(Decimal(amount))


def _invoice(tenant_id: TenantId, customer_id: CustomerId, price: str) -> Invoice:
    return Invoice(
        id=InvoiceId(uuid4()),
        tenant_id=tenant_id,
        customer_id=customer_id,
        series=Series.invoices(),
        treatment=GENERAL,
        lines=(LineItem(description="Trabajo", quantity=Quantity.one(), unit_price=_money(price)),),
        created_at=SEED_AT,
        description="Trabajo de ejemplo",
        recipient_type=RecipientType.BUSINESS,
    )


def _substitution(originals: tuple[Invoice, ...], price: str) -> CorrectiveInvoice:
    first = originals[0]
    rectified = []
    for original in originals:
        assert original.number is not None
        assert original.issue_date is not None
        rectified.append(
            RectifiedInvoice(
                invoice_id=original.id,
                number=original.number,
                issue_date=original.issue_date,
                rectified_base=original.totals.base,
                rectified_tax=original.totals.tax,
            )
        )
    return CorrectiveInvoice(
        id=InvoiceId(uuid4()),
        tenant_id=first.tenant_id,
        customer_id=first.customer_id,
        series=Series.correctives(),
        treatment=GENERAL,
        lines=(LineItem(description="Trabajo", quantity=Quantity.one(), unit_price=_money(price)),),
        created_at=SEED_AT,
        description="Rectificación",
        recipient_type=RecipientType.BUSINESS,
        invoice_type=InvoiceType.R1,
        correction_type=CorrectionType.SUBSTITUTION,
        rectified=tuple(rectified),
        reason="Se unifican dos facturas",
    )


async def _pay(factory: UnitOfWorkFactory, invoice: Invoice, amount: str) -> None:
    async with factory() as uow:
        await uow.set_tenant(invoice.tenant_id)
        await uow.payments.add(
            Payment(
                id=PaymentId(uuid4()),
                tenant_id=invoice.tenant_id,
                invoice_id=invoice.id,
                amount=_money(amount),
                paid_at=date(2026, 11, 20),
                method=PaymentMethod.TRANSFER,
                created_at=ISSUE_AT,
            )
        )
        await uow.commit()


@dataclass(frozen=True)
class Extras:
    withholding_paid: Invoice
    withholding_partial: Invoice
    guarantee: Invoice
    substitution: Invoice


async def _add_extras(factory: UnitOfWorkFactory, scenario: Scenario) -> Extras:
    tenant, ruiz = scenario.a.tenant_id, scenario.a.ruiz
    # 1000 + 210 − 150 de IRPF: se cobran 1060 y no queda nada. Sin restar la
    # retención, el SQL la daría por pendiente.
    paid = await issue(
        factory, _invoice(tenant, ruiz, "1000.00").with_withholding(Percentage.of(15))
    )
    await _pay(factory, paid, "1060.00")
    # 2000 + 420 − 140 de IRPF = 2280 cobrables; cobrados 1000.
    partial = await issue(
        factory, _invoice(tenant, ruiz, "2000.00").with_withholding(Percentage.of(7))
    )
    await _pay(factory, partial, "1000.00")
    # La garantía no rebaja lo cobrable: se cobra al vencer.
    guarantee = await issue(
        factory,
        _invoice(tenant, ruiz, "1000.00").with_guarantee(
            Guarantee(rate=Percentage.of(5), due_date=date(2027, 6, 1))
        ),
    )
    first = await issue(factory, _invoice(tenant, ruiz, "300.00"))
    second = await issue(factory, _invoice(tenant, ruiz, "200.00"))
    substitution = await issue(factory, _substitution((first, second), "450.00"))
    return Extras(paid, partial, guarantee, substitution)


@pytest.fixture
def extras(app_factory, scenario) -> Extras:
    return asyncio.run(_add_extras(app_factory, scenario))


async def _issued_ids(factory: UnitOfWorkFactory, tenant_id: TenantId) -> set[InvoiceId]:
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        documents = await uow.billing_queries.invoiced_documents(
            period=YEAR, customer_id=None, limit=LIMIT
        )
    return {
        InvoiceId(document.ref.id)
        for document in documents
        if document.ref.kind is SourceKind.ISSUED_INVOICE
    }


async def _pending_by_domain(
    factory: UnitOfWorkFactory, tenant_id: TenantId
) -> dict[InvoiceId, tuple[Money, Money]]:
    """Lo cobrable y lo pendiente de cada emitida, del agregado y sus cobros."""
    expected = {}
    for invoice_id in await _issued_ids(factory, tenant_id):
        async with factory() as uow:
            await uow.set_tenant(tenant_id)
            invoice = await uow.invoices.get(invoice_id)
            payments = await uow.payments.list_for_invoice(invoice_id)
        assert invoice is not None
        collectible = invoice.totals.collectible
        expected[invoice_id] = (collectible, pending_amount(collectible, payments))
    return expected


@pytest.mark.req("RF-FA-06")
def test_lo_pendiente_que_filtra_el_sql_es_el_del_dominio(app_factory, scenario, extras):
    tenant_id = scenario.a.tenant_id
    expected = asyncio.run(_pending_by_domain(app_factory, tenant_id))

    async def unpaid():
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.billing_queries.unpaid_invoices(customer_id=None, limit=LIMIT)

    rows = asyncio.run(unpaid())

    by_domain = {invoice_id for invoice_id, (_, owed) in expected.items() if owed.is_positive()}
    assert {InvoiceId(row.ref.id) for row in rows} == by_domain
    for row in rows:
        collectible, pending = expected[InvoiceId(row.ref.id)]
        assert row.collectible == collectible
        assert pending_balance(row.collectible, row.paid) == pending
    # Los casos frontera están en los dos lados de la comparación.
    assert extras.withholding_paid.id not in by_domain
    assert expected[extras.withholding_partial.id] == (_money("2280.00"), _money("1280.00"))
    assert expected[extras.guarantee.id] == (_money("1210.00"), _money("1210.00"))


@pytest.mark.req("RN-F-03")
def test_lo_neto_que_suma_el_sql_es_el_del_dominio(app_factory, scenario, extras):
    tenant_id = scenario.a.tenant_id

    async def compare() -> int:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            documents = await uow.billing_queries.invoiced_documents(
                period=YEAR, customer_id=None, limit=LIMIT
            )
            compared = 0
            for document in documents:
                if document.ref.kind is not SourceKind.ISSUED_INVOICE:
                    continue
                invoice = await uow.invoices.get(InvoiceId(document.ref.id))
                assert invoice is not None
                assert document.net == invoice.net_invoiced
                if isinstance(invoice, CorrectiveInvoice):
                    assert document.rectified == invoice.rectified_totals
                compared += 1
            return compared

    # F1, F2, R1 y R2 del escenario y las seis de aquí.
    assert asyncio.run(compare()) == 10
    # 450 + 94,50 menos lo que sustituye: 300 + 63 y 200 + 42.
    assert extras.substitution.net_invoiced.base == _money("-50.00")
    assert extras.substitution.net_invoiced.tax == _money("-10.50")
