"""Conversión entre los objetos de la ingesta y los esquemas de la API.

Solo traduce formas: los textos visibles (motivo de descarte, de fallo y de
revisión) los escribe el dominio, y las reglas las aplican los casos de uso.
Los importes salen y entran como texto decimal; aquí se pasan a ``Decimal`` y
el dominio los valida (``InvalidAmountError`` → ``/problemas/importe-no-valido``).
"""

import base64
import binascii
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from kapataz.api.schemas.cursor import InvalidCursorError
from kapataz.api.schemas.documents import (
    CorrectionRequest,
    CustomerOut,
    DocumentCardOut,
    DocumentDetailOut,
    DocumentProgressOut,
    DocumentSummaryOut,
    ExtractionOut,
    ExtractionValues,
    FieldLocationOut,
    FieldOut,
    LineValues,
    PartyValues,
    ReviewReasonOut,
    SupplierOut,
    SuspiciousContentOut,
    VatRowValues,
    decimal_text,
)
from kapataz.application.ports.documents import DocumentCursor, DocumentProgress, DocumentSummary
from kapataz.application.use_cases.documents.correct_extraction import (
    ExtractionCorrection,
    LineCorrection,
    PartyCorrection,
    VatRowCorrection,
)
from kapataz.application.use_cases.documents.get_document import DocumentView
from kapataz.domain.billing.errors import InvalidAmountError
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.customers.model import Customer
from kapataz.domain.documents.extraction import (
    DocumentKind,
    Extracted,
    ExtractedParty,
    Extraction,
)
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.review import ReviewReason
from kapataz.domain.documents.source_document import SourceDocument
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.domain.purchases.supplier import Supplier

_CURSOR_SEPARATOR = "|"


# ---------------------------------------------------------------- salida


def summary_out(summary: DocumentSummary | SourceDocument) -> DocumentSummaryOut:
    failure = summary.failure
    discarded_as = summary.discarded_as
    return DocumentSummaryOut(
        id=summary.id,
        filename=summary.filename,
        status=summary.status.value,
        origin=summary.origin.value,
        kind=None if summary.kind is None else summary.kind.value,
        uploaded_at=summary.uploaded_at,
        approved_at=summary.approved_at,
        discarded_as=None if discarded_as is None else discarded_as.value,
        discard_reason=None if discarded_as is None else discarded_as.discard_reason,
        failure=None if failure is None else failure.value,
        failure_message=None if failure is None else failure.message,
        failure_retriable=None if failure is None else failure.is_retriable,
        review_reason_count=len(summary.review_reasons),
        card=None if summary.extraction is None else _card_out(summary.extraction),
        quick_confirm=summary.quick_confirm,
    )


def _card_out(extraction: Extraction) -> DocumentCardOut:
    return DocumentCardOut(
        issuer=extraction.issuer.name.value,
        number=extraction.number.value,
        issue_date=extraction.issue_date.value,
        total=_money_text(extraction.total.value),
    )


def detail_out(view: DocumentView) -> DocumentDetailOut:
    document = view.document
    return DocumentDetailOut(
        **summary_out(document).model_dump(),
        text_source=None if document.text_source is None else document.text_source.value,
        review_reasons=[reason_out(reason) for reason in view.review_reasons],
        suspicious_content=[
            SuspiciousContentOut(source=finding.source.value, page=finding.page)
            for finding in document.suspicious_content
        ],
        extraction=None if document.extraction is None else extraction_out(document.extraction),
        customer=None if view.customer is None else customer_out(view.customer),
        supplier=None if view.supplier is None else supplier_out(view.supplier),
        issuer_doubt=None if document.issuer_doubt is None else document.issuer_doubt.value,
        duplicate_of=document.duplicate_of,
    )


def reason_out(reason: ReviewReason) -> ReviewReasonOut:
    difference = reason.difference
    return ReviewReasonOut(
        code=reason.code.value,
        severity=reason.severity.value,
        detail=reason.detail,
        field=reason.field,
        printed=_money_text(reason.printed),
        expected=_money_text(reason.expected),
        difference=_money_text(difference),
    )


def extraction_out(extraction: Extraction) -> ExtractionOut:
    return ExtractionOut(
        id=extraction.id,
        origin=extraction.origin.value,
        kind=extraction.kind.value,  # type: ignore[arg-type]  # «otro» no se extrae
        created_at=extraction.created_at,
        values=_values(extraction),
        fields=[
            FieldOut(
                path=field.path,
                label=field.label,
                confidence=field.extracted.confidence.value,
                location=_location(field.extracted),
            )
            for field in extraction.fields()
        ],
    )


def customer_out(customer: Customer) -> CustomerOut:
    return CustomerOut(
        id=customer.id,
        name=customer.name,
        tax_id=None if customer.tax_id is None else str(customer.tax_id),
        address=customer.address,
        lock_version=customer.lock_version,
    )


def supplier_out(supplier: Supplier) -> SupplierOut:
    return SupplierOut(
        id=supplier.id,
        name=supplier.name,
        tax_id=None if supplier.tax_id is None else str(supplier.tax_id),
        address=supplier.address,
    )


