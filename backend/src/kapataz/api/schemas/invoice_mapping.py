"""Conversión entre las facturas y los esquemas de la API. Solo traduce formas."""

import base64
import binascii
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from kapataz.api.schemas.document_mapping import InvalidCursorError
from kapataz.api.schemas.documents import decimal_text
from kapataz.api.schemas.invoices import (
    BalanceOut,
    ClaimOut,
    CorrectableLineOut,
    CorrectAmountIn,
    CorrectDataIn,
    CorrectedInvoiceOut,
    CorrectionCauseOut,
    CorrectionIn,
    CorrectionOptionsOut,
    CorrectionOut,
    CorrectionProposalOut,
    CorrectiveClassValue,
    CorrectVatIn,
    FinalPhaseOut,
    InvoiceBookOut,
    InvoiceCountsOut,
    InvoiceCustomerOut,
    InvoiceDraftIn,
    InvoiceEventOut,
    InvoiceGuaranteeOut,
    InvoiceHistoryOut,
    InvoiceLineIn,
    InvoiceLineOut,
    InvoiceOut,
    InvoicePageOut,
    InvoicePartyOut,
    InvoiceQuoteOut,
    InvoiceReferenceOut,
    InvoiceSummaryOut,
    InvoiceTaxRowOut,
    InvoiceTotalsOut,
    InvoiceWarningValue,
    IssueSummaryOut,
    MissingIssueFieldValue,
    MovementIn,
    MovementOut,
    OverdueOut,
    PendingExcessOut,
    QuoteAdvanceIn,
    QuoteBillingInvoiceOut,
    QuoteBillingOut,
    QuoteInvoiceIn,
    QuoteLineBillingOut,
    QuotePhaseOut,
    QuoteProgressIn,
    RectifiedInvoiceOut,
    RelatedInvoiceOut,
    RemovedWorkOut,
    SettlementOut,
)
from kapataz.api.schemas.professional import SeriesClashOut
from kapataz.api.schemas.quote_mapping import money_in
from kapataz.application.ports.invoice_book import InvoiceBook
from kapataz.application.ports.receivables import (
    InvoiceCursor,
    InvoiceListItem,
    InvoiceReference,
    OverdueSummary,
)
from kapataz.application.use_cases.invoices.common import InvoiceView
from kapataz.application.use_cases.invoices.corrections import CorrectionOptions
from kapataz.application.use_cases.invoices.create_invoice_drafts import PhaseRequest
from kapataz.application.use_cases.invoices.get_claim import Claim
from kapataz.application.use_cases.invoices.invoice_history import InvoiceHistoryEntry
from kapataz.application.use_cases.invoices.issue_summary import IssueSummary
from kapataz.application.use_cases.invoices.list_invoices import InvoicePage
from kapataz.application.use_cases.invoices.movements import MovementInput
from kapataz.application.use_cases.invoices.quote_billing import PhaseOption, QuoteBillingView
from kapataz.application.use_cases.invoices.update_invoice_draft import (
    InvoiceDraftInput,
    InvoiceLineInput,
)
from kapataz.domain.billing.balance import InvoiceBalance, substitutions
from kapataz.domain.billing.codes import BillingPhase, InvoiceStatus, InvoiceType, RecipientType
from kapataz.domain.billing.correction import (
    CORRECTION_RULES,
    CorrectionCause,
    CorrectionRequest,
    CorrectLine,
    CorrectVat,
)
from kapataz.domain.billing.ids import InvoiceId, QuoteLineId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Guarantee, Invoice
from kapataz.domain.billing.invoice_vat import InvoiceWarning
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.party import Party
from kapataz.domain.billing.payment import (
    PaymentKind,
    PaymentMethod,
    warns_payment_on_reduced_works,
)
from kapataz.domain.billing.phases import (
    CorrectionProposal,
    ExtraVat,
    FinalPhasePlan,
    OverbillingPlan,
    PendingExcess,
)
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.quote_billing import QuoteLineProgress
from kapataz.domain.customers.model import CustomerId

# ---------------------------------------------------------------- salida


