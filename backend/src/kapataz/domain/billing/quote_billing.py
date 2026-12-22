"""Qué se puede facturar de un presupuesto y en qué estado queda (RF-FA-10, RF-PR-04, ADR-033).

- **Qué fases se pueden preparar** (``phase_obstacle``) y con qué líneas.
- **La fase final** (``final_lines``, ``final_plan``): los trabajos realizados
  menos lo ya facturado, citando cada factura. Las restas las pone siempre el
  dominio.
- **Lo facturado** (``billing_state``) frente a lo presupuestado.
- **El estado del presupuesto**: ``billed`` y ``close_billing``.

La obra y lo que solo se vende (``outside_works``) se siguen por separado: lo
segundo nunca entra en una fase (RN-F-13). Las rectificativas no son una fase,
pero ajustan lo facturado (RN-F-11).
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from kapataz.domain.billing.codes import BillingPhase, CorrectionType, LineOrigin
from kapataz.domain.billing.errors import PhaseNotAvailableError
from kapataz.domain.billing.ids import InvoiceId, QuoteLineId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice
from kapataz.domain.billing.line_item import LineItem, RectifiedLine
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.net_phases import net_prior_phases
from kapataz.domain.billing.phases import (
    FinalPhasePlan,
    OverbillingPlan,
    PendingExcess,
    QuoteBillingSummary,
    billing_summary,
    check_against_pending,
    deduction_lines,
    plan_final_phase,
)
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import Quote, QuoteLine, QuoteStatus, QuoteVersion

# Fases que dan la obra por terminada.
_CLOSING_PHASES = frozenset({BillingPhase.FULL, BillingPhase.FINAL})


# ------------------------------------------------------------ qué se puede preparar


def phase_obstacle(quote: Quote, invoices: Collection[Invoice], phase: BillingPhase) -> str | None:
    """Por qué no se puede preparar esa fase ahora, o None si se puede.

    ``invoices`` son las facturas, las rectificativas y los borradores que
    salen del presupuesto. Los códigos son los de ``PhaseNotAvailableError``.
    """
    if quote.status is QuoteStatus.INVOICED:
        return PhaseNotAvailableError.QUOTE_INVOICED
    if not quote.is_billable:
        return PhaseNotAvailableError.QUOTE_NOT_ACCEPTED
    if phase is BillingPhase.FULL:
        return None if _full_lines(quote, invoices) else _taken(_phases(invoices))
    if all(line.outside_works for line in quote.current_version.lines):
        return PhaseNotAvailableError.NO_WORKS
    return _works_obstacle(invoices, phase)


def _works_obstacle(invoices: Collection[Invoice], phase: BillingPhase) -> str | None:
    """Lo que impide un anticipo, una certificación o la final de una obra aceptada."""
    works = [invoice for invoice in _phases(invoices) if _covers_works(invoice)]
    closing = [invoice for invoice in works if invoice.phase_type in _CLOSING_PHASES]
    if closing:
        return _taken(closing)
    if phase is not BillingPhase.FINAL:
        return None
    if not works:
        return PhaseNotAvailableError.NO_PRIOR_PHASES
    # La final cita cada factura que resta: todas tienen que tener número.
    corrections = [invoice for invoice in invoices if isinstance(invoice, CorrectiveInvoice)]
    if any(not invoice.is_issued for invoice in (*works, *corrections)):
        return PhaseNotAvailableError.PHASE_NOT_ISSUED
    return None


def require_phase(quote: Quote, invoices: Collection[Invoice], phase: BillingPhase) -> None:
    obstacle = phase_obstacle(quote, invoices, phase)
    if obstacle is not None:
        raise PhaseNotAvailableError(obstacle)


def full_invoice_lines(quote: Quote, invoices: Collection[Invoice]) -> tuple[LineItem, ...]:
    """Las líneas de la factura completa del presupuesto, sin las ya facturadas.

    Con la obra ya facturada y lo demás sin facturar, devuelve solo lo demás.
    """
    require_phase(quote, invoices, BillingPhase.FULL)
    return _full_lines(quote, invoices)


def progress_lines(
    version: QuoteVersion, done: Mapping[QuoteLineId, Quantity]
) -> tuple[LineItem, ...]:
    """Las líneas de una certificación: lo hecho ahora de cada línea del presupuesto."""
    return tuple(
        replace(line.to_invoice_line(), quantity=done[line.id])
        for line in version.lines
        if line.id in done
    )


def realized_lines(quote: Quote, invoices: Collection[Invoice]) -> tuple[LineItem, ...]:
    """Punto de partida de la fase final: toda la obra y los adicionales certificados.

    De una línea certificada de más se parte de lo certificado, para no dejar
    fuera trabajo ya facturado.
    """
    certified = certified_quantities(invoices)
    planned = tuple(
        replace(
            line.to_invoice_line(),
            quantity=Quantity(max(line.quantity.value, certified.get(line.id, Decimal(0)))),
        )
        for line in quote.current_version.lines
        if not line.outside_works
    )
    extra = tuple(line for invoice in _certifications(invoices) for line in invoice.additional_work)
    return planned + extra


def outside_is_pending(quote: Quote, invoices: Collection[Invoice]) -> bool:
    """Queda sin facturar lo que solo se vende: su borrador se prepara con la fase final."""
    return any(line.outside_works for line in quote.current_version.lines) and not any(
        _covers_outside(invoice) for invoice in _phases(invoices)
    )


# ------------------------------------------------------------------ fase final


def final_lines(
    realized: Sequence[LineItem], invoices: Collection[Invoice]
) -> tuple[LineItem, ...]:
    """Las líneas de la final: los trabajos realizados y una resta por cada fase."""
    return (*realized, *deduction_lines(net_prior_phases(invoices)))


def final_plan(
    draft: Invoice, version: QuoteVersion, invoices: Collection[Invoice]
) -> FinalPhasePlan | OverbillingPlan:
    """Qué sale de una fase final: la factura o, si se ha facturado de más, la rectificativa."""
    return plan_final_phase(
        realized_lines=_without_deductions(draft.lines),
        prior_phases=net_prior_phases(invoices),
        treatment=draft.treatment,
        quote_lines=version.lines,
    )


def require_issuable_final(draft: Invoice, invoices: Collection[Invoice]) -> None:
    """Una final se emite si queda algo por facturar y resta lo facturado hoy (RN-F-12)."""
    _require_current_deductions(draft, invoices)
    base = draft.totals.base
    if base.is_negative():
        raise PhaseNotAvailableError(PhaseNotAvailableError.OVERBILLED)
    if base.is_zero():
        raise PhaseNotAvailableError(PhaseNotAvailableError.NOTHING_TO_INVOICE)


def close_billing(quote: Quote, final_draft: Invoice, invoices: Collection[Invoice]) -> Quote:
    """Da la obra por facturada cuando lo hecho es justo lo facturado (E3, ``docs/08`` §8.3).

    ``final_draft`` dice qué se ha hecho: su base es cero. No se emite: una
    factura de 0,00 € no dice nada.
    """
    if quote.status is QuoteStatus.INVOICED:
        raise PhaseNotAvailableError(PhaseNotAvailableError.QUOTE_INVOICED)
    _require_current_deductions(final_draft, invoices)
    base = final_draft.totals.base
    if base.is_negative():
        raise PhaseNotAvailableError(PhaseNotAvailableError.OVERBILLED)
    if not base.is_zero():
        raise PhaseNotAvailableError(PhaseNotAvailableError.STILL_TO_INVOICE)
    if any(not invoice.is_issued and invoice.id != final_draft.id for invoice in invoices):
        raise PhaseNotAvailableError(PhaseNotAvailableError.PHASE_NOT_ISSUED)
    return quote.mark_invoiced()


def _require_current_deductions(draft: Invoice, invoices: Collection[Invoice]) -> None:
    """Las restas del borrador siguen siendo lo facturado: una rectificativa las cambia."""
    current = deduction_lines(net_prior_phases(invoices))
    if tuple(line for line in draft.lines if line.origin is LineOrigin.PRIOR_INVOICE) != current:
        raise PhaseNotAvailableError(PhaseNotAvailableError.PRIOR_INVOICES_CHANGED)


def _without_deductions(lines: Iterable[LineItem]) -> tuple[LineItem, ...]:
    return tuple(line for line in lines if line.origin is not LineOrigin.PRIOR_INVOICE)


# ------------------------------------------------------------------ lo facturado


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteLineProgress:
    """Lo certificado de una línea del presupuesto, con los borradores (RN-F-11)."""

    line: QuoteLine
    certified: Decimal

    @property
    def remaining(self) -> Decimal:
        return max(self.line.quantity.value - self.certified, Decimal(0))


def line_progress(
    version: QuoteVersion, invoices: Collection[Invoice]
) -> tuple[QuoteLineProgress, ...]:
    """Las líneas de la obra con lo certificado; lo que solo se vende no se certifica."""
    certified = certified_quantities(invoices)
    return tuple(
        QuoteLineProgress(line=line, certified=certified.get(line.id, Decimal(0)))
        for line in version.lines
        if not line.outside_works
    )


def certified_quantities(invoices: Collection[Invoice]) -> dict[QuoteLineId, Decimal]:
    """Lo certificado de cada línea del presupuesto, con las rectificativas emitidas.

    Una diferencia dice con qué cantidad queda la línea que corrige; manda la
    última emitida. Si corrige la factura que sustituye a una certificación,
    corrige la misma línea de la certificación.
    """
    certified: dict[RectifiedLine, tuple[QuoteLineId, Decimal]] = {}
    for invoice in _certifications(invoices):
        for position, line in enumerate(invoice.lines, start=1):
            if line.quote_line_id is not None:
                certified[RectifiedLine(invoice.id, position)] = (
                    line.quote_line_id,
                    line.quantity.value,
                )
    by_id = {invoice.id: invoice for invoice in invoices}
    for corrective in _issued_differences(invoices):
        for line in corrective.lines:
            if line.rectifies is None or line.corrected_quantity is None:
                continue
            cited = _substituted_line(line.rectifies, by_id)
            if cited in certified:
                certified[cited] = (certified[cited][0], line.corrected_quantity)
    quantities: dict[QuoteLineId, Decimal] = {}
    for quote_line_id, quantity in certified.values():
        if quantity:
            quantities[quote_line_id] = quantities.get(quote_line_id, Decimal(0)) + quantity
    return quantities


def _issued_differences(invoices: Iterable[Invoice]) -> list[CorrectiveInvoice]:
    differences = [
        invoice
        for invoice in invoices
        if isinstance(invoice, CorrectiveInvoice)
        and invoice.is_issued
        and invoice.correction_type is CorrectionType.DIFFERENCE
    ]
    return sorted(differences, key=lambda invoice: (invoice.issued_at, invoice.number))


def _substituted_line(cited: RectifiedLine, by_id: Mapping[InvoiceId, Invoice]) -> RectifiedLine:
    """La línea de la factura original: la que sustituye conserva sus posiciones."""
    invoice = by_id.get(cited.invoice_id)
    while (
        isinstance(invoice, CorrectiveInvoice)
        and invoice.correction_type is CorrectionType.SUBSTITUTION
    ):
        cited = RectifiedLine(invoice.rectified[0].invoice_id, cited.position)
        invoice = by_id.get(cited.invoice_id)
    return cited


def billing_state(version: QuoteVersion, invoices: Iterable[Invoice]) -> QuoteBillingSummary:
    """Lo facturado frente a lo presupuestado (RF-FA-11, RN-F-11)."""
    return billing_summary(version.base, (_invoiced_base(invoice) for invoice in invoices))


def pending_excess(
    draft: Invoice, version: QuoteVersion, invoices: Iterable[Invoice]
) -> PendingExcess | None:
    """En cuánto supera el borrador lo que queda por facturar sin contarlo (RN-F-11)."""
    others = (invoice for invoice in invoices if invoice.id != draft.id)
    return check_against_pending(billing_state(version, others), draft.totals.base)


def _invoiced_base(invoice: Invoice) -> Money:
    base = invoice.net_invoiced.base
    # Un borrador de final en negativo no se va a emitir: no rebaja lo facturado.
    if not invoice.is_issued and invoice.phase_type is not None and base.is_negative():
        return Money.zero()
    return base


# -------------------------------------------------------- estado del presupuesto


def billed(quote: Quote, invoices: Collection[Invoice]) -> Quote:
    """El presupuesto con el estado que dan sus facturas (RF-PR-04, ADR-033).

    Queda facturado con la obra facturada y ningún borrador pendiente. Se llama
    al emitir una y al borrar un borrador. Si el estado no cambia, devuelve el
    mismo presupuesto.
    """
    phases = _phases(invoices)
    issued = [invoice for invoice in phases if invoice.is_issued]
    if not issued or not quote.is_billable:
        return quote
    only_outside = all(line.outside_works for line in quote.current_version.lines)
    works_closed = only_outside or any(
        _covers_works(invoice) for invoice in issued if invoice.phase_type in _CLOSING_PHASES
    )
    if len(issued) == len(phases) and works_closed:
        return quote.mark_invoiced()
    if quote.status is QuoteStatus.PARTIALLY_INVOICED:
        return quote
    return quote.mark_partially_invoiced()


# ---------------------------------------------------------------------- internas


def _full_lines(quote: Quote, invoices: Collection[Invoice]) -> tuple[LineItem, ...]:
    phases = _phases(invoices)
    works = [invoice for invoice in phases if _covers_works(invoice)]
    # En una obra por fases, lo que solo se vende espera a la final.
    waits = bool(works) and not any(invoice.phase_type in _CLOSING_PHASES for invoice in works)
    take_outside = not waits and not any(_covers_outside(invoice) for invoice in phases)
    return tuple(
        line.to_invoice_line()
        for line in quote.current_version.lines
        if (take_outside if line.outside_works else not works)
    )


def _taken(invoices: Iterable[Invoice]) -> str:
    if any(not invoice.is_issued for invoice in invoices):
        return PhaseNotAvailableError.ALREADY_PREPARED
    return PhaseNotAvailableError.ALREADY_ISSUED


def _phases(invoices: Iterable[Invoice]) -> list[Invoice]:
    return [invoice for invoice in invoices if invoice.phase_type is not None]


def _certifications(invoices: Collection[Invoice]) -> list[Invoice]:
    """Certificaciones y sus borradores, sin las que una rectificativa dejó a cero."""
    standing = {phase.invoice_id for phase in net_prior_phases(invoices)}
    return [
        invoice
        for invoice in invoices
        if invoice.phase_type is BillingPhase.PROGRESS
        and (not invoice.is_issued or invoice.id in standing)
    ]


def _covers_works(invoice: Invoice) -> bool:
    # Un borrador sin líneas cuenta como de la obra: no se prepara otro igual.
    return not invoice.lines or any(not line.outside_works for line in invoice.lines)


def _covers_outside(invoice: Invoice) -> bool:
    return any(line.outside_works for line in invoice.lines)
