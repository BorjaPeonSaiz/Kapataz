"""Agregado Invoice: borrador, emisión, inmutabilidad y reglas de la factura."""

import dataclasses
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from kapataz.domain.billing.codes import (
    BillingPhase,
    InvoiceStatus,
    InvoiceType,
    LineOrigin,
    RecipientType,
)
from kapataz.domain.billing.errors import (
    InvalidAmountError,
    InvalidDocumentNumberError,
    InvalidInvoiceError,
    InvalidLineItemError,
    InvoiceAlreadyIssuedError,
    InvoiceModifiedError,
    IssueDateBeforeLastError,
    MissingIssueDataError,
    NegativeInvoiceBaseError,
)
from kapataz.domain.billing.ids import InvoiceId, QuoteVersionId
from kapataz.domain.billing.invoice import (
    MAX_INVOICE_LINES,
    Guarantee,
    Invoice,
    missing_to_issue,
)
from kapataz.domain.billing.line_item import LineItem, RectifiedLine
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.party import IssuerContact, Party
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.settings.professional import Professional
from tests.unit.domain.billing_factories import (
    CUSTOMER,
    GENERAL,
    ISSUER,
    NOW,
    RECIPIENT,
    REDUCED,
    TENANT,
    TODAY,
    draft,
    issue,
    line,
    money,
    quote_version,
)

QUOTE_VERSION = QuoteVersionId(uuid4())


@pytest.fixture
def invoice_emitida() -> Invoice:
    return issue(draft(line("45.00", "3", description="Punto de luz")))


# ----------------------------------------------------------- importes y borrador


@pytest.mark.req("RN-03")
def test_los_importes_salen_de_las_lineas():
    invoice = draft(line("45.00", "3"), line("10.00"))
    assert invoice.totals.base == money("145.00")
    assert invoice.totals.tax == money("30.45")
    assert invoice.totals.total_amount == money("175.45")


@pytest.mark.req("RF-FA-01")
def test_el_borrador_se_edita_y_cada_cambio_devuelve_otra_factura():
    invoice = draft()
    edited = (
        invoice.add_line(line("100.00"))
        .with_description("Reforma de cocina")
        .with_treatment(VatTreatment.reverse_charge())
        .with_withholding(Percentage.of("15"))
        .with_guarantee(Guarantee(rate=Percentage.of("5"), due_date=TODAY + timedelta(days=365)))
        .with_dates(operation_date=TODAY, due_date=TODAY + timedelta(days=30))
    )
    assert invoice.lines == ()
    assert edited.totals.base == money("100.00")
    assert edited.totals.tax == money("0.00")
    assert edited.totals.withholding == money("15.00")
    assert edited.totals.guarantee == money("5.00")
    assert edited.with_lines([]).lines == ()


@pytest.mark.req("RF-FA-02")
@pytest.mark.req("RN-F-06")
def test_el_numero_se_asigna_al_emitir(invoice_emitida):
    assert draft().number is None
    assert invoice_emitida.status is InvoiceStatus.ISSUED
    assert str(invoice_emitida.number) == "F-2026-0001"
    assert invoice_emitida.issuer == ISSUER
    assert invoice_emitida.recipient == RECIPIENT
    assert invoice_emitida.issued_at == NOW


# ----------------------------------------------------------- inmutabilidad


@pytest.mark.req("RN-F-02")
def test_factura_emitida_no_admite_cambios_en_lineas(invoice_emitida):
    with pytest.raises(InvoiceAlreadyIssuedError, match=r"^Una factura emitida no se modifica"):
        invoice_emitida.add_line(line("45.00", description="Punto de luz"))


@pytest.mark.req("RN-F-02")
@pytest.mark.req("RF-FA-04")
@pytest.mark.parametrize(
    "change",
    [
        lambda i: i.with_lines([]),
        lambda i: i.with_description("Otra"),
        lambda i: i.with_treatment(GENERAL),
        lambda i: i.with_withholding(None),
        lambda i: i.with_guarantee(None),
        lambda i: i.with_dates(operation_date=None, due_date=None),
    ],
)
def test_factura_emitida_no_se_modifica(invoice_emitida, change):
    with pytest.raises(
        InvoiceAlreadyIssuedError, match=r"^Una factura emitida no se modifica"
    ) as error:
        change(invoice_emitida)
    assert error.value.slug == "factura-emitida-inmutable"


@pytest.mark.req("RN-F-02")
def test_factura_emitida_no_se_emite_dos_veces(invoice_emitida):
    with pytest.raises(InvoiceAlreadyIssuedError, match=r"^Una factura emitida no se modifica"):
        issue(invoice_emitida, sequence=2)