def invoice_out(view: InvoiceView) -> InvoiceOut:
    invoice = view.invoice
    guarantee = invoice.guarantee
    return InvoiceOut(
        id=invoice.id,
        kind="corrective" if isinstance(invoice, CorrectiveInvoice) else "invoice",
        status=invoice.status.value,
        phase=None if invoice.phase_type is None else invoice.phase_type.value,
        number=None if invoice.number is None else str(invoice.number),
        issue_date=invoice.issue_date,
        issued_at=invoice.issued_at,
        customer=InvoiceCustomerOut(id=invoice.customer_id, name=view.customer_name),
        quote=(
            None
            if view.quote is None
            else InvoiceQuoteOut(id=view.quote.id, number=str(view.quote.number))
        ),
        description=invoice.description,
        gross_amount=_money(invoice.gross_amount),
        lines=[_line_out(line, position) for position, line in enumerate(invoice.lines, start=1)],
        recipient_type=None if view.recipient_type is None else view.recipient_type.value,
        dwelling_over_two_years=view.dwelling_over_two_years,
        reverse_charge=invoice.treatment.is_reverse_charge,
        withholding_pct=_percent(invoice.withholding_rate),
        last_withholding_pct=_percent(view.last_withholding),
        guarantee=(
            None
            if guarantee is None
            else InvoiceGuaranteeOut(
                rate_pct=decimal_text(guarantee.rate.value), due_date=guarantee.due_date
            )
        ),
        operation_date=invoice.operation_date,
        due_date=invoice.due_date,
        issuer=_party_out(invoice.issuer),
        recipient=_party_out(invoice.recipient),
        totals=_totals_out(view),
        warnings=_warnings(view.warnings),
        pending_excess=_excess_out(view.excess),
        final=_final_out(view.final),
        correction=_correction_info(invoice),
        settlement=_settlement_out(view),
        missing=missing_out(view.missing),
        created_at=invoice.created_at,
        lock_version=invoice.lock_version,
    )


def issue_summary_out(summary: IssueSummary) -> IssueSummaryOut:
    draft = summary.draft
    clash = summary.clash
    return IssueSummaryOut(
        lock_version=draft.lock_version,
        number=str(summary.number),
        issue_date=summary.issue_date,
        due_date=draft.due_date,
        customer_name=summary.view.customer_name,
        description=draft.description,
        issuer=_party_out(summary.issuer),
        recipient=_party_out(summary.recipient),
        totals=_totals_out(summary.view),
        warnings=_warnings(summary.view.warnings),
        pending_excess=_excess_out(summary.view.excess),
        extra_vat=_extra_vat(() if summary.view.final is None else summary.view.final.extra_vat),
        missing=missing_out(summary.view.missing),
        series_clash=(
            None
            if clash is None
            else SeriesClashOut(
                example=clash.example,
                proposed_series=None if clash.proposed is None else str(clash.proposed),
            )
        ),
        demo=summary.is_demo,
        balance_after=(
            None
            if summary.balance_after is None
            else _balance_out(summary.balance_after, summary.issue_date)
        ),
    )


def quote_billing_out(view: QuoteBillingView) -> QuoteBillingOut:
    quote, summary, decision = view.quote, view.summary, view.decision
    return QuoteBillingOut(
        quote_id=quote.id,
        number=str(quote.number),
        status=quote.status.value,
        quoted=str(summary.quoted_base.amount),
        invoiced=str(summary.invoiced_base.amount),
        pending=str(summary.pending.amount),
        difference=str(summary.difference.amount),
        works_rate=None if decision is None else decimal_text(decision.rate.percent),
        extra_vat=str(view.extra_vat.amount),
        invoices=[_billed_invoice_out(invoice) for invoice in view.invoices],
        phases=[_phase_out(option) for option in view.phases],
        lines=[_line_billing_out(progress) for progress in view.lines],
    )


def _billed_invoice_out(invoice: Invoice) -> QuoteBillingInvoiceOut:
    return QuoteBillingInvoiceOut(
        id=invoice.id,
        kind="corrective" if isinstance(invoice, CorrectiveInvoice) else "invoice",
        status=invoice.status.value,
        phase=None if invoice.phase_type is None else invoice.phase_type.value,
        number=None if invoice.number is None else str(invoice.number),
        issue_date=invoice.issue_date,
        base=str(invoice.totals.base.amount),
        total=str(invoice.totals.total_amount.amount),
    )


