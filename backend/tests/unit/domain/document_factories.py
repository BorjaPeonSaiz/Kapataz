"""Constructores de documentos importados y extracciones para las pruebas del dominio.

Por defecto construyen la factura del escenario «Extracción que no cuadra», pero
cuadrando: cuadro eléctrico (1 × 800,00) y cableado (20 × 10,00), base
1.000,00 €, IVA del 21 % 210,00 € y total 1.210,00 €. Cada prueba cambia solo
lo que comprueba.
"""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.extraction import (
    Confidence,
    DocumentKind,
    Extracted,
    ExtractedLine,
    ExtractedParty,
    ExtractedVatRow,
    Extraction,
    ExtractionOrigin,
)
from kapataz.domain.documents.ids import ExtractionId, SourceDocumentId
from kapataz.domain.documents.source_document import DocumentOrigin, SourceDocument, TextSource
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.domain.purchases.cost_price import CostPrice, cost_price_of
from kapataz.domain.purchases.model import PurchaseDocument

NOW = datetime(2026, 11, 23, 10, 0, tzinfo=UTC)
LATER = datetime(2026, 11, 23, 11, 0, tzinfo=UTC)
TENANT = TenantId(uuid4())
CUSTOMER_ID = CustomerId(uuid4())
# NIF sintéticos con el dígito de control correcto (ADR-020).
ISSUER_NIF = "12345678Z"
CUSTOMER_NIF = "B12345674"
SUPPLIER_NIF = "A58818501"
# El NIF de «Mis datos», con el que se comprueba quién emite (RN-14).
PROFESSIONAL = TaxId(ISSUER_NIF)
HASH = ContentHash.of(b"%PDF-1.7 factura de prueba")
# Sin garantía, el líquido a percibir es el total: por defecto, el mismo.
SAME_AS_TOTAL = "="


def ok[T](value: T | None) -> Extracted[T]:
    return Extracted(value, Confidence.HIGH)


def low[T](value: T | None) -> Extracted[T]:
    return Extracted(value, Confidence.LOW)


def none[T]() -> Extracted[T]:
    """Campo que el documento no trae, con el tipo que pida quien lo usa."""
    return Extracted(None, Confidence.HIGH)


def price(value: str) -> UnitPrice:
    return UnitPrice(Decimal(value))


def money(amount: str) -> Money:
    return Money(Decimal(amount))


def pct(value: str) -> Percentage:
    return Percentage(Decimal(value))


def party(
    name: str | None = "Construcciones Ruiz",
    tax_id: str | None = CUSTOMER_NIF,
    address: str | None = "Calle Alta 3, 39001 Santander",
) -> ExtractedParty:
    return ExtractedParty(name=ok(name), tax_id=ok(tax_id), address=ok(address))


ISSUER = party("Electricidad Ejemplo", ISSUER_NIF, "Calle Mayor 1, 39002 Santander")


def ext_line(
    concept: str | None,
    quantity: str | None,
    unit_price: str | None,
    amount: str | None,
    *,
    rate: str | None = "21",
    discount: str | None = None,
    unit: str | None = "ud",
    reference: Extracted[str] | None = None,
) -> ExtractedLine:
    return ExtractedLine(
        concept=ok(concept),
        quantity=ok(None if quantity is None else Quantity(Decimal(quantity))),
        unit=ok(unit),
        unit_price=ok(None if unit_price is None else price(unit_price)),
        discount=ok(None if discount is None else pct(discount)),
        amount=ok(None if amount is None else money(amount)),
        vat_rate=ok(None if rate is None else pct(rate)),
        item_reference=reference,
    )


def vat_row(rate: str | None, base: str | None, amount: str | None) -> ExtractedVatRow:
    return ExtractedVatRow(
        rate=ok(None if rate is None else pct(rate)),
        base=ok(None if base is None else money(base)),
        amount=ok(None if amount is None else money(amount)),
    )


SCENARIO_LINES = (
    ext_line("Cuadro eléctrico", "1", "800.00", "800.00"),
    ext_line("Cableado", "20", "10.00", "200.00", unit="m"),
)