@pytest.mark.req("RN-F-02")
def test_la_entidad_es_inmutable(invoice_emitida):
    with pytest.raises(dataclasses.FrozenInstanceError):
        invoice_emitida.description = "Otra"


# ----------------------------------------------------------- datos obligatorios


@pytest.mark.req("RN-F-06")
def test_sin_descripcion_ni_lineas_no_se_emite():
    with pytest.raises(MissingIssueDataError) as error:
        issue(draft(description=None))
    assert error.value.missing == ("description", "lines")


@pytest.mark.req("RN-F-06")
@pytest.mark.req("RN-F-13")
def test_sin_presupuesto_hay_que_saber_destinatario_y_vivienda():
    assert draft(line("1.00"), recipient_type=None).missing_issue_data() == ("recipient_type",)
    private = draft(line("1.00"), treatment=GENERAL, recipient_type=RecipientType.PRIVATE)
    assert private.missing_issue_data() == ("dwelling_over_two_years",)
    business = draft(line("1.00"), recipient_type=RecipientType.BUSINESS)
    assert business.missing_issue_data() == ()
    from_quote = draft(line("1.00"), quote_version_id=QUOTE_VERSION)
    assert from_quote.missing_issue_data() == ()


@pytest.mark.req("RN-F-06")
@pytest.mark.parametrize("description", ["", " x", "x" * 501])
def test_descripcion_general_no_valida(description):
    with pytest.raises(InvalidInvoiceError):
        draft(description=description)


@pytest.mark.req("RN-F-06")
def test_descripcion_general_de_500_caracteres():
    assert draft(description="x" * 500).description == "x" * 500


# ----------------------------------------------------------- emisión


@pytest.mark.req("RN-F-04")
def test_fecha_anterior_a_la_ultima_de_la_serie():
    with pytest.raises(IssueDateBeforeLastError):
        draft(line("1.00")).issue(
            number=DocumentNumber(Series.invoices(), 2026, 2),
            issue_date=date(2026, 3, 1),
            issued_at=NOW,
            issuer=ISSUER,
            recipient=RECIPIENT,
            last_issue_date=date(2026, 3, 2),
        )


@pytest.mark.req("RN-F-01")
@pytest.mark.parametrize(
    "number",
    [DocumentNumber(Series.correctives(), 2026, 1), DocumentNumber(Series.invoices(), 2025, 1)],
)
def test_el_numero_es_de_la_serie_y_el_anio_de_la_factura(number):
    with pytest.raises(InvalidDocumentNumberError, match=r"^El número no es de la serie y el año"):
        draft(line("1.00")).issue(
            number=number,
            issue_date=TODAY,
            issued_at=NOW,
            issuer=ISSUER,
            recipient=RECIPIENT,
            last_issue_date=None,
        )


@pytest.mark.req("RN-F-12")
def test_no_se_emite_una_factura_con_base_negativa():
    with pytest.raises(NegativeInvoiceBaseError, match=r"^La base no puede ser negativa"):
        issue(draft(line("100.00"), line("-200.00")))


@pytest.mark.req("RF-FA-14")
def test_el_vencimiento_no_es_anterior_a_la_expedicion():
    invoice = draft(line("1.00")).with_dates(operation_date=None, due_date=TODAY - timedelta(1))
    with pytest.raises(InvalidInvoiceError, match=r"^El vencimiento no puede"):
        issue(invoice)


@pytest.mark.req("RF-FA-15")
def test_el_vencimiento_de_la_garantia_no_es_anterior_a_la_expedicion():
    invoice = draft(line("1.00")).with_guarantee(
        Guarantee(rate=Percentage.of("5"), due_date=TODAY - timedelta(1))
    )
    with pytest.raises(InvalidInvoiceError, match=r"^El vencimiento de la garantía"):
        issue(invoice)


@pytest.mark.req("RN-F-02")
def test_estados_imposibles(invoice_emitida):
    with pytest.raises(InvalidInvoiceError, match=r"^Un borrador no tiene"):
        dataclasses.replace(draft(), number=DocumentNumber(Series.invoices(), 2026, 1))
    with pytest.raises(InvalidInvoiceError, match=r"^Una emitida tiene"):
        dataclasses.replace(invoice_emitida, issuer=None)
    with pytest.raises(InvalidInvoiceError, match=r"^La hora de emisión"):
        dataclasses.replace(invoice_emitida, issued_at=datetime(2026, 1, 1))  # noqa: DTZ001
    with pytest.raises(
        InvalidDocumentNumberError, match=r"^El número no es de la serie de la factura"
    ):
        dataclasses.replace(invoice_emitida, series=Series.correctives())
    with pytest.raises(InvalidInvoiceError, match=r"^La fecha de creación"):
        dataclasses.replace(draft(), created_at=datetime(2026, 1, 1))  # noqa: DTZ001