def _phase_out(option: PhaseOption) -> QuotePhaseOut:
    return QuotePhaseOut(
        phase=option.phase.value,
        available=option.obstacle is None,
        # El código lo fija el dominio; pydantic rechaza uno fuera del contrato.
        reason=option.obstacle,  # type: ignore[arg-type]
        separate_outside=option.separate_outside,
    )


def _line_billing_out(progress: QuoteLineProgress) -> QuoteLineBillingOut:
    line = progress.line
    return QuoteLineBillingOut(
        quote_line_id=line.id,
        description=line.description,
        unit=line.unit,
        unit_price=_money(line.unit_price),
        quantity=decimal_text(line.quantity.value),
        certified=decimal_text(progress.certified),
        remaining=decimal_text(progress.remaining),
    )


def _final_out(plan: FinalPhasePlan | OverbillingPlan | None) -> FinalPhaseOut | None:
    if plan is None:
        return None
    proposals: tuple[CorrectionProposal, ...] = ()
    if isinstance(plan, OverbillingPlan):
        proposals = plan.proposals
    return FinalPhaseOut(
        outcome=(
            "overbilled"
            if isinstance(plan, OverbillingPlan)
            else "settled"
            if plan.base.is_zero()
            else "invoice"
        ),
        service_base=str(plan.service_base.amount),
        prior_base=str(plan.prior_base.amount),
        extra_vat=_extra_vat(plan.extra_vat),
        corrections=[_correction_out(proposal) for proposal in proposals],
        # Los mismos en todas las propuestas: son los de la obra.
        removed_works=[
            RemovedWorkOut(
                quote_line_id=work.quote_line_id,
                description=work.description,
                quoted_base=str(work.quoted_base.amount),
                realized_base=str(work.realized_base.amount),
            )
            for proposal in proposals[:1]
            for work in proposal.removed_works
        ],
    )


def _correction_out(proposal: CorrectionProposal) -> CorrectionProposalOut:
    breakdown = proposal.breakdown
    rate = proposal.treatment.rate
    return CorrectionProposalOut(
        rate=None if rate is None else decimal_text(rate.percent),
        base=str(breakdown.base.amount),
        tax=str(breakdown.tax.amount),
        invoices=[
            CorrectedInvoiceOut(
                invoice_id=item.rectified.invoice_id,
                number=str(item.rectified.number),
                base=str(item.base.amount),
            )
            for item in proposal.items
        ],
    )


def _extra_vat(items: Sequence[ExtraVat]) -> str:
    return str(sum_money(item.difference for item in items).amount)


def _excess_out(excess: PendingExcess | None) -> PendingExcessOut | None:
    if excess is None:
        return None
    return PendingExcessOut(pending=str(excess.pending.amount), excess=str(excess.excess.amount))


def _warnings(warnings: Sequence[InvoiceWarning]) -> list[InvoiceWarningValue]:
    return [warning.value for warning in warnings]


def _money(value: Money | None) -> str | None:
    return None if value is None else str(value.amount)


def missing_out(missing: tuple[str, ...]) -> list[MissingIssueFieldValue]:
    # Los códigos los fija el dominio; pydantic rechaza uno que no esté en el contrato.
    return list(missing)  # type: ignore[arg-type]


def _line_out(line: LineItem, position: int) -> InvoiceLineOut:
    return InvoiceLineOut(
        position=position,
        description=line.description,
        quantity=decimal_text(line.quantity.value),
        unit=line.unit,
        unit_price=str(line.unit_price.amount),
        discount_pct=_percent(line.discount),
        is_material=line.is_material,
        outside_works=line.outside_works,
        amount=str(line.base.amount),
        origin=None if line.origin is None else line.origin.value,
        quote_line_id=line.quote_line_id,
        prior_invoice_id=line.prior_invoice_id,
    )


def _totals_out(view: InvoiceView) -> InvoiceTotalsOut:
    totals = view.invoice.totals
    decision = view.decision
    pending = view.vat_pending
    rate = view.invoice.treatment.rate
    return InvoiceTotalsOut(
        base=str(totals.base.amount),
        vat_status="pending" if pending else "resolved",
        vat_pending_reason=(
            None if not pending else "recipient" if view.recipient_type is None else "dwelling"
        ),
        works_rate=None if decision is None else decimal_text(decision.rate.percent),
        rate_reasons=[] if decision is None else [reason.value for reason in decision.reasons],
        breakdown=(
            []
            if pending
            else [
                InvoiceTaxRowOut(
                    rate=None if rate is None else decimal_text(rate.percent),
                    base=str(totals.base.amount),
                    amount=str(totals.tax.amount),
                )
            ]
        ),
        tax=_unless(pending, totals.tax),
        total=_unless(pending, totals.total_amount),
        withholding=str(totals.withholding.amount),
        guarantee=str(totals.guarantee.amount),
        amount_due=_unless(pending, totals.amount_due),
    )


