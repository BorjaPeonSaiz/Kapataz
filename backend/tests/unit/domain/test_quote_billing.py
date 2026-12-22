"""Qué queda por facturar de un presupuesto y en qué estado queda (RF-FA-10, RF-PR-04)."""

from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.domain.billing.codes import BillingPhase, RecipientType
from kapataz.domain.billing.errors import PhaseNotAvailableError
from kapataz.domain.billing.ids import QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.invoice import Invoice, RectifiedInvoice
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import PriceSource, Quote, QuoteLine, QuoteStatus, QuoteVersion
from kapataz.domain.billing.quote_billing import billed, full_invoice_lines
from tests.unit.domain.billing_factories import (
    CUSTOMER,
    GENERAL,
    NOW,
    REDUCED,
    TENANT,
    TODAY,
    corrective,
    draft,
    issue,
    line,
    money,
)


def quote(*, outside: bool = False, status: QuoteStatus = QuoteStatus.ACCEPTED) -> Quote:
    """Una línea de obra y, con ``outside``, otra de algo que solo se vende."""
    lines = [_quote_line("Reforma de baño", "1000.00")]
    if outside:
        lines.append(_quote_line("Lavadora", "400.00", outside=True))
    sent = status is not QuoteStatus.DRAFT
    version = QuoteVersion(
        id=QuoteVersionId(uuid4()),
        version=1,
        lines=tuple(lines),
        recipient_type=RecipientType.PRIVATE,
        dwelling_over_two_years=True,
        valid_until=TODAY + timedelta(days=30) if sent else None,
        created_at=NOW,
        sent_at=NOW if sent else None,
    )
    return Quote(
        id=QuoteId(uuid4()),
        tenant_id=TENANT,
        customer_id=CUSTOMER,
        number=DocumentNumber(Series.quotes(), 2026, 1),
        status=status,
        versions=(version,),
        created_at=NOW,
    )


def _quote_line(description: str, price: str, *, outside: bool = False) -> QuoteLine:
    return QuoteLine(
        id=QuoteLineId(uuid4()),
        description=description,
        quantity=Quantity.one(),
        unit_price=money(price),
        price_source=PriceSource.manual(),
        unit="ud",
        outside_works=outside,
    )


def invoice_of(
    source: Quote, *lines: LineItem, phase: BillingPhase = BillingPhase.FULL, issued: bool = False
) -> Invoice:
    version = source.current_version
    outside = bool(lines) and all(item.outside_works for item in lines)
    invoice = draft(
        *lines,
        treatment=GENERAL if outside else REDUCED,
        phase_type=phase,
        quote_version_id=version.id,
    )
    return issue(invoice, version=version) if issued else invoice


def _split(source: Quote) -> tuple[LineItem, LineItem]:
    works, sold = full_invoice_lines(source, ())
    return works, sold


@pytest.mark.req("RF-FA-03")
def test_sin_facturas_se_factura_todo_el_presupuesto_citando_sus_lineas():
    source = quote(outside=True)

    lines = full_invoice_lines(source, ())

    assert [item.quote_line_id for item in lines] == [x.id for x in source.current_version.lines]
    assert [item.unit for item in lines] == ["ud", "ud"]


@pytest.mark.req("RF-PR-07")
@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (QuoteStatus.DRAFT, PhaseNotAvailableError.QUOTE_NOT_ACCEPTED),
        (QuoteStatus.SENT, PhaseNotAvailableError.QUOTE_NOT_ACCEPTED),
        (QuoteStatus.REJECTED, PhaseNotAvailableError.QUOTE_NOT_ACCEPTED),
        (QuoteStatus.INVOICED, PhaseNotAvailableError.QUOTE_INVOICED),
    ],
)
def test_solo_se_factura_un_presupuesto_aceptado(status, reason):
    with pytest.raises(PhaseNotAvailableError) as error:
        full_invoice_lines(quote(status=status), ())
    assert error.value.reason == reason


@pytest.mark.req("RF-FA-10")
@pytest.mark.parametrize(
    ("phase", "issued", "reason"),
    [
        (BillingPhase.FULL, False, PhaseNotAvailableError.ALREADY_PREPARED),
        (BillingPhase.FULL, True, PhaseNotAvailableError.ALREADY_ISSUED),
        (BillingPhase.PROGRESS, False, PhaseNotAvailableError.ALREADY_PREPARED),
        (BillingPhase.PROGRESS, True, PhaseNotAvailableError.ALREADY_ISSUED),
    ],
)
def test_la_obra_no_se_factura_entera_dos_veces(phase, issued, reason):
    source = quote(outside=phase is BillingPhase.PROGRESS)
    works = full_invoice_lines(source, ())[0]
    existing = invoice_of(source, works, phase=phase, issued=issued)

    with pytest.raises(PhaseNotAvailableError) as error:
        full_invoice_lines(source, (existing,))
    assert error.value.reason == reason


@pytest.mark.req("RF-FA-10")
def test_un_borrador_vacio_tambien_ocupa_la_obra():
    source = quote()
    with pytest.raises(PhaseNotAvailableError):
        full_invoice_lines(source, (invoice_of(source),))


@pytest.mark.req("RN-F-13")
def test_borrada_la_factura_de_lo_que_solo_se_vende_se_puede_volver_a_preparar():
    source = quote(outside=True)
    works, sold = _split(source)

    assert full_invoice_lines(source, (invoice_of(source, works),)) == (sold,)
    assert full_invoice_lines(source, (invoice_of(source, sold),)) == (works,)


@pytest.mark.req("RF-PR-04")
def test_la_factura_completa_emitida_deja_el_presupuesto_facturado():
    source = quote()
    [works] = full_invoice_lines(source, ())

    assert billed(source, (invoice_of(source, works),)) is source
    assert billed(source, (invoice_of(source, works, issued=True),)).status is QuoteStatus.INVOICED


@pytest.mark.req("RF-PR-04")
@pytest.mark.req("RN-F-13")
def test_con_dos_facturas_queda_facturado_al_emitir_las_dos():
    source = quote(outside=True)
    works, sold = _split(source)
    issued_works = invoice_of(source, works, issued=True)

    partly = billed(source, (issued_works, invoice_of(source, sold)))
    assert partly.status is QuoteStatus.PARTIALLY_INVOICED
    # Si se borra el borrador de lo vendido, no queda nada pendiente (ADR-033).
    assert billed(partly, (issued_works,)).status is QuoteStatus.INVOICED
    done = billed(partly, (issued_works, invoice_of(source, sold, issued=True)))
    assert done.status is QuoteStatus.INVOICED


@pytest.mark.req("RF-PR-04")
def test_una_certificacion_lo_deja_facturado_en_parte():
    source = quote()
    [works] = full_invoice_lines(source, ())
    progress = invoice_of(source, works, phase=BillingPhase.PROGRESS, issued=True)

    assert billed(source, (progress,)).status is QuoteStatus.PARTIALLY_INVOICED


@pytest.mark.req("RF-PR-04")
def test_una_rectificativa_no_es_una_fase():
    source = quote()
    original = issue(draft(line("10.00")))
    assert original.number is not None
    assert original.issue_date is not None
    cited = RectifiedInvoice(
        invoice_id=original.id, number=original.number, issue_date=original.issue_date
    )
    rectification = issue(corrective(line("-10.00"), rectified=(cited,)))

    assert billed(source, (rectification,)) is source
    assert full_invoice_lines(source, (rectification,))