# ----------------------------------------------------------- tipo y fases


@pytest.mark.req("RF-FA-04")
@pytest.mark.parametrize("invoice_type", [InvoiceType.F2, InvoiceType.R1])
def test_una_factura_es_completa_f1(invoice_type):
    with pytest.raises(InvalidInvoiceError, match=r"^Una factura de la v1"):
        dataclasses.replace(draft(), invoice_type=invoice_type)


@pytest.mark.req("RF-FA-10")
def test_las_fases_salen_de_un_presupuesto():
    with pytest.raises(InvalidInvoiceError, match=r"^Solo se factura por fases"):
        draft(line("1.00"), phase_type=BillingPhase.PROGRESS)
    with pytest.raises(InvalidInvoiceError, match=r"^Una factura lleva su fase"):
        dataclasses.replace(draft(), phase_type=None)
    progress = draft(line("1.00"), phase_type=BillingPhase.PROGRESS, quote_version_id=QUOTE_VERSION)
    assert progress.phase_type is BillingPhase.PROGRESS


@pytest.mark.req("RF-FA-15")
@pytest.mark.parametrize("phase", [BillingPhase.PROGRESS])
def test_la_garantia_solo_en_completa_o_final(phase):
    guarantee = Guarantee(rate=Percentage.of("5"), due_date=TODAY)
    invoice = draft(line("1.00"), phase_type=phase, quote_version_id=QUOTE_VERSION)
    with pytest.raises(InvalidInvoiceError, match=r"^La garantía solo cabe"):
        invoice.with_guarantee(guarantee)
    final = draft(line("1.00"), phase_type=BillingPhase.FINAL, quote_version_id=QUOTE_VERSION)
    assert final.with_guarantee(guarantee).guarantee == guarantee


@pytest.mark.req("RF-FA-15")
@pytest.mark.parametrize("rate", ["0", "100"])
def test_garantia_fuera_de_rango(rate):
    with pytest.raises(InvalidInvoiceError, match=r"^La garantía es un"):
        Guarantee(rate=Percentage.of(rate), due_date=TODAY)


@pytest.mark.req("RF-FA-05")
@pytest.mark.parametrize("rate", ["0", "100"])
def test_retencion_fuera_de_rango(rate):
    with pytest.raises(InvalidInvoiceError, match=r"^La retención es un"):
        draft().with_withholding(Percentage.of(rate))


@pytest.mark.req("RN-F-12")
def test_solo_la_final_resta_facturas_anteriores():
    prior = LineItem(
        description="A deducir",
        quantity=Quantity.one(),
        unit_price=money("-100.00"),
        origin=LineOrigin.PRIOR_INVOICE,
        prior_invoice_id=InvoiceId(uuid4()),
    )
    with pytest.raises(InvalidInvoiceError, match=r"^Solo la fase final resta"):
        draft(prior, phase_type=BillingPhase.PROGRESS, quote_version_id=QUOTE_VERSION)
    final = draft(
        line("300.00", origin=LineOrigin.QUOTE),
        prior,
        phase_type=BillingPhase.FINAL,
        quote_version_id=QUOTE_VERSION,
    )
    assert final.totals.base == money("200.00")


@pytest.mark.req("RF-FA-12")
def test_trabajo_adicional_marcado_en_la_app():
    baths = line("3000.00", origin=LineOrigin.ADDITIONAL, description="Baños")
    invoice = draft(line("6000.00", origin=LineOrigin.QUOTE), baths, quote_version_id=QUOTE_VERSION)
    assert invoice.additional_work == (baths,)
    assert invoice.totals.base == money("9000.00")


@pytest.mark.req("RF-FA-12")
def test_sin_presupuesto_las_lineas_no_tienen_origen():
    with pytest.raises(InvalidInvoiceError, match=r"^Sin presupuesto no hay"):
        draft(line("1.00", origin=LineOrigin.ADDITIONAL))


@pytest.mark.req("RN-F-13")
def test_con_presupuesto_destinatario_y_vivienda_estan_en_el():
    with pytest.raises(InvalidInvoiceError, match=r"^Si la factura sale de un presupuesto"):
        dataclasses.replace(
            draft(quote_version_id=QUOTE_VERSION), recipient_type=RecipientType.PRIVATE
        )


# ----------------------------------------------------------- desde un presupuesto