def _unless(pending: bool, value: Money) -> str | None:  # noqa: FBT001
    """Con el IVA pendiente, el importe no se enseña: aún puede cambiar."""
    return None if pending else str(value.amount)


def _party_out(party: Party | None) -> InvoicePartyOut | None:
    if party is None:
        return None
    return InvoicePartyOut(name=party.name, tax_id=str(party.tax_id), address=party.address)


def _percent(value: Percentage | None) -> str | None:
    return None if value is None else decimal_text(value.value)


def _correction_info(invoice: Invoice) -> CorrectionOut | None:
    if not isinstance(invoice, CorrectiveInvoice):
        return None
    return CorrectionOut(
        type=invoice.correction_type.value,
        invoice_class=corrective_class(invoice.invoice_type),
        reason=invoice.reason,
        rectified=[
            RectifiedInvoiceOut(
                invoice_id=item.invoice_id,
                number=str(item.number),
                issue_date=item.issue_date,
                base=_money(item.rectified_base),
                tax=_money(item.rectified_tax),
            )
            for item in invoice.rectified
        ],
    )


def corrective_class(invoice_type: InvoiceType) -> CorrectiveClassValue:
    # El dominio solo admite R1 a R4 en una rectificativa; pydantic lo comprueba.
    return invoice_type.value  # type: ignore[return-value]


def _balance_out(balance: InvoiceBalance, today: date) -> BalanceOut:
    pending = Money.zero() if balance.pending.is_negative() else balance.pending
    return BalanceOut(
        status=balance.status.value,
        collectible=str(balance.collectible.amount),
        paid=str(balance.paid.amount),
        pending=str(pending.amount),
        refundable=str(balance.refundable.amount),
        due_now=str(balance.due_now.amount),
        overdue=str(balance.overdue.amount),
        days_overdue=balance.days_overdue(today),
        next_due=balance.next_due,
    )


def _settlement_out(view: InvoiceView) -> SettlementOut | None:
    settlement = view.settlement
    if settlement is None:
        return None
    by_id = {invoice.id: invoice for invoice in settlement.group}
    substitute = substitutions(settlement.group).get(view.invoice.id)
    return SettlementOut(
        balance=_balance_out(settlement.balance, settlement.today),
        movements=[
            MovementOut(
                id=movement.id,
                kind=movement.kind.value,
                amount=str(movement.amount.amount),
                paid_at=movement.paid_at,
                method=movement.method.value,
                invoice=_reference_out(by_id[movement.invoice_id]),
                voided_at=movement.voided_at,
            )
            for movement in settlement.movements
        ],
        shared_with=[
            _related_out(invoice) for invoice in settlement.group if invoice.id != view.invoice.id
        ],
        substituted_by=None if substitute is None else _reference_out(by_id[substitute]),
        warn_methods=[
            method.value
            for method in PaymentMethod
            if warns_payment_on_reduced_works(view.invoice.treatment, method)
        ],
    )


def _reference_out(invoice: Invoice) -> InvoiceReferenceOut:
    return InvoiceReferenceOut(id=invoice.id, number=str(invoice.number))


def _related_out(invoice: Invoice) -> RelatedInvoiceOut:
    if invoice.issue_date is None:  # pragma: no cover - el saldo solo junta emitidas
        msg = "Una emitida tiene fecha."
        raise RuntimeError(msg)
    corrective = invoice if isinstance(invoice, CorrectiveInvoice) else None
    return RelatedInvoiceOut(
        id=invoice.id,
        number=str(invoice.number),
        kind="invoice" if corrective is None else "corrective",
        correction_type=None if corrective is None else corrective.correction_type.value,
        issue_date=invoice.issue_date,
        total=str(invoice.totals.total_amount.amount),
    )