def extraction(
    *,
    kind: DocumentKind = DocumentKind.INVOICE,
    origin: ExtractionOrigin = ExtractionOrigin.MODEL,
    lines: tuple[ExtractedLine, ...] = SCENARIO_LINES,
    rows: tuple[ExtractedVatRow, ...] = (vat_row("21", "1000.00", "210.00"),),
    total: str | None = "1210.00",
    amount_due: str | None = SAME_AS_TOTAL,
    customer: ExtractedParty | None = None,
    reverse_charge: bool | None = False,
    withholding: tuple[str | None, str | None] = (None, None),
    guarantee: tuple[str | None, str | None] = (None, None),
    number: str | None = "2025-0042",
    issue_date: date | None = date(2025, 3, 14),
    subject: Extracted[str] | None = None,
) -> Extraction:
    """``subject`` None por defecto: «sin leer», como el extractor del modelo de hoy."""
    if amount_due == SAME_AS_TOTAL:
        amount_due = total
    return Extraction(
        id=ExtractionId(uuid4()),
        origin=origin,
        created_at=NOW,
        kind=kind,
        issuer=ISSUER,
        customer=party() if customer is None else customer,
        number=ok(number),
        issue_date=ok(issue_date),
        valid_until=none(),
        due_date=none(),
        lines=lines,
        vat_breakdown=rows,
        reverse_charge=ok(reverse_charge),
        withholding_rate=ok(None if withholding[0] is None else pct(withholding[0])),
        withholding_amount=ok(None if withholding[1] is None else money(withholding[1])),
        guarantee_rate=ok(None if guarantee[0] is None else pct(guarantee[0])),
        guarantee_amount=ok(None if guarantee[1] is None else money(guarantee[1])),
        total=ok(None if total is None else money(total)),
        amount_due=ok(None if amount_due is None else money(amount_due)),
        subject=subject,
    )


SUPPLIER = party("Suministros Ejemplo", SUPPLIER_NIF, "Polígono Raos 7, 39011 Santander")


def supplier_extraction(
    kind: DocumentKind = DocumentKind.SUPPLIER_INVOICE, **changes: object
) -> Extraction:
    """La misma factura, emitida por un proveedor al profesional."""
    return replace(
        extraction(kind=kind, customer=ISSUER),
        **{"issuer": SUPPLIER, **changes},  # type: ignore[arg-type]
    )


def corrected(base: Extraction, **changes: object) -> Extraction:
    """La misma extracción corregida en la revisión: otra, con origen REVIEW."""
    return replace(
        base,
        id=ExtractionId(uuid4()),
        origin=ExtractionOrigin.REVIEW,
        **changes,  # type: ignore[arg-type]
    )


def uploaded(
    filename: str = "Factura-ruiz.pdf", origin: DocumentOrigin = DocumentOrigin.PDF
) -> SourceDocument:
    return SourceDocument.upload(
        id=SourceDocumentId(uuid4()),
        tenant_id=TENANT,
        filename=filename,
        content_hash=HASH,
        at=NOW,
        origin=origin,
    )


def read(
    text_source: TextSource = TextSource.PDF_TEXT, origin: DocumentOrigin = DocumentOrigin.PDF
) -> SourceDocument:
    return uploaded(origin=origin).mark_read(text_source)


def in_review(extracted: Extraction | None = None) -> SourceDocument:
    return read().record_extraction(
        extraction() if extracted is None else extracted, professional_tax_id=PROFESSIONAL
    )


def cost_prices_of(document: PurchaseDocument) -> tuple[CostPrice, ...]:
    """El precio de coste de cada línea del documento que lo trae, en su orden."""
    prices = (
        cost_price_of(
            line,
            supplier_id=document.supplier_id,
            kind=document.kind,
            issue_date=document.issue_date,
            approved_at=document.approved_at,
            purchase_document_id=document.id,
            line_position=position,
        )
        for position, line in enumerate(document.lines)
    )
    return tuple(price for price in prices if price is not None)