def from_quote(treatment: VatTreatment, phase: BillingPhase = BillingPhase.FULL) -> Invoice:
    """Borrador que sale de ``QUOTE_VERSION``: sin destinatario ni vivienda propios."""
    if phase is BillingPhase.ADVANCE:
        return advance("1100.00", treatment)
    return draft(
        line("1000.00", origin=LineOrigin.QUOTE),
        treatment=treatment,
        phase_type=phase,
        quote_version_id=QUOTE_VERSION,
    )


@pytest.mark.req("RN-F-13")
@pytest.mark.req("RN-F-06")
@pytest.mark.parametrize("phase", [BillingPhase.FULL, BillingPhase.ADVANCE, BillingPhase.PROGRESS])
@pytest.mark.parametrize(
    ("recipient", "dwelling"),
    [
        (RecipientType.BUSINESS, None),
        (RecipientType.BUSINESS, True),
        (RecipientType.PRIVATE, False),
        (RecipientType.COMMUNITY, False),
    ],
)
def test_desde_presupuesto_no_se_emite_al_10_sin_destinatario_y_vivienda_que_lo_admitan(
    phase, recipient, dwelling
):
    # El borrador no lo sabe todavía; la emisión lo comprueba con la versión.
    invoice = from_quote(REDUCED, phase)
    version = quote_version(
        QUOTE_VERSION, recipient_type=recipient, dwelling_over_two_years=dwelling
    )

    with pytest.raises(InvalidInvoiceError, match=r"no admiten el 10 %"):
        issue(invoice, version=version)


@pytest.mark.req("RN-F-13")
@pytest.mark.req("RF-FA-05")
@pytest.mark.parametrize("recipient", [RecipientType.PRIVATE, RecipientType.COMMUNITY])
def test_desde_presupuesto_no_se_invierte_el_sujeto_pasivo_a_un_particular(recipient):
    invoice = from_quote(VatTreatment.reverse_charge())
    version = quote_version(QUOTE_VERSION, recipient_type=recipient)

    with pytest.raises(InvalidInvoiceError, match=r"^La inversión del sujeto"):
        issue(invoice, version=version)


@pytest.mark.req("RN-F-13")
@pytest.mark.req("RF-FA-03")
@pytest.mark.parametrize(
    ("treatment", "recipient", "dwelling"),
    [
        (REDUCED, RecipientType.PRIVATE, True),
        (REDUCED, RecipientType.COMMUNITY, True),
        (GENERAL, RecipientType.PRIVATE, False),
        (VatTreatment.reverse_charge(), RecipientType.BUSINESS, None),
    ],
)
def test_al_emitir_copia_destinatario_y_vivienda_de_la_version(treatment, recipient, dwelling):
    invoice = from_quote(treatment)
    version = quote_version(
        QUOTE_VERSION, recipient_type=recipient, dwelling_over_two_years=dwelling
    )

    issued = issue(invoice, version=version)

    assert issued.is_issued
    assert (issued.recipient_type, issued.dwelling_over_two_years) == (recipient, dwelling)
    assert issued.quote_version_id == QUOTE_VERSION
    # El borrador no cambia: sigue sin duplicar lo que está en el presupuesto.
    assert (invoice.recipient_type, invoice.dwelling_over_two_years) == (None, None)


@pytest.mark.req("RN-F-13")
def test_se_emite_con_la_version_de_la_que_sale_y_solo_con_ella():
    invoice = from_quote(REDUCED)
    other = quote_version(QuoteVersionId(uuid4()))

    with pytest.raises(InvalidInvoiceError, match=r"^La factura se emite con la versión"):
        invoice.issue(
            number=DocumentNumber(Series.invoices(), 2026, 1),
            issue_date=TODAY,
            issued_at=NOW,
            issuer=ISSUER,
            recipient=RECIPIENT,
            last_issue_date=None,
        )
    with pytest.raises(InvalidInvoiceError, match=r"^La factura se emite con la versión"):
        issue(invoice, version=other)
    # Una factura sin presupuesto no toma los datos de uno ajeno.
    with pytest.raises(InvalidInvoiceError, match=r"^Una factura que no sale"):
        issue(draft(line("1.00")), version=other)


@pytest.mark.req("RN-F-13")
def test_sin_presupuesto_la_emitida_conserva_sus_propios_datos():
    invoice = draft(
        line("1000.00"),
        treatment=REDUCED,
        recipient_type=RecipientType.COMMUNITY,
        dwelling_over_two_years=True,
    )

    issued = issue(invoice)

    assert (issued.recipient_type, issued.dwelling_over_two_years) == (
        RecipientType.COMMUNITY,
        True,
    )