def invoice_page_out(page: InvoicePage) -> InvoicePageOut:
    return InvoicePageOut(
        items=[_summary_out(item, page.today) for item in page.items],
        next_cursor=None if page.next_cursor is None else cursor_text(page.next_cursor),
        counts=InvoiceCountsOut(**{wanted.value: n for wanted, n in page.counts.items()}),
    )


def _summary_out(item: InvoiceListItem, today: date) -> InvoiceSummaryOut:
    balance = item.balance if item.carries_balance else None
    return InvoiceSummaryOut(
        id=item.id,
        kind="corrective" if item.is_corrective else "invoice",
        status=item.status.value,
        phase=None if item.phase is None else item.phase.value,
        number=None if item.number is None else str(item.number),
        customer=InvoiceCustomerOut(id=item.customer_id, name=item.customer_name),
        description=item.description,
        issue_date=item.issue_date,
        due_date=item.due_date,
        total=_money(item.total),
        balance=None if balance is None else _balance_out(balance, today),
        balance_with=_listed_reference(item.balance_of),
        substituted_by=_listed_reference(item.substituted_by),
        rectified=item.rectified,
    )


def _listed_reference(reference: InvoiceReference | None) -> InvoiceReferenceOut | None:
    if reference is None:
        return None
    return InvoiceReferenceOut(id=reference.id, number=str(reference.number))


def overdue_out(summary: OverdueSummary) -> OverdueOut:
    return OverdueOut(count=summary.count, amount=str(summary.amount.amount))


def claim_out(claim: Claim) -> ClaimOut:
    return ClaimOut(
        text=claim.text,
        overdue=str(claim.overdue.amount),
        due_date=claim.due_date,
        has_iban=claim.has_iban,
    )


def invoice_history_out(entries: tuple[InvoiceHistoryEntry, ...]) -> InvoiceHistoryOut:
    return InvoiceHistoryOut(items=[_event_out(entry) for entry in entries])


def _event_out(entry: InvoiceHistoryEntry) -> InvoiceEventOut:
    # Los valores salen de enumeraciones cerradas del dominio; pydantic los
    # comprueba contra los ``Literal`` del contrato.
    event, details = entry.event, entry.event.details
    return InvoiceEventOut.model_validate(
        {
            "occurred_at": event.occurred_at,
            "actor": event.actor.value,
            "event_type": event.event_type.value,
            "invoice": _listed_reference(entry.other),
            "phase": details.get("phase_type"),
            "correction_type": details.get("correction_type"),
            "method": details.get("method"),
        }
    )


def correction_options_out(options: CorrectionOptions) -> CorrectionOptionsOut:
    return CorrectionOptionsOut(
        draft_id=options.draft_id,
        causes=[
            CorrectionCauseOut(
                cause=cause.value,
                available=obstacle is None,
                # El código lo fija el dominio; pydantic rechaza uno fuera del contrato.
                reason=obstacle,  # type: ignore[arg-type]
                correction_type=CORRECTION_RULES[cause].correction_type.value,
                invoice_class=corrective_class(CORRECTION_RULES[cause].invoice_type),
            )
            for cause, obstacle in options.obstacles.items()
        ],
        lines=[
            _correctable_line(position, options.invoice.lines[position - 1], invoiced)
            for position, invoiced in options.lines.items()
        ],
        gross_amount=_money(options.gross),
    )


def _correctable_line(position: int, line: LineItem, invoiced: Money) -> CorrectableLineOut:
    return CorrectableLineOut(
        position=position,
        description=line.description,
        quantity=decimal_text(line.quantity.value),
        unit=line.unit,
        unit_price=str(line.unit_price.amount),
        discount_pct=_percent(line.discount),
        is_material=line.is_material,
        outside_works=line.outside_works,
        invoiced=str(invoiced.amount),
    )


# ---------------------------------------------------------------- entrada


def movement_in(data: MovementIn) -> MovementInput:
    return MovementInput(
        kind=PaymentKind(data.kind),
        amount=Money(Decimal(data.amount)),
        paid_at=data.paid_at,
        method=PaymentMethod(data.method),
    )


