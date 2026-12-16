"""Qué se puede facturar de un presupuesto y en qué estado queda (RF-FA-10, RF-PR-04).

La obra y lo que solo se vende (``outside_works``) se facturan por separado si
van a tipos de IVA distintos (RN-F-13), así que se siguen por separado: el
presupuesto queda facturado cuando las dos partes lo están y no queda ningún
borrador. Las rectificativas no son una fase y no cuentan aquí.
"""

from collections.abc import Collection, Iterable

from kapataz.domain.billing.codes import BillingPhase
from kapataz.domain.billing.errors import PhaseNotAvailableError
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.quote import Quote, QuoteStatus

# Fases que dan la obra por terminada.
_CLOSING_PHASES = frozenset({BillingPhase.FULL, BillingPhase.FINAL})


def full_invoice_lines(quote: Quote, invoices: Collection[Invoice]) -> tuple[LineItem, ...]:
    """Las líneas de la factura completa del presupuesto, sin las ya facturadas.

    ``invoices`` son las facturas y los borradores que salen de él. Con la obra
    ya facturada entera y lo demás sin facturar, devuelve solo lo demás. Si no
    se puede preparar nada, ``PhaseNotAvailableError`` dice por qué.
    """
    if quote.status is QuoteStatus.INVOICED:
        raise PhaseNotAvailableError(PhaseNotAvailableError.QUOTE_INVOICED)
    if not quote.is_billable:
        raise PhaseNotAvailableError(PhaseNotAvailableError.QUOTE_NOT_ACCEPTED)
    phases = _phases(invoices)
    works = [invoice for invoice in phases if _covers_works(invoice)]
    # Con un anticipo o una certificación, lo que queda se factura en la final.
    in_phases = any(invoice.phase_type is not BillingPhase.FULL for invoice in works)
    outside_taken = any(_covers_outside(invoice) for invoice in phases)
    lines = tuple(
        line.to_invoice_line()
        for line in quote.current_version.lines
        if not in_phases and not (outside_taken if line.outside_works else works)
    )
    if not lines:
        pending = any(not invoice.is_issued for invoice in phases)
        raise PhaseNotAvailableError(
            PhaseNotAvailableError.ALREADY_PREPARED
            if pending
            else PhaseNotAvailableError.ALREADY_ISSUED
        )
    return lines


def billed(quote: Quote, invoices: Collection[Invoice]) -> Quote:
    """El presupuesto con el estado que dan sus facturas (RF-PR-04).

    Se llama al emitir una y al borrar un borrador. Si el estado no cambia,
    devuelve el mismo presupuesto.
    """
    phases = _phases(invoices)
    issued = [invoice for invoice in phases if invoice.is_issued]
    if not issued or not quote.is_billable:
        return quote
    lines = quote.current_version.lines
    works_closed = all(line.outside_works for line in lines) or any(
        _covers_works(invoice) for invoice in issued if invoice.phase_type in _CLOSING_PHASES
    )
    outside_closed = not any(line.outside_works for line in lines) or any(
        _covers_outside(invoice) for invoice in issued
    )
    if len(issued) == len(phases) and works_closed and outside_closed:
        return quote.mark_invoiced()
    if quote.status is QuoteStatus.PARTIALLY_INVOICED:
        return quote
    return quote.mark_partially_invoiced()


def _phases(invoices: Iterable[Invoice]) -> list[Invoice]:
    return [invoice for invoice in invoices if invoice.phase_type is not None]


def _covers_works(invoice: Invoice) -> bool:
    # Un borrador sin líneas cuenta como de la obra: no se prepara otro igual.
    return not invoice.lines or any(not line.outside_works for line in invoice.lines)


def _covers_outside(invoice: Invoice) -> bool:
    return any(line.outside_works for line in invoice.lines)