# ----------------------------------------------------------- IVA de la obra


@pytest.mark.req("RN-F-13")
def test_lo_que_no_es_obra_solo_va_al_21():
    appliance = line("600.00", outside_works=True)
    assert draft(appliance, treatment=GENERAL).totals.tax == money("126.00")
    with pytest.raises(InvalidInvoiceError, match=r"^Lo que no forma parte"):
        draft(
            appliance,
            treatment=REDUCED,
            recipient_type=RecipientType.PRIVATE,
            dwelling_over_two_years=True,
        )


@pytest.mark.req("RN-F-13")
@pytest.mark.parametrize(
    ("recipient", "dwelling"),
    [
        (RecipientType.BUSINESS, None),
        (RecipientType.PRIVATE, False),
        (RecipientType.COMMUNITY, False),
    ],
)
def test_el_10_exige_particular_o_comunidad_y_vivienda_de_dos_anios(recipient, dwelling):
    with pytest.raises(InvalidInvoiceError, match=r"no admiten el 10 %"):
        draft(
            line("1.00"),
            treatment=REDUCED,
            recipient_type=recipient,
            dwelling_over_two_years=dwelling,
        )


@pytest.mark.req("RN-F-13")
def test_el_10_con_particular_y_vivienda_antigua():
    invoice = draft(
        line("1000.00"),
        treatment=REDUCED,
        recipient_type=RecipientType.PRIVATE,
        dwelling_over_two_years=True,
    )
    assert invoice.totals.tax == money("100.00")


@pytest.mark.req("RN-F-05")
def test_inversion_solo_con_empresario():
    with pytest.raises(InvalidInvoiceError, match=r"^La inversión del sujeto"):
        draft(
            line("1.00"),
            treatment=VatTreatment.reverse_charge(),
            recipient_type=RecipientType.PRIVATE,
            dwelling_over_two_years=True,
        )
    invoice = draft(line("1000.00"), treatment=VatTreatment.reverse_charge())
    assert invoice.totals.tax == money("0.00")
    assert invoice.treatment.mention == "Inversión del sujeto pasivo"


@pytest.mark.req("RN-F-13")
@pytest.mark.parametrize("phase", [BillingPhase.FULL, BillingPhase.FINAL])
def test_al_10_el_material_no_supera_el_40_en_la_obra_entera(phase):
    lines = (
        line("2500.00", origin=LineOrigin.QUOTE),
        line("2500.00", is_material=True, origin=LineOrigin.QUOTE),
    )
    with pytest.raises(InvalidInvoiceError, match=r"^Con más del 40 %"):
        draft(*lines, treatment=REDUCED, phase_type=phase, quote_version_id=QUOTE_VERSION)
    assert draft(*lines, treatment=GENERAL, phase_type=phase, quote_version_id=QUOTE_VERSION)


@pytest.mark.req("RN-F-13")
def test_la_certificacion_no_comprueba_el_40_con_una_parte_de_la_obra():
    invoice = draft(
        line("2500.00", is_material=True, origin=LineOrigin.QUOTE),
        treatment=REDUCED,
        phase_type=BillingPhase.PROGRESS,
        quote_version_id=QUOTE_VERSION,
    )
    assert invoice.totals.base == money("2500.00")


@pytest.mark.req("RN-F-13")
def test_una_factura_lleva_un_solo_tipo_de_iva():
    field_names = {field.name for field in dataclasses.fields(Invoice)}
    assert "treatment" in field_names
    assert not {"tax_rate", "rate"} & {field.name for field in dataclasses.fields(LineItem)}


# ----------------------------------------------------------- anticipo


def advance(gross: str, treatment: VatTreatment = REDUCED, **kwargs: object) -> Invoice:
    return Invoice.advance(
        id=InvoiceId(uuid4()),
        tenant_id=TENANT,
        customer_id=CUSTOMER,
        quote_version_id=QUOTE_VERSION,
        series=Series.invoices(),
        treatment=treatment,
        gross_amount=money(gross),
        line_description="Anticipo de la reforma",
        created_at=NOW,
        description="Anticipo",
        **kwargs,  # type: ignore[arg-type]
    )


@pytest.mark.req("RN-F-12")
@pytest.mark.req("RF-FA-10")
def test_anticipo_antes_de_empezar_la_obra():
    invoice = issue(advance("6000.00"))
    assert invoice.phase_type is BillingPhase.ADVANCE
    assert invoice.totals.base == money("5454.55")
    assert invoice.totals.tax == money("545.45")
    assert invoice.totals.total_amount == money("6000.00")
    assert invoice.lines[0].base == money("5454.55")


