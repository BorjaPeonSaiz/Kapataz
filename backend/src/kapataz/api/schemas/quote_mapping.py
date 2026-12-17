"""Conversión entre los objetos de presupuestos y los esquemas de la API.

Solo traduce formas. Los totales salen de ``quote_totals`` (dominio) y los
importes viajan como texto; al entrar, el dominio los valida
(``InvalidAmountError`` → ``/problemas/importe-no-valido``).
"""

import base64
import binascii
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from kapataz.api.schemas.document_mapping import InvalidCursorError
from kapataz.api.schemas.documents import decimal_text
from kapataz.api.schemas.quotes import (
    CatalogItemOut,
    CatalogSuggestionOut,
    CustomerSummaryOut,
    MissingDataOut,
    PriceProposalOut,
    PriceSourceOut,
    QuoteContentIn,
    QuoteCountsOut,
    QuoteCustomerOut,
    QuoteLineOut,
    QuoteOut,
    QuoteSendSummaryOut,
    QuoteSummaryOut,
    QuoteTotalsOut,
    QuoteVersionOut,
    QuoteVersionSummaryOut,
    ReplacedProposalOut,
    TaxRowOut,
    UsualPriceOut,
    UsualPriceSampleOut,
    UsualPriceValueOut,
    VatPendingReasonValue,
    VersionStateValue,
)
from kapataz.application.ports.repositories import QuoteCursor, QuoteListItem
from kapataz.application.use_cases.catalog.suggestions import CatalogSuggestion
from kapataz.application.use_cases.prices.propose_quote_lines import LinePriceProposal
from kapataz.application.use_cases.queries.usual_price import UsualPriceResult
from kapataz.application.use_cases.quotes.common import (
    QuoteDraftInput,
    QuoteLineInput,
    QuoteView,
)
from kapataz.application.use_cases.quotes.quote_pdf import QuoteSendSummary
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.errors import InvalidAmountError, MissingQuoteData
from kapataz.domain.billing.ids import QuoteId, QuoteLineId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.quote import (
    PriceReferenceKind,
    PriceSource,
    PriceSourceKind,
    Quote,
    QuoteLine,
    QuoteStatus,
    QuoteTotals,
    QuoteVersion,
    quote_totals,
)
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId
from kapataz.domain.catalog.usual_price import UsualPrice
from kapataz.domain.customers.model import Customer

_CURSOR_SEPARATOR = "|"


# ---------------------------------------------------------------- salida


def _money(value: Money | None) -> str | None:
    return None if value is None else str(value.amount)


def _rate(percent: Decimal) -> str:
    return decimal_text(percent)


def source_out(source: PriceSource, numbers: Mapping[QuoteId, DocumentNumber]) -> PriceSourceOut:
    number = None
    if source.reference_kind is PriceReferenceKind.QUOTE and source.reference_id is not None:
        found = numbers.get(QuoteId(source.reference_id))
        number = None if found is None else str(found)
    return PriceSourceOut(
        kind=source.kind.value,
        sample_count=source.sample_count,
        min=_money(source.minimum),
        max=_money(source.maximum),
        excluded_count=source.excluded_count,
        reference_id=source.reference_id,
        reference_kind=None if source.reference_kind is None else source.reference_kind.value,
        reference_number=number,
    )


def line_out(
    line: QuoteLine, position: int, numbers: Mapping[QuoteId, DocumentNumber]
) -> QuoteLineOut:
    proposal = line.replaced_proposal
    return QuoteLineOut(
        id=line.id,
        position=position,
        description=line.description,
        quantity=decimal_text(line.quantity.value),
        unit=line.unit,
        unit_price=_money(line.unit_price),
        discount_pct=None if line.discount is None else decimal_text(line.discount.value),
        is_material=line.is_material,
        outside_works=line.outside_works,
        amount=_money(line.priced_base),
        price_source=source_out(line.price_source, numbers),
        replaced_proposal=None
        if proposal is None
        else ReplacedProposalOut(
            unit_price=str(proposal.unit_price.amount),
            price_source=source_out(proposal.source, numbers),
        ),
    )


def totals_out(version: QuoteVersion, totals: QuoteTotals) -> QuoteTotalsOut:
    decision = totals.vat
    pending_reason: VatPendingReasonValue | None = None
    if decision is None:
        pending_reason = "recipient" if version.recipient_type is None else "dwelling"
    percent = totals.material.percent
    return QuoteTotalsOut(
        base=str(totals.base.amount),
        vat_status="pending" if decision is None else "resolved",
        vat_pending_reason=pending_reason,
        works_rate=None if decision is None else _rate(decision.rate.percent),
        rate_reasons=[] if decision is None else [reason.value for reason in decision.reasons],
        breakdown=[
            TaxRowOut(
                rate=_rate(row.treatment.rate.percent) if row.treatment.rate else "0",
                base=str(row.base.amount),
                amount=str(row.tax.amount),
            )
            for row in totals.breakdown
        ],
        tax=_money(totals.tax),
        total=_money(totals.total),
        unpriced_lines=totals.unpriced_lines,
        material_share_pct=None if percent is None else f"{percent:.2f}",
        material_near_limit=decision is not None and decision.warn_material_near_limit,
    )


