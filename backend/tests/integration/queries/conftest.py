"""Escenario de las consultas del agente contra PostgreSQL real (ADR-017, RF-CO-04).

La demo no trae rectificativas, cobros ni histórico sin aprobar, así que cada
prueba monta su cuenta con todo eso (``build_scenario``). Datos sintéticos
(ADR-020): nombres de ejemplo y NIF con el dígito de control correcto.

Cuenta A, consultada el 04/12/2026 (``TODAY``), con todo emitido el 18/11/2026:

======  =========  ============================================  ========  =======
Doc.    Cliente    Qué es                                        Base      Cuota
======  =========  ============================================  ========  =======
F1      Ruiz       ordinaria, vence el 28/11, cobrados 500,00    1250,00   262,50
F2      López      ordinaria; la sustituye R2                     850,00   178,50
R1      Ruiz       por diferencias de F1                         -250,00   -52,50
R2      López      por sustitución de F2 (lo rectificado: F2)     800,00   168,00
—       Ruiz       borrador sin emitir: no cuenta                1250,00   262,50
H1      Ruiz       histórico aprobado, 14/03/2026                1000,00   210,00
H2      García     histórico aprobado, 10/06/2025                1020,00   214,20
—       Ruiz       documento en revisión, sin histórico               —        —
HQ      García     presupuesto histórico aprobado, 01/02/2026    1000,00   210,00
P1      Ruiz       presupuesto de la app enviado                 1000,00       —
======  =========  ============================================  ========  =======

Neto de 2026: emitidas 1800,00 + 378,00 (R2 resta 50,00 y 10,50), histórico
1000,00 + 210,00. Precio de «cuadro eléctrico»: F2 (850), H1 (800) y H2 (820);
la línea de R2 no cuenta, porque es de una rectificativa.

Cuenta B, otra cuenta con un cliente que se llama igual que Ruiz, una factura
emitida y un histórico aprobado: nada de eso puede salir en las consultas de A.
"""

import asyncio
import itertools
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import CorrectionType, InvoiceType, RecipientType
from kapataz.domain.billing.ids import InvoiceId, PaymentId, QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice, RectifiedInvoice
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.payment import Payment, PaymentMethod
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import PriceSource, Quote, QuoteLine, QuoteStatus, QuoteVersion
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import ExtractionId
from kapataz.domain.documents.source_document import SourceDocument, TextSource
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.billing_support import GENERAL, SEED_AT, DirectIssue, create_account, synthetic_dni
from tests.documents_support import Historical, add_document, new_document
from tests.integration.conftest import APP_ROLE, TestDatabase
from tests.unit.domain.document_factories import PROFESSIONAL, ext_line, extraction, vat_row

ISSUE_AT = datetime(2026, 11, 18, 10, 0, tzinfo=UTC)
TODAY = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
# Cada emisión, un milisegundo después de la anterior: el saldo lo lleva la más
# antigua de las que lo comparten, y a la misma hora lo decidiría el UUID.
_LATER = (timedelta(milliseconds=n) for n in itertools.count())
CUADRO = "Cuadro eléctrico"


@pytest.fixture
def app_factory(database: TestDatabase) -> Iterator[SqlAlchemyUnitOfWorkFactory]:
    """Unidad de trabajo real con el rol de la app (sin BYPASSRLS)."""
    engine = database.engine(APP_ROLE)
    yield SqlAlchemyUnitOfWorkFactory(engine)
    asyncio.run(engine.dispose())


@dataclass(frozen=True)
class Account:
    tenant_id: TenantId
    ruiz: CustomerId
    lopez: CustomerId | None
    garcia: CustomerId | None


@dataclass(frozen=True)
class Scenario:
    a: Account
    b: Account
    f1: Invoice
    f2: Invoice
    r1: Invoice
    r2: Invoice
    draft_id: InvoiceId
    h1: tuple[SourceDocument, Historical]
    h2: tuple[SourceDocument, Historical]
    hq: tuple[SourceDocument, Historical]
    in_review: SourceDocument
    p1: Quote
    b_invoice: Invoice
    b_historical: tuple[SourceDocument, Historical]


@pytest.fixture
def scenario(app_factory: SqlAlchemyUnitOfWorkFactory) -> Scenario:
    return asyncio.run(build_scenario(app_factory))