@pytest.mark.req("RN-F-12")
def test_anticipo_con_retencion():
    invoice = advance("1210.00", GENERAL, withholding_rate=Percentage.of("15"))
    assert invoice.totals.withholding == money("150.00")
    assert invoice.totals.amount_due == money("1060.00")


@pytest.mark.req("RN-F-12")
def test_anticipo_no_valido():
    good = advance("6000.00")
    with pytest.raises(InvalidInvoiceError, match=r"^El anticipo es un importe"):
        advance("0.00")
    with pytest.raises(InvalidInvoiceError, match=r"^El anticipo lleva una sola"):
        good.add_line(line("1.00"))
    with pytest.raises(InvalidInvoiceError, match=r"^La línea del anticipo"):
        good.with_lines([line("5454.56")])
    with pytest.raises(InvalidInvoiceError, match=r"^La línea del anticipo"):
        good.with_lines([line("5454.55", is_material=True)])
    with pytest.raises(InvalidInvoiceError, match=r"^La garantía solo cabe"):
        good.with_guarantee(Guarantee(rate=Percentage.of("5"), due_date=TODAY))
    with pytest.raises(InvalidInvoiceError, match=r"^El anticipo, y solo él"):
        dataclasses.replace(good, phase_type=BillingPhase.PROGRESS)
    with pytest.raises(InvalidInvoiceError, match=r"^El anticipo, y solo él"):
        dataclasses.replace(draft(line("1.00")), gross_amount=money("1.00"))


@pytest.mark.req("RN-F-13")
def test_anticipo_al_tipo_de_la_obra():
    assert advance("6000.00", REDUCED).treatment.rate == TaxRate.reduced()


# ----------------------------------------------------------- líneas


@pytest.mark.req("RF-FA-12")
@pytest.mark.parametrize(
    "kwargs",
    [
        {"description": ""},
        {"description": " x"},
        {"description": "x" * 1001},
        {"is_material": True, "outside_works": True},
        {"origin": LineOrigin.QUOTE},
        {"quote_line_id": uuid4()},
        {"origin": LineOrigin.PRIOR_INVOICE},
        {"prior_invoice_id": uuid4()},
        {"origin": LineOrigin.PRIOR_INVOICE, "prior_invoice_id": uuid4()},
        {
            "origin": LineOrigin.PRIOR_INVOICE,
            "prior_invoice_id": uuid4(),
            "unit_price": money("-1.00"),
            "quantity": Quantity.of(2),
        },
        {
            "origin": LineOrigin.PRIOR_INVOICE,
            "prior_invoice_id": uuid4(),
            "unit_price": money("-1.00"),
            "discount": Percentage.of(5),
        },
        {
            "origin": LineOrigin.PRIOR_INVOICE,
            "prior_invoice_id": uuid4(),
            "unit_price": money("-1.00"),
            "is_material": True,
        },
        {
            "origin": LineOrigin.PRIOR_INVOICE,
            "prior_invoice_id": uuid4(),
            "unit_price": money("-1.00"),
            "outside_works": True,
        },
        # Solo la diferencia de una línea dice con qué cantidad queda.
        {"corrected_quantity": Decimal(10)},
    ],
)
def test_lineas_no_validas(kwargs):
    values = {
        "description": "Trabajo",
        "quantity": Quantity.one(),
        "unit_price": money("1.00"),
    } | kwargs
    with pytest.raises(InvalidLineItemError):
        LineItem(**values)


@pytest.mark.req("RN-F-12")
def test_la_resta_de_una_factura_no_cuenta_para_la_obra():
    prior = LineItem(
        description="A deducir",
        quantity=Quantity.one(),
        unit_price=money("-100.00"),
        origin=LineOrigin.PRIOR_INVOICE,
        prior_invoice_id=InvoiceId(uuid4()),
    )
    assert not prior.counts_for_works
    assert prior.priced_base == money("-100.00")
    assert line("1.00").counts_for_works
    assert not line("1.00", outside_works=True).counts_for_works


# ----------------------------------------------------------- domicilios