def missing_out(missing: tuple[MissingQuoteData, ...]) -> list[MissingDataOut]:
    return [
        MissingDataOut.model_validate({"field": item.field, "line_id": item.line_id})
        for item in missing
    ]


def _state(quote: Quote, version: QuoteVersion) -> VersionStateValue:
    if not version.is_sent:
        return "draft"
    in_force = quote.last_sent_version
    return "sent" if in_force is not None and in_force.id == version.id else "superseded"


def version_out(view: QuoteView, version: QuoteVersion) -> QuoteVersionOut:
    numbers = view.referenced_numbers
    return QuoteVersionOut(
        id=version.id,
        version=version.version,
        state=_state(view.quote, version),
        subject=version.subject,
        conditions=version.conditions,
        validity_days=version.validity_days,
        valid_until=version.valid_until,
        recipient_type=None if version.recipient_type is None else version.recipient_type.value,
        dwelling_over_two_years=version.dwelling_over_two_years,
        created_at=version.created_at,
        sent_at=version.sent_at,
        lines=[
            line_out(line, position, numbers)
            for position, line in enumerate(version.lines, start=1)
        ],
        totals=totals_out(version, quote_totals(version)),
        missing_send_data=[] if version.is_sent else missing_out(version.missing_send_data()),
    )


def quote_out(view: QuoteView) -> QuoteOut:
    quote = view.quote
    in_force = quote.last_sent_version
    return QuoteOut(
        id=quote.id,
        number=str(quote.number),
        status=quote.status.value,
        customer=QuoteCustomerOut(id=quote.customer_id, name=view.customer_name),
        created_at=quote.created_at,
        lock_version=quote.lock_version,
        has_unsent_version=quote.has_unsent_version,
        in_force_version=None if in_force is None else in_force.version,
        current_version=version_out(view, quote.current_version),
        versions=[_version_summary(quote, version) for version in quote.versions],
    )


def send_summary_out(summary: QuoteSendSummary) -> QuoteSendSummaryOut:
    totals = summary.totals
    return QuoteSendSummaryOut(
        number=str(summary.quote.number),
        version=summary.version.version,
        lock_version=summary.quote.lock_version,
        customer_name=summary.customer_name,
        base=str(totals.base.amount),
        total=_money(totals.total),
        vat_status="pending" if totals.vat_pending else "resolved",
        valid_until=summary.valid_until,
        demo=summary.is_demo,
        has_issuer=summary.has_issuer,
        missing=missing_out(summary.missing),
    )


def _version_summary(quote: Quote, version: QuoteVersion) -> QuoteVersionSummaryOut:
    totals = quote_totals(version)
    return QuoteVersionSummaryOut(
        version=version.version,
        state=_state(quote, version),
        created_at=version.created_at,
        sent_at=version.sent_at,
        valid_until=version.valid_until,
        base=str(totals.base.amount),
        total=_money(totals.total),
    )


def summary_out(item: QuoteListItem) -> QuoteSummaryOut:
    quote = item.quote
    version = quote.current_version
    totals = quote_totals(version)
    return QuoteSummaryOut(
        id=quote.id,
        number=str(quote.number),
        status=quote.status.value,
        customer=QuoteCustomerOut(id=quote.customer_id, name=item.customer_name),
        subject=version.subject,
        version=version.version,
        created_at=quote.created_at,
        sent_at=version.sent_at,
        valid_until=version.valid_until,
        base=str(totals.base.amount),
        total=_money(totals.total),
        vat_status="pending" if totals.vat_pending else "resolved",
        unpriced_lines=totals.unpriced_lines,
        has_unsent_version=quote.has_unsent_version,
        lock_version=quote.lock_version,
    )


def counts_out(counts: Mapping[QuoteStatus, int]) -> QuoteCountsOut:
    return QuoteCountsOut(**{status.value: counts.get(status, 0) for status in QuoteStatus})


def catalog_item_out(item: CatalogItem) -> CatalogItemOut:
    return CatalogItemOut(
        id=item.id,
        concept=item.concept,
        unit=item.unit,
        reference_price=_money(item.reference_price),
        is_material=item.is_material,
        origin=item.origin.value,
        status="active" if item.is_active else "archived",
        archived_at=item.archived_at,
        created_at=item.created_at,
    )


