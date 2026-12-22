"""Datos de prueba de los casos de uso de lectura con el doble guionizado del puerto."""

from datetime import UTC, date, datetime
from decimal import Decimal
from fractions import Fraction
from uuid import uuid4

from kapataz.application.ports.billing_queries import (
    InvoicedDocument,
    SourceKind,
    SourceRef,
    UnpaidInvoice,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.balance import InvoiceBalance
from kapataz.domain.billing.codes import CorrectionType
from kapataz.domain.billing.money import Money
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.infrastructure.clock import FrozenClock
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

# 4 de diciembre en España (las 23:30 UTC del 3 ya son el 4 a las 00:30).
NOW = datetime(2026, 12, 3, 23, 30, tzinfo=UTC)
TODAY = date(2026, 12, 4)


def money(amount: str) -> Money:
    return Money(Decimal(amount))


def ref(kind: SourceKind = SourceKind.ISSUED_INVOICE, issued: date = TODAY) -> SourceRef:
    return SourceRef(kind=kind, id=uuid4(), number="F-2026-0001", issue_date=issued)


def invoiced(
    customer: CustomerId,
    base: str,
    *,
    kind: SourceKind = SourceKind.ISSUED_INVOICE,
    issued: date = TODAY,
    name: str = "Cliente",
    rectified: str | None = None,
) -> InvoicedDocument:
    amount = money(base)
    return InvoicedDocument(
        ref=ref(kind, issued),
        customer_id=customer,
        customer_name=name,
        base=amount,
        tax=_vat(amount),
        correction_type=None if rectified is None else CorrectionType.SUBSTITUTION,
        rectified_base=None if rectified is None else money(rectified),
        rectified_tax=None if rectified is None else _vat(money(rectified)),
    )


def _vat(base: Money) -> Money:
    return Money.round(base.as_fraction() * Fraction(21, 100))


def unpaid(
    collectible: str,
    paid: str = "0",
    *,
    overdue: str = "0",
    due: date | None = None,
    corrected: bool = False,
) -> UnpaidInvoice:
    total, done = money(collectible), money(paid)
    return UnpaidInvoice(
        ref=ref(),
        customer_id=CustomerId(uuid4()),
        customer_name="Cliente",
        balance=InvoiceBalance(
            collectible=total,
            paid=done,
            overdue=money(overdue),
            next_due=due,
            due_now=total - done,
        ),
        corrected_by_difference=corrected,
    )


def clock() -> FrozenClock:
    return FrozenClock(NOW)


def setup() -> tuple[MemoryUnitOfWorkFactory, TenantId]:
    return MemoryUnitOfWorkFactory(), TenantId(uuid4())


def add_customer(factory: MemoryUnitOfWorkFactory, tenant: TenantId) -> CustomerId:
    customer = Customer(
        id=CustomerId(uuid4()),
        tenant_id=tenant,
        name="Cliente",
        tax_id=None,
        address=None,
        created_at=NOW,
    )
    factory.state.customers[customer.id] = customer
    return customer.id
