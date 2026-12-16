"""Lo facturado de cada fase anterior, con sus rectificativas aplicadas (RN-F-11, RN-F-12).

La fase final resta lo que de verdad queda facturado en los anticipos y en las
certificaciones. Una rectificativa no dice cuánto corrige de cada factura si
cita varias, así que se reparte con la misma regla con la que se propone
(``phases.allocate_excess``): desde la última fase hacia atrás.
"""

from collections.abc import Iterable
from dataclasses import replace

from kapataz.domain.billing.calculation import tax_breakdown
from kapataz.domain.billing.codes import CorrectionType
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice
from kapataz.domain.billing.money import sum_money
from kapataz.domain.billing.phases import (
    PRIOR_PHASES,
    CorrectionItem,
    PriorPhase,
    allocate_excess,
    chronological,
)


def net_prior_phases(invoices: Iterable[Invoice]) -> tuple[PriorPhase, ...]:
    """Anticipos y certificaciones emitidos del presupuesto, netos y por antigüedad.

    ``invoices`` son todas las facturas que citan el presupuesto. Una fase que
    una rectificativa dejó a cero no sale: ya no hay nada que restar.
    """
    issued = [invoice for invoice in invoices if invoice.is_issued]
    phases = {i.id: _prior_phase(i) for i in issued if i.phase_type in PRIOR_PHASES}
    # Qué fases corrige cada rectificativa: directamente o porque corrige a
    # otra rectificativa suya.
    corrected = {phase_id: [phase_id] for phase_id in phases}
    correctives = [invoice for invoice in issued if isinstance(invoice, CorrectiveInvoice)]
    for corrective in sorted(correctives, key=_issue_order):
        targets = list(
            dict.fromkeys(
                phase_id
                for item in corrective.rectified
                for phase_id in corrected.get(item.invoice_id, ())
            )
        )
        if targets:
            corrected[corrective.id] = targets
            for phase in _apply(corrective, [phases[phase_id] for phase_id in targets]):
                phases[phase.invoice_id] = phase
    return tuple(phase for phase in chronological(phases.values()) if phase.base.is_positive())


def _prior_phase(invoice: Invoice) -> PriorPhase:
    number, issue_date, phase_type = invoice.number, invoice.issue_date, invoice.phase_type
    if number is None or issue_date is None or phase_type is None:  # pragma: no cover
        msg = "Una fase emitida tiene número y fecha."
        raise RuntimeError(msg)
    return PriorPhase(
        invoice_id=invoice.id,
        number=number,
        issue_date=issue_date,
        phase_type=phase_type,
        base=invoice.totals.base,
        tax=invoice.totals.tax,
        treatment=invoice.treatment,
    )


def _issue_order(corrective: CorrectiveInvoice) -> tuple[object, ...]:
    return (corrective.issued_at, corrective.number)


def _apply(corrective: CorrectiveInvoice, phases: list[PriorPhase]) -> list[PriorPhase]:
    """Las fases con la base y la cuota de la rectificativa repartidas entre ellas."""
    net = corrective.net_invoiced
    last = chronological(phases)[-1]
    items = allocate_excess(-net.base, phases) if net.base.is_negative() else []
    # Al alza, o si cambia solo la cuota, la diferencia va a la última fase.
    items = items or [CorrectionItem(rectified=last, base=net.base)]
    taxes = [tax_breakdown(item.base, corrective.treatment).tax for item in items[1:]]
    # La primera lleva el resto, para que la suma sea la cuota de la rectificativa.
    taxes = [net.tax - sum_money(taxes), *taxes]
    changes = {
        item.rectified.invoice_id: (item.base, tax) for item, tax in zip(items, taxes, strict=True)
    }
    # La que sustituye trae el contenido correcto, también su tratamiento de IVA.
    replaces = corrective.correction_type is CorrectionType.SUBSTITUTION
    adjusted: list[PriorPhase] = []
    for phase in phases:
        treatment = corrective.treatment if replaces else phase.treatment
        if phase.invoice_id not in changes:
            adjusted.append(replace(phase, treatment=treatment))
            continue
        base, tax = changes[phase.invoice_id]
        adjusted.append(
            replace(phase, base=phase.base + base, tax=phase.tax + tax, treatment=treatment)
        )
    return adjusted