def customer_summary_out(customer: Customer) -> CustomerSummaryOut:
    return CustomerSummaryOut(
        id=customer.id,
        name=customer.name,
        has_tax_id=customer.tax_id is not None,
        has_address=customer.address is not None,
    )


def _usual_value_out(price: UsualPrice | None) -> UsualPriceValueOut | None:
    if price is None:
        return None
    return UsualPriceValueOut(
        median=str(price.median.amount),
        min=str(price.minimum.amount),
        max=str(price.maximum.amount),
        sample_count=price.sample_count,
        excluded_count=price.excluded_count,
        reliable=price.is_reliable,
    )


def price_proposal_out(result: LinePriceProposal) -> PriceProposalOut:
    proposal = result.proposal
    return PriceProposalOut(
        unit_price=_money(proposal.unit_price),
        price_source=source_out(proposal.source, {}),
        usual=_usual_value_out(proposal.usual),
        considered_samples=proposal.considered_samples,
        needs_more_samples=proposal.needs_more_samples,
        unit_mismatch=[
            "catalog" if kind is PriceSourceKind.CATALOG else "similar_quote"
            for kind in proposal.unit_mismatch
        ],
    )


def catalog_suggestion_out(suggestion: CatalogSuggestion) -> CatalogSuggestionOut:
    usual = suggestion.usual
    return CatalogSuggestionOut(
        concept=suggestion.concept,
        unit=suggestion.unit,
        reference_price=str(usual.median.amount),
        sample_count=usual.sample_count,
        min=str(usual.minimum.amount),
        max=str(usual.maximum.amount),
        excluded_count=usual.excluded_count,
    )


def usual_price_out(result: UsualPriceResult) -> UsualPriceOut:
    return UsualPriceOut(
        price=_usual_value_out(result.price),
        samples=[
            UsualPriceSampleOut(
                source_kind=sample.ref.kind.value,
                source_id=sample.ref.id,
                number=sample.ref.number,
                issue_date=sample.ref.issue_date,
                description=sample.description,
                unit_price=str(sample.unit_price.amount),
                quantity=None if sample.quantity is None else decimal_text(sample.quantity.value),
                unit=sample.unit,
                outlier=sample.outlier,
            )
            for sample in result.samples
        ],
        samples_truncated=result.samples_truncated,
        capped=result.capped,
    )


# ---------------------------------------------------------------- entrada


def money_in(text: str | None) -> Money | None:
    return None if text is None else Money(_decimal(text))


def _decimal(text: str) -> Decimal:
    try:
        return Decimal(text)
    except ArithmeticError as error:  # pragma: no cover - el patrón del esquema lo impide
        raise InvalidAmountError("No es un número decimal.") from error


def content_in(data: QuoteContentIn) -> QuoteDraftInput:
    return QuoteDraftInput(
        subject=data.subject,
        conditions=data.conditions,
        validity_days=data.validity_days,
        recipient_type=None if data.recipient_type is None else RecipientType(data.recipient_type),
        dwelling_over_two_years=data.dwelling_over_two_years,
        lines=tuple(
            QuoteLineInput(
                id=None if line.id is None else QuoteLineId(line.id),
                description=line.description,
                quantity=Quantity(_decimal(line.quantity)),
                unit=line.unit,
                unit_price=money_in(line.unit_price),
                discount=None
                if line.discount_pct is None
                else Percentage(_decimal(line.discount_pct)),
                is_material=line.is_material,
                outside_works=line.outside_works,
                catalog_item_id=None
                if line.catalog_item_id is None
                else CatalogItemId(line.catalog_item_id),
                use_proposal=line.use_proposal,
            )
            for line in data.lines
        ),
    )


# ---------------------------------------------------------------- cursor


def cursor_text(cursor: QuoteCursor) -> str:
    raw = f"{cursor.created_at.isoformat()}{_CURSOR_SEPARATOR}{cursor.id}"
    return base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii").rstrip("=")


def cursor_in(text: str) -> QuoteCursor:
    try:
        padded = text + "=" * (-len(text) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
        created_at, quote_id = raw.split(_CURSOR_SEPARATOR)
        at = datetime.fromisoformat(created_at)
        cursor = QuoteCursor(at, QuoteId(UUID(quote_id)))
    except (ValueError, UnicodeError, binascii.Error) as error:
        raise InvalidCursorError("El cursor no es válido.") from error
    if at.tzinfo is None:
        raise InvalidCursorError("El cursor no es válido.")
    return cursor