async def add_named_customer(
    factory: UnitOfWorkFactory, tenant_id: TenantId, name: str, tax_id: TaxId | None
) -> CustomerId:
    customer_id = CustomerId(uuid4())
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.customers.add(
            Customer(
                id=customer_id,
                tenant_id=tenant_id,
                name=name,
                tax_id=tax_id,
                address="Calle Alta 3, 39001 Santander",
                created_at=SEED_AT,
            )
        )
        await uow.commit()
    return customer_id


def _line(description: str, price: str, quantity: str = "1") -> LineItem:
    return LineItem(
        description=description,
        quantity=Quantity(Decimal(quantity)),
        unit_price=Money(Decimal(price)),
    )


def _draft(
    tenant_id: TenantId,
    customer_id: CustomerId,
    lines: tuple[LineItem, ...],
    due_date: date | None = None,
) -> Invoice:
    return Invoice(
        id=InvoiceId(uuid4()),
        tenant_id=tenant_id,
        customer_id=customer_id,
        series=Series.invoices(),
        treatment=GENERAL,
        lines=lines,
        created_at=SEED_AT,
        description="Trabajo de ejemplo",
        recipient_type=RecipientType.BUSINESS,
    ).with_dates(operation_date=None, due_date=due_date)


def _corrective(
    original: Invoice,
    lines: tuple[LineItem, ...],
    kind: CorrectionType,
    due_date: date | None = None,
) -> CorrectiveInvoice:
    assert original.number is not None
    assert original.issue_date is not None
    substitution = kind is CorrectionType.SUBSTITUTION
    return CorrectiveInvoice(
        id=InvoiceId(uuid4()),
        tenant_id=original.tenant_id,
        customer_id=original.customer_id,
        series=Series.correctives(),
        treatment=GENERAL,
        lines=lines,
        created_at=SEED_AT,
        description="Rectificación",
        recipient_type=RecipientType.BUSINESS,
        invoice_type=InvoiceType.R1,
        correction_type=kind,
        rectified=(
            RectifiedInvoice(
                invoice_id=original.id,
                number=original.number,
                issue_date=original.issue_date,
                rectified_base=original.totals.base if substitution else None,
                rectified_tax=original.totals.tax if substitution else None,
            ),
        ),
        reason="Precio equivocado",
    ).with_dates(operation_date=None, due_date=due_date)


async def issue(factory: UnitOfWorkFactory, draft: Invoice) -> Invoice:
    async with factory() as uow:
        await uow.set_tenant(draft.tenant_id)
        await uow.invoices.add_draft(draft)
        await uow.commit()
    use_case = DirectIssue(factory, FrozenClock(ISSUE_AT + next(_LATER)))
    return (await use_case.execute(draft.tenant_id, draft.id)).invoice


async def approve_historical(
    factory: UnitOfWorkFactory,
    tenant_id: TenantId,
    customer_id: CustomerId,
    *,
    issued_on: date,
    number: str,
    kind: DocumentKind = DocumentKind.INVOICE,
    second_price: str = "800.00",
) -> tuple[SourceDocument, Historical]:
    """Factura o presupuesto histórico aprobado: cuadro eléctrico y cableado (20 × 10,00)."""
    base = Decimal(second_price) + Decimal(200)
    tax = (base * Decimal("0.21")).quantize(Decimal("0.01"))
    extracted = replace(
        extraction(
            kind=kind,
            lines=(
                ext_line(CUADRO, "1", second_price, second_price),
                ext_line("Cableado", "20", "10.00", "200.00", unit="m"),
            ),
            rows=(vat_row("21", f"{base:.2f}", f"{tax:.2f}"),),
            total=f"{base + tax:.2f}",
            number=number,
            issue_date=issued_on,
        ),
        id=ExtractionId(uuid4()),
    )
    document = await add_document(factory, new_document(tenant_id))
    ready = document.mark_read(TextSource.PDF_TEXT).record_extraction(
        extracted, professional_tax_id=PROFESSIONAL
    )
    approved, historical = ready.approve(historical_id=uuid4(), customer_id=customer_id, at=SEED_AT)
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.documents.save(approved)
        await uow.historical.add(historical)
        await uow.commit()
    return approved, historical


async def _in_review(factory: UnitOfWorkFactory, tenant_id: TenantId) -> SourceDocument:
    extracted = replace(
        extraction(issue_date=date(2026, 5, 1), number="2026-0077"), id=ExtractionId(uuid4())
    )
    document = await add_document(factory, new_document(tenant_id))
    reviewed = document.mark_read(TextSource.PDF_TEXT).record_extraction(
        extracted, professional_tax_id=PROFESSIONAL
    )
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.documents.save(reviewed)
        await uow.commit()
    return reviewed