def progress_out(progress: DocumentProgress) -> DocumentProgressOut:
    return DocumentProgressOut(
        id=progress.id,
        status=progress.status.value,
        kind=None if progress.kind is None else progress.kind.value,
        discarded_as=None if progress.discarded_as is None else progress.discarded_as.value,
        failure=None if progress.failure is None else progress.failure.value,
    )


def _values(extraction: Extraction) -> ExtractionValues:
    return ExtractionValues(
        issuer=_party(extraction.issuer),
        customer=_party(extraction.customer),
        number=extraction.number.value,
        issue_date=extraction.issue_date.value,
        valid_until=extraction.valid_until.value,
        due_date=extraction.due_date.value,
        lines=[
            LineValues(
                concept=line.concept.value,
                item_reference=None if line.item_reference is None else line.item_reference.value,
                quantity=_decimal_of(line.quantity.value),
                unit=line.unit.value,
                unit_price=_price_text(line.unit_price.value),
                discount=_decimal_of(line.discount.value),
                amount=_money_text(line.amount.value),
                vat_rate=_decimal_of(line.vat_rate.value),
            )
            for line in extraction.lines
        ],
        vat_breakdown=[
            VatRowValues(
                rate=_decimal_of(row.rate.value),
                base=_money_text(row.base.value),
                amount=_money_text(row.amount.value),
            )
            for row in extraction.vat_breakdown
        ],
        reverse_charge=extraction.reverse_charge.value,
        withholding_rate=_decimal_of(extraction.withholding_rate.value),
        withholding_amount=_money_text(extraction.withholding_amount.value),
        guarantee_rate=_decimal_of(extraction.guarantee_rate.value),
        guarantee_amount=_money_text(extraction.guarantee_amount.value),
        total=_money_text(extraction.total.value),
        amount_due=_money_text(extraction.amount_due.value),
        subject=None if extraction.subject is None else extraction.subject.value,
    )


def _party(party: ExtractedParty) -> PartyValues:
    return PartyValues(
        name=party.name.value, tax_id=party.tax_id.value, address=party.address.value
    )


def _location(extracted: Extracted[object]) -> FieldLocationOut | None:
    location = extracted.location
    if location is None:
        return None
    return FieldLocationOut(
        page=location.page,
        x0=location.x0,
        top=location.top,
        x1=location.x1,
        bottom=location.bottom,
    )


def _money_text(money: Money | None) -> str | None:
    return None if money is None else str(money.amount)


def _price_text(price: UnitPrice | None) -> str | None:
    return None if price is None else str(price)


def _decimal_of(value: Quantity | Percentage | None) -> str | None:
    return None if value is None else decimal_text(value.value)


# ---------------------------------------------------------------- entrada


def correction_in(values: CorrectionRequest) -> ExtractionCorrection:
    return ExtractionCorrection(
        issuer=_party_in(values.issuer),
        customer=_party_in(values.customer),
        number=values.number,
        issue_date=values.issue_date,
        valid_until=values.valid_until,
        due_date=values.due_date,
        lines=tuple(
            LineCorrection(
                concept=line.concept,
                item_reference=line.item_reference,
                quantity=_parsed(line.quantity, Quantity),
                unit=line.unit,
                unit_price=_parsed(line.unit_price, UnitPrice),
                discount=_parsed(line.discount, Percentage),
                amount=_parsed(line.amount, Money),
                vat_rate=_parsed(line.vat_rate, Percentage),
            )
            for line in values.lines
        ),
        vat_breakdown=tuple(
            VatRowCorrection(
                rate=_parsed(row.rate, Percentage),
                base=_parsed(row.base, Money),
                amount=_parsed(row.amount, Money),
            )
            for row in values.vat_breakdown
        ),
        reverse_charge=values.reverse_charge,
        withholding_rate=_parsed(values.withholding_rate, Percentage),
        withholding_amount=_parsed(values.withholding_amount, Money),
        guarantee_rate=_parsed(values.guarantee_rate, Percentage),
        guarantee_amount=_parsed(values.guarantee_amount, Money),
        total=_parsed(values.total, Money),
        amount_due=_parsed(values.amount_due, Money),
        subject=values.subject,
        kind=None if values.kind is None else DocumentKind(values.kind),
    )


def _party_in(party: PartyValues) -> PartyCorrection:
    return PartyCorrection(name=party.name, tax_id=party.tax_id, address=party.address)


def _parsed[T](text: str | None, build: Callable[[Decimal], T]) -> T | None:
    if text is None:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation as error:  # pragma: no cover - el patrón del esquema lo impide
        raise InvalidAmountError("No es un número decimal.") from error
    return build(value)


# ---------------------------------------------------------------- cursor


def cursor_text(cursor: DocumentCursor) -> str:
    raw = f"{cursor.uploaded_at.isoformat()}{_CURSOR_SEPARATOR}{cursor.id}"
    return base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii").rstrip("=")


def cursor_in(text: str) -> DocumentCursor:
    try:
        padded = text + "=" * (-len(text) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
        uploaded_at, document_id = raw.split(_CURSOR_SEPARATOR)
        at = datetime.fromisoformat(uploaded_at)
        cursor = DocumentCursor(at, SourceDocumentId(UUID(document_id)))
    except (ValueError, UnicodeError, binascii.Error) as error:
        raise InvalidCursorError("El cursor no es válido.") from error
    if at.tzinfo is None:
        raise InvalidCursorError("El cursor no es válido.")
    return cursor