@pytest.mark.req("RN-F-06")
@pytest.mark.parametrize(
    ("issuer_address", "recipient_address", "missing"),
    [
        (None, "Calle Mayor 1", ("issuer_address",)),
        ("Calle Mayor 1", None, ("recipient_address",)),
        (None, None, ("issuer_address", "recipient_address")),
    ],
)
def test_sin_domicilio_no_se_emite(issuer_address, recipient_address, missing):
    professional = Professional(
        tenant_id=TENANT,
        name=ISSUER.name,
        tax_id=ISSUER.tax_id,
        address=issuer_address,
        updated_at=NOW,
    )
    customer = Customer(
        id=CUSTOMER,
        tenant_id=TENANT,
        name=RECIPIENT.name,
        tax_id=RECIPIENT.tax_id,
        address=recipient_address,
        created_at=NOW,
    )
    found = missing_to_issue(draft(line("1.00")), professional, customer, issue_date=TODAY)
    assert found == missing
    # Y una parte sin domicilio no existe: ``issue`` no puede recibirla.
    with pytest.raises(InvalidInvoiceError, match=r"^El domicilio"):
        Party(ISSUER.name, ISSUER.tax_id, None)  # type: ignore[arg-type]


@pytest.mark.req("RN-F-06")
def test_la_lista_de_lo_que_falta_junta_factura_emisor_y_destinatario():
    customer = Customer(
        id=CUSTOMER, tenant_id=TENANT, name="Cliente", tax_id=None, address=None, created_at=NOW
    )
    late = draft(line("1.00"), description=None).with_dates(
        operation_date=None, due_date=TODAY - timedelta(1)
    )
    assert missing_to_issue(late, None, customer, issue_date=TODAY) == (
        "description",
        "due_date",
        "issuer_name",
        "issuer_tax_id",
        "issuer_address",
        "recipient_tax_id",
        "recipient_address",
    )


@pytest.mark.req("RN-F-06")
@pytest.mark.req("RN-F-02")
def test_la_emitida_guarda_la_copia_completa_de_las_partes(invoice_emitida):
    assert invoice_emitida.issuer.address == "Calle Mayor 1, 28001 Madrid"
    assert invoice_emitida.recipient.address == "Avenida del Puerto 2, 46021 Valencia"
    with pytest.raises(InvalidInvoiceError, match=r"^Una emitida tiene"):
        dataclasses.replace(invoice_emitida, recipient=None)


# ----------------------------------------------------------- tope de importes


@pytest.mark.req("RN-01")
def test_un_total_por_encima_del_maximo_se_rechaza_al_crear_el_borrador():
    # 20.000.000 € de base caben en Money, pero el total con el 21 % no.
    with pytest.raises(InvalidAmountError):
        draft(line("20000000.00"))
    with pytest.raises(InvalidAmountError):
        draft(line("1.00")).with_lines([line("20000000.00")])
    with pytest.raises(InvalidAmountError):
        draft(line("1.00")).add_line(line("20000000.00"))


@pytest.mark.req("RN-01")
def test_una_suma_de_lineas_por_encima_del_maximo_se_rechaza():
    with pytest.raises(InvalidAmountError):
        draft(line("15000000.00"), line("15000000.00"), treatment=VatTreatment.reverse_charge())
    with pytest.raises(InvalidAmountError):
        line("20000000.00", "2")


@pytest.mark.req("RN-F-05")
def test_con_inversion_cabe_la_base_que_al_21_no_cabria():
    invoice = draft(line("20000000.00"), treatment=VatTreatment.reverse_charge())
    assert invoice.totals.total_amount == money("20000000.00")


# ----------------------------------------------------------- bordes


@pytest.mark.req("RF-FA-01")
def test_la_descripcion_general_se_cambia_en_el_borrador():
    invoice = draft(line("1.00"), description="Reforma de baño")
    assert invoice.with_description("Reforma de cocina").description == "Reforma de cocina"


@pytest.mark.req("RN-F-12")
def test_el_anticipo_es_de_la_cuenta_y_el_cliente_que_lo_crean():
    invoice = advance("6000.00")
    assert (invoice.tenant_id, invoice.customer_id) == (TENANT, CUSTOMER)


@pytest.mark.req("RN-F-12")
def test_la_linea_del_anticipo_no_tiene_origen():
    good = advance("6000.00")
    (only,) = good.lines
    with pytest.raises(InvalidInvoiceError, match=r"^La línea del anticipo"):
        good.with_lines([dataclasses.replace(only, origin=LineOrigin.ADDITIONAL)])


@pytest.mark.req("RF-FA-14")
@pytest.mark.req("RF-FA-15")
def test_vencimientos_el_mismo_dia_de_la_expedicion():
    invoice = issue(
        draft(line("100.00"))
        .with_dates(operation_date=None, due_date=TODAY)
        .with_guarantee(Guarantee(rate=Percentage.of("5"), due_date=TODAY))
    )
    assert invoice.due_date == TODAY
    assert invoice.guarantee is not None
    assert invoice.guarantee.due_date == TODAY