async def _sent_quote(
    factory: UnitOfWorkFactory, tenant_id: TenantId, customer: CustomerId
) -> Quote:
    version = QuoteVersion(
        id=QuoteVersionId(uuid4()),
        version=1,
        lines=(
            QuoteLine(
                id=QuoteLineId(uuid4()),
                description="Reforma de baño",
                quantity=Quantity.one(),
                unit_price=Money(Decimal("1000.00")),
                price_source=PriceSource.manual(),
            ),
        ),
        recipient_type=RecipientType.BUSINESS,
        dwelling_over_two_years=None,
        valid_until=date(2026, 12, 31),
        validity_days=(date(2026, 12, 31) - SEED_AT.date()).days,
        created_at=SEED_AT,
        sent_at=SEED_AT,
    )
    quote = Quote(
        id=QuoteId(uuid4()),
        tenant_id=tenant_id,
        customer_id=customer,
        number=DocumentNumber(Series.quotes(), 2026, 1),
        status=QuoteStatus.SENT,
        versions=(version,),
        created_at=SEED_AT,
    )
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.quotes.add(quote)
        await uow.commit()
    return quote


async def build_scenario(factory: UnitOfWorkFactory) -> Scenario:
    tenant = await create_account(factory)
    ruiz = await add_named_customer(factory, tenant, "Construcciones Ruiz", TaxId("B12345674"))
    lopez = await add_named_customer(factory, tenant, "María López Pérez", synthetic_dni(40))
    garcia = await add_named_customer(factory, tenant, "Reformas García", None)

    f1 = await issue(
        factory,
        _draft(
            tenant,
            ruiz,
            (_line("Mano de obra", "100.00", "10"), _line("Material", "100.00", "2.5")),
            due_date=date(2026, 11, 28),
        ),
    )
    f2 = await issue(factory, _draft(tenant, lopez, (_line(CUADRO, "850.00"),)))
    r1 = await issue(
        factory,
        _corrective(f1, (_line("Descuento acordado", "-250.00"),), CorrectionType.DIFFERENCE),
    )
    r2 = await issue(
        factory,
        _corrective(
            f2,
            (_line(CUADRO, "800.00"),),
            CorrectionType.SUBSTITUTION,
            due_date=date(2026, 12, 18),
        ),
    )
    draft = _draft(tenant, ruiz, (_line("Mano de obra", "125.00", "10"),))
    async with factory() as uow:
        await uow.set_tenant(tenant)
        await uow.invoices.add_draft(draft)
        await uow.payments.add(
            Payment(
                id=PaymentId(uuid4()),
                tenant_id=tenant,
                invoice_id=f1.id,
                amount=Money(Decimal("500.00")),
                paid_at=date(2026, 11, 20),
                method=PaymentMethod.TRANSFER,
                created_at=ISSUE_AT,
            )
        )
        await uow.commit()

    h1 = await approve_historical(
        factory, tenant, ruiz, issued_on=date(2026, 3, 14), number="2026-0042"
    )
    h2 = await approve_historical(
        factory,
        tenant,
        garcia,
        issued_on=date(2025, 6, 10),
        number="2025-0013",
        second_price="820.00",
    )
    hq = await approve_historical(
        factory,
        tenant,
        garcia,
        issued_on=date(2026, 2, 1),
        number="P-2026-0003",
        kind=DocumentKind.QUOTE,
    )
    in_review = await _in_review(factory, tenant)
    p1 = await _sent_quote(factory, tenant, ruiz)

    other = await create_account(factory)
    other_ruiz = await add_named_customer(factory, other, "Construcciones Ruiz", TaxId("B12345674"))
    b_invoice = await issue(
        factory, _draft(other, other_ruiz, (_line(CUADRO, "5000.00"),), date(2026, 11, 19))
    )
    b_historical = await approve_historical(
        factory, other, other_ruiz, issued_on=date(2026, 4, 1), number="B-1", second_price="9000.00"
    )
    return Scenario(
        a=Account(tenant, ruiz, lopez, garcia),
        b=Account(other, other_ruiz, None, None),
        f1=f1,
        f2=f2,
        r1=r1,
        r2=r2,
        draft_id=draft.id,
        h1=h1,
        h2=h2,
        hq=hq,
        in_review=in_review,
        p1=p1,
        b_invoice=b_invoice,
        b_historical=b_historical,
    )
