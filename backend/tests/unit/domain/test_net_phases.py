"""Lo que la fase final resta de cada fase, con sus rectificativas (RN-F-11, RN-F-12)."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.billing.codes import BillingPhase, CorrectionType
from kapataz.domain.billing.correction import (
    CorrectionCause,
    CorrectionRequest,
    CorrectLine,
    correction_target,
    prepare_correction,
)
from kapataz.domain.billing.errors import PhaseNotAvailableError
from kapataz.domain.billing.ids import InvoiceId, QuoteVersionId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice, RectifiedInvoice
from kapataz.domain.billing.money import sum_money
from kapataz.domain.billing.net_phases import net_prior_phases
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import Quote
from kapataz.domain.billing.quote_billing import (
    certified_quantities,
    close_billing,
    final_lines,
    line_progress,
    phase_obstacle,
    realized_lines,
    require_issuable_final,
)
from tests.unit.domain.billing_factories import (
    NOW,
    REDUCED,
    TODAY,
    corrective,
    draft,
    issue,
    issue_at,
    line,
    money,
)
from tests.unit.domain.test_quote_billing import quote

pytestmark = pytest.mark.req("RN-F-12")

VERSION = QuoteVersionId(uuid4())


def phase(base: str, sequence: int, *, version: QuoteVersionId = VERSION) -> Invoice:
    invoice = draft(line(base), phase_type=BillingPhase.PROGRESS, quote_version_id=version)
    return issue(invoice, sequence, TODAY + timedelta(days=sequence))


def correction(base: str, sequence: int, *rectified: Invoice) -> CorrectiveInvoice:
    issued = issue(corrective(line(base), rectified=tuple(map(_cite, rectified))), sequence)
    assert isinstance(issued, CorrectiveInvoice)
    return issued


def _cite(invoice: Invoice, *, amounts: bool = False) -> RectifiedInvoice:
    assert invoice.number is not None
    assert invoice.issue_date is not None
    return RectifiedInvoice(
        invoice_id=invoice.id,
        number=invoice.number,
        issue_date=invoice.issue_date,
        rectified_base=invoice.totals.base if amounts else None,
        rectified_tax=invoice.totals.tax if amounts else None,
    )


def test_sin_rectificativas_cada_fase_va_con_sus_importes_y_por_antiguedad():
    first, second = phase("3000.00", 1), phase("4000.00", 2)
    pending = draft(line("9.00"), phase_type=BillingPhase.PROGRESS, quote_version_id=VERSION)

    nets = net_prior_phases((second, pending, first))

    assert [(net.invoice_id, net.base, net.tax) for net in nets] == [
        (first.id, money("3000.00"), money("630.00")),
        (second.id, money("4000.00"), money("840.00")),
    ]


def test_una_rectificativa_de_varias_se_reparte_desde_la_ultima_fase():
    first, second = phase("3000.00", 1), phase("4000.00", 2)

    [net] = net_prior_phases((first, second, correction("-5000.00", 1, first, second)))

    # La segunda queda a cero y ya no se resta; de la primera quedan 2.000 €.
    assert (net.invoice_id, net.base, net.tax) == (first.id, money("2000.00"), money("420.00"))


def test_una_rectificativa_de_otra_rectificativa_corrige_la_misma_fase():
    only = phase("1000.00", 1)
    down = correction("-300.00", 1, only)
    up = correction("100.00", 2, down)

    [net] = net_prior_phases((only, up, down))

    assert (net.base, net.tax) == (money("800.00"), money("168.00"))


def test_la_que_sustituye_deja_su_contenido_y_su_tipo_de_iva():
    only = phase("1000.00", 1)
    replacement = replace(
        corrective(line("900.00"), rectified=(_cite(only),)),
        correction_type=CorrectionType.SUBSTITUTION,
        rectified=(_cite(only, amounts=True),),
        treatment=REDUCED,
        recipient_type=None,
        quote_version_id=VERSION,
    )

    [net] = net_prior_phases((only, issue(replacement)))

    assert (net.base, net.tax, net.treatment) == (money("900.00"), money("90.00"), REDUCED)


def test_lo_que_rectifica_una_factura_que_no_es_una_fase_no_cuenta():
    only = phase("1000.00", 1)
    full = issue(draft(line("50.00")), 9)

    [net] = net_prior_phases((only, full, correction("-50.00", 1, full)))

    assert net.base == money("1000.00")


@given(
    bases=st.lists(st.integers(1, 10**7), min_size=1, max_size=4),
    share=st.integers(1, 1000),
)
def test_el_reparto_no_gana_ni_pierde_centimos(bases: list[int], share: int):
    phases = [
        phase(f"{cents // 100}.{cents % 100:02d}", n) for n, cents in enumerate(bases, start=1)
    ]
    cut = max(sum(bases) * share // 1001, 1)
    fix = correction(f"-{cut // 100}.{cut % 100:02d}", 1, *phases)

    nets = net_prior_phases((*phases, fix))

    total = sum_money(invoice.net_invoiced.base for invoice in (*phases, fix))
    assert sum_money(net.base for net in nets) == total
    assert all(net.base.is_positive() for net in nets)


@pytest.mark.req("RF-FA-10")
def test_una_rectificativa_posterior_deja_el_borrador_de_la_final_anticuado():
    source = quote()
    version = source.current_version
    prior = phase("400.00", 1, version=version.id)
    [works] = version.lines
    final = draft(
        *final_lines((works.to_invoice_line(),), (prior,)),
        phase_type=BillingPhase.FINAL,
        quote_version_id=version.id,
    )
    require_issuable_final(final, (prior, final))
    fix = correction("-100.00", 1, prior)

    for check in (
        lambda: require_issuable_final(final, (prior, fix, final)),
        lambda: close_billing(source, final, (prior, fix, final)),
    ):
        with pytest.raises(PhaseNotAvailableError) as error:
            check()
        assert error.value.reason == PhaseNotAvailableError.PRIOR_INVOICES_CHANGED


@pytest.mark.req("RF-FA-10")
def test_no_se_cierra_la_obra_con_otro_borrador_pendiente_ni_dos_veces():
    source = quote(outside=True)
    version = source.current_version
    works, washer = (item.to_invoice_line() for item in version.lines)
    prior = phase("1000.00", 1, version=version.id)
    final = draft(
        *final_lines((works,), (prior,)),
        phase_type=BillingPhase.FINAL,
        quote_version_id=version.id,
    )
    sold = draft(washer, quote_version_id=version.id)

    with pytest.raises(PhaseNotAvailableError) as error:
        close_billing(source, final, (prior, final, sold))
    assert error.value.reason == PhaseNotAvailableError.PHASE_NOT_ISSUED
    closed = close_billing(source, final, (prior, final))
    with pytest.raises(PhaseNotAvailableError) as error:
        close_billing(closed, final, (prior, final))
    assert error.value.reason == PhaseNotAvailableError.QUOTE_INVOICED


@pytest.mark.req("RF-FA-10")
def test_con_una_rectificativa_sin_emitir_no_se_prepara_la_final():
    source = quote()
    prior = phase("400.00", 1, version=source.current_version.id)
    pending = corrective(line("-100.00"), rectified=(_cite(prior),))

    assert phase_obstacle(source, (prior,), BillingPhase.FINAL) is None
    assert (
        phase_obstacle(source, (prior, pending), BillingPhase.FINAL)
        == PhaseNotAvailableError.PHASE_NOT_ISSUED
    )


@pytest.mark.req("RF-FA-10")
def test_sin_obra_no_hay_fases():
    source = quote(outside=True)
    version = source.current_version
    sold_only = replace(source, versions=(replace(version, lines=version.lines[1:]),))

    assert phase_obstacle(sold_only, (), BillingPhase.FULL) is None
    for other in (BillingPhase.ADVANCE, BillingPhase.PROGRESS, BillingPhase.FINAL):
        assert phase_obstacle(sold_only, (), other) == PhaseNotAvailableError.NO_WORKS


@pytest.mark.req("RN-F-11")
def test_una_certificacion_anulada_por_completo_no_cuenta_como_hecha():
    source = quote()
    [works] = source.current_version.lines
    certified = issue(
        draft(
            works.to_invoice_line(),
            phase_type=BillingPhase.PROGRESS,
            quote_version_id=source.current_version.id,
        )
    )

    assert certified_quantities((certified,)) == {works.id: works.quantity.value}
    assert certified_quantities((certified, correction("-1000.00", 1, certified))) == {}


def _tiled(quantity: str) -> tuple[Quote, Invoice]:
    """10 m² presupuestados a 32,00 € y una certificación de ``quantity`` m²."""
    source = quote()
    [works] = source.current_version.lines
    planned = replace(works, quantity=Quantity.of(10), unit_price=money("32.00"))
    version = replace(source.current_version, lines=(planned,))
    source = replace(source, versions=(version,))
    certified = draft(
        replace(planned.to_invoice_line(), quantity=Quantity.of(quantity)),
        phase_type=BillingPhase.PROGRESS,
        quote_version_id=version.id,
    )
    return source, issue(certified, version=version)


def _corrected(
    invoice: Invoice, group: tuple[Invoice, ...], sequence: int, cause: CorrectionCause, **data
) -> Invoice:
    fixed = prepare_correction(
        correction_target(invoice, (invoice, *group)),
        CorrectionRequest(cause=cause, **data),
        new_id=InvoiceId(uuid4()),
        created_at=NOW,
    )
    return issue_at(fixed, sequence)


def _quantity(quantity: str | None) -> tuple[CorrectLine, ...]:
    amount = None if quantity is None else Quantity.of(quantity)
    return (CorrectLine(position=1, quantity=amount, unit_price=money("32.00")),)


@pytest.mark.req("RN-F-11")
def test_lo_certificado_es_lo_que_queda_tras_rectificarlo():
    """R8-B-01: 12 m² certificados y rectificados a 10 dejan 10, no 12."""
    source, certified = _tiled("12")
    [planned] = source.current_version.lines
    assert certified_quantities((certified,)) == {planned.id: Decimal(12)}

    fixed = _corrected(certified, (), 2, CorrectionCause.WRONG_AMOUNT, lines=_quantity("10"))
    invoices = (certified, fixed)

    assert certified_quantities(invoices) == {planned.id: Decimal(10)}
    [progress] = line_progress(source.current_version, invoices)
    assert (progress.certified, progress.remaining) == (Decimal(10), Decimal(0))
    # La final parte de lo presupuestado, no de lo que se certificó de más.
    [realized] = realized_lines(source, invoices)
    assert realized.quantity == Quantity.of(10)


@pytest.mark.req("RN-F-11")
def test_manda_la_ultima_correccion_y_no_realizado_deja_cero():
    source, certified = _tiled("8")
    [planned] = source.current_version.lines
    first = _corrected(certified, (), 2, CorrectionCause.WRONG_AMOUNT, lines=_quantity("6"))
    second = _corrected(certified, (first,), 3, CorrectionCause.WRONG_AMOUNT, lines=_quantity("7"))
    undone = _corrected(
        certified, (first, second), 4, CorrectionCause.WORK_CHANGED, lines=_quantity(None)
    )

    assert certified_quantities((certified, second, first)) == {planned.id: Decimal(7)}
    assert certified_quantities((certified, first, second, undone)) == {}


@pytest.mark.req("RN-F-11")
def test_corregir_la_que_sustituye_corrige_la_certificacion():
    source, certified = _tiled("12")
    [planned] = source.current_version.lines
    replaced = _corrected(
        certified, (), 2, CorrectionCause.WRONG_DATA, line_texts={1: "Alicatado de paredes"}
    )
    fixed = _corrected(
        replaced, (certified,), 3, CorrectionCause.WRONG_AMOUNT, lines=_quantity("10")
    )

    assert certified_quantities((certified, replaced)) == {planned.id: Decimal(12)}
    assert certified_quantities((certified, replaced, fixed)) == {planned.id: Decimal(10)}