@pytest.mark.req("RN-F-02")
@pytest.mark.parametrize("missing", ["number", "issue_date", "issued_at", "recipient"])
def test_una_emitida_sin_un_dato_de_emision_no_existe(invoice_emitida, missing):
    with pytest.raises(InvalidInvoiceError, match=r"^Una emitida tiene"):
        dataclasses.replace(invoice_emitida, **{missing: None})


@pytest.mark.req("RF-FA-12")
def test_descripcion_de_linea_de_1000_caracteres():
    assert len(line("1.00", description="x" * 1000).description) == 1000


# ------------------------------------------------- edición y bloqueo optimista


def _edited(invoice: Invoice, **changes: Any) -> Invoice:
    content: dict[str, Any] = {
        "customer_id": invoice.customer_id,
        "description": "Cambio de bañera",
        "lines": (line("900.00"),),
        "treatment": REDUCED,
        "recipient_type": RecipientType.PRIVATE,
        "dwelling_over_two_years": True,
        "withholding_rate": None,
        "guarantee": None,
        "operation_date": None,
        "due_date": TODAY,
    }
    return invoice.edit(**(content | changes))


@pytest.mark.req("RF-FA-01")
def test_editar_sustituye_el_contenido_de_una_vez():
    other = CustomerId(uuid4())
    # Al 10 % con una empresa no valdría: los dos datos cambian a la vez.
    edited = _edited(draft(line("1.00")), customer_id=other)

    assert (edited.customer_id, edited.treatment, edited.due_date) == (other, REDUCED, TODAY)
    assert edited.totals.tax == money("90.00")


@pytest.mark.req("RF-FA-03")
def test_el_cliente_de_una_factura_de_presupuesto_no_cambia():
    from_quote = draft(line("1.00"), quote_version_id=QuoteVersionId(uuid4()))
    own = {"recipient_type": None, "dwelling_over_two_years": None}

    assert _edited(from_quote, **own).description == "Cambio de bañera"
    with pytest.raises(InvalidInvoiceError, match=r"^El cliente de una factura"):
        _edited(from_quote, customer_id=CustomerId(uuid4()), **own)


@pytest.mark.req("RN-F-02")
def test_una_emitida_no_se_edita_ni_cambia_de_serie(invoice_emitida):
    with pytest.raises(InvoiceAlreadyIssuedError):
        _edited(invoice_emitida)
    with pytest.raises(InvoiceAlreadyIssuedError):
        invoice_emitida.with_series(Series("A"))


@pytest.mark.req("RF-FA-02")
def test_el_borrador_se_emite_con_la_serie_vigente():
    assert str(issue(draft(line("1.00")).with_series(Series("FK"))).number) == "FK-2026-0001"


@pytest.mark.req("RF-FA-01")
def test_bloqueo_optimista_del_borrador():
    invoice = dataclasses.replace(draft(line("1.00")), lock_version=3)

    invoice.ensure_lock_version(3)
    with pytest.raises(InvoiceModifiedError):
        invoice.ensure_lock_version(2)
    with pytest.raises(InvalidInvoiceError, match=r"^La versión de bloqueo"):
        dataclasses.replace(invoice, lock_version=-1)


@pytest.mark.req("RF-FA-01")
def test_una_factura_tiene_un_maximo_de_lineas():
    many = [line("1.00")] * MAX_INVOICE_LINES
    assert len(draft(*many).lines) == MAX_INVOICE_LINES
    with pytest.raises(InvalidInvoiceError, match=r"^Una factura tiene como mucho"):
        draft(*many, line("1.00"))


@pytest.mark.req("RN-F-02")
def test_un_borrador_no_lleva_el_contacto_del_emisor():
    contact = IssuerContact(trade_name="Reformas Ejemplo")
    with pytest.raises(InvalidInvoiceError, match=r"^Un borrador no tiene"):
        dataclasses.replace(draft(line("1.00")), issuer_contact=contact)
    for invalid in (None, "", "x" * 121):
        with pytest.raises(InvalidInvoiceError):
            IssuerContact(trade_name=invalid)


@pytest.mark.req("RN-F-11")
@pytest.mark.parametrize(("quantity", "valid"), [("0", True), ("10.5", True), ("-1", False)])
def test_la_diferencia_de_una_linea_dice_con_que_cantidad_queda(quantity, valid):
    def difference() -> LineItem:
        return LineItem(
            description="Alicatado: de 12 a 10",
            quantity=Quantity.one(),
            unit_price=money("-64.00"),
            rectifies=RectifiedLine(InvoiceId(uuid4()), 1),
            corrected_quantity=Decimal(quantity),
        )

    if valid:
        assert difference().corrected_quantity == Decimal(quantity)
    else:
        with pytest.raises(InvalidAmountError):
            difference()