def correction_in(data: CorrectionIn) -> CorrectionRequest:
    cause = CorrectionCause(data.cause)
    reason = typed(data.reason)
    if isinstance(data, CorrectDataIn):
        return CorrectionRequest(
            cause=cause,
            reason=reason,
            description=typed(data.description),
            line_texts={line.position: line.description.strip() for line in data.lines},
        )
    if isinstance(data, CorrectAmountIn):
        return CorrectionRequest(
            cause=cause,
            reason=reason,
            lines=tuple(
                CorrectLine(
                    position=line.position,
                    quantity=None if line.quantity is None else Quantity(Decimal(line.quantity)),
                    unit_price=Money(Decimal(line.unit_price)),
                    discount=_percent_in(line.discount_pct),
                )
                for line in data.lines
            ),
            gross_amount=money_in(data.gross_amount),
        )
    if isinstance(data, CorrectVatIn):
        return CorrectionRequest(
            cause=cause,
            reason=reason,
            vat=CorrectVat(
                recipient_type=RecipientType(data.recipient_type),
                dwelling_over_two_years=data.dwelling_over_two_years,
                reverse_charge=data.reverse_charge,
                lines={
                    line.position: (line.is_material, line.outside_works) for line in data.lines
                },
            ),
        )
    return CorrectionRequest(cause=cause, reason=reason)


_CURSOR_SEPARATOR = "|"


def cursor_text(cursor: InvoiceCursor) -> str:
    raw = _CURSOR_SEPARATOR.join((cursor.status.value, cursor.at.isoformat(), str(cursor.id)))
    return base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii").rstrip("=")


def cursor_in(text: str) -> InvoiceCursor:
    try:
        padded = text + "=" * (-len(text) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
        status, at_text, invoice_id = raw.split(_CURSOR_SEPARATOR)
        at = datetime.fromisoformat(at_text)
        cursor = InvoiceCursor(InvoiceStatus(status), at, InvoiceId(UUID(invoice_id)))
    except (ValueError, UnicodeError, binascii.Error) as error:
        raise InvalidCursorError("El cursor no es válido.") from error
    if at.tzinfo is None:
        raise InvalidCursorError("El cursor no es válido.")
    return cursor


def phase_in(data: QuoteInvoiceIn) -> PhaseRequest:
    return PhaseRequest(
        phase=BillingPhase(data.phase),
        reverse_charge=data.reverse_charge,
        gross_amount=money_in(data.gross_amount) if isinstance(data, QuoteAdvanceIn) else None,
        done=(
            {
                QuoteLineId(line.quote_line_id): Quantity(Decimal(line.quantity))
                for line in data.lines
            }
            if isinstance(data, QuoteProgressIn)
            else {}
        ),
    )


def draft_in(data: InvoiceDraftIn) -> InvoiceDraftInput:
    guarantee = data.guarantee
    return InvoiceDraftInput(
        customer_id=CustomerId(data.customer_id),
        description=typed(data.description),
        lines=tuple(_line_in(line) for line in data.lines),
        recipient_type=None if data.recipient_type is None else RecipientType(data.recipient_type),
        dwelling_over_two_years=data.dwelling_over_two_years,
        reverse_charge=data.reverse_charge,
        withholding_rate=_percent_in(data.withholding_pct),
        guarantee=(
            None
            if guarantee is None
            else Guarantee(
                rate=Percentage(Decimal(guarantee.rate_pct)), due_date=guarantee.due_date
            )
        ),
        operation_date=data.operation_date,
        due_date=data.due_date,
        gross_amount=money_in(data.gross_amount),
    )


def typed(text: str | None) -> str | None:
    """Un campo en blanco es un dato que no se ha dado."""
    return None if text is None else text.strip() or None


def _line_in(line: InvoiceLineIn) -> InvoiceLineInput:
    price = money_in(line.unit_price)
    return InvoiceLineInput(
        description=line.description.strip(),
        quantity=Quantity(Decimal(line.quantity)),
        unit=typed(line.unit),
        unit_price=Money.zero() if price is None else price,
        discount=_percent_in(line.discount_pct),
        is_material=line.is_material,
        outside_works=line.outside_works,
        quote_line_id=None if line.quote_line_id is None else QuoteLineId(line.quote_line_id),
    )


def _percent_in(text: str | None) -> Percentage | None:
    return None if text is None else Percentage(Decimal(text))


def invoice_book_out(book: InvoiceBook) -> InvoiceBookOut:
    return InvoiceBookOut(
        start=book.period.start,
        end=book.period.end,
        count=len(book.entries),
        base=str(book.totals.base),
        tax=str(book.totals.tax),
        total=str(book.totals.total),
        demo=book.is_demo,
    )
