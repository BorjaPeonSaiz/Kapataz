"""Tipo de IVA de un borrador de factura y sus avisos (RN-F-13, RF-FA-05, ``docs/08`` §8.4)."""

import pytest

from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.errors import InvalidTaxRateError, MixedVatLinesError
from kapataz.domain.billing.invoice_vat import InvoiceWarning, invoice_vat, invoice_warnings
from kapataz.domain.billing.tax import VatTreatment
from tests.unit.domain.billing_factories import GENERAL, REDUCED, line

WORKS = line("600.00")
MATERIAL = line("390.00", is_material=True)
SOLD = line("500.00", outside_works=True)


@pytest.mark.req("RN-F-13")
@pytest.mark.parametrize(
    ("lines", "recipient", "dwelling", "treatment", "decided"),
    [
        ((WORKS,), RecipientType.PRIVATE, True, REDUCED, True),
        ((WORKS,), RecipientType.RENTED_DWELLING, True, REDUCED, True),
        ((WORKS,), RecipientType.PRIVATE, False, GENERAL, True),
        ((WORKS,), RecipientType.BUSINESS, None, GENERAL, True),
        # Mientras falta un dato, el 21 % es provisional y no hay decisión.
        ((WORKS,), None, None, GENERAL, False),
        ((WORKS,), RecipientType.COMMUNITY, None, GENERAL, False),
        ((WORKS, SOLD), None, None, GENERAL, False),
        # Lo que solo se vende va al 21 % sea quien sea el destinatario.
        ((SOLD,), RecipientType.PRIVATE, True, GENERAL, False),
        ((WORKS, SOLD), RecipientType.BUSINESS, None, GENERAL, True),
        ((), RecipientType.PRIVATE, True, REDUCED, True),
    ],
)
def test_el_tipo_sale_del_destinatario_la_vivienda_y_las_lineas(
    lines, recipient, dwelling, treatment, decided
):
    vat = invoice_vat(lines, recipient, dwelling, reverse_charge=False)

    assert vat.treatment == treatment
    assert (vat.decision is not None) == decided


@pytest.mark.req("RN-F-13")
def test_la_obra_al_10_no_lleva_lineas_de_fuera_de_ella():
    with pytest.raises(MixedVatLinesError):
        invoice_vat((WORKS, SOLD), RecipientType.PRIVATE, True, reverse_charge=False)
    with pytest.raises(MixedVatLinesError):
        invoice_vat((WORKS, SOLD), RecipientType.BUSINESS, None, reverse_charge=True)


@pytest.mark.req("RF-FA-05")
def test_la_inversion_solo_cabe_en_una_obra_para_una_empresa():
    vat = invoice_vat((WORKS,), RecipientType.BUSINESS, None, reverse_charge=True)
    assert vat.treatment == VatTreatment.reverse_charge()

    for lines, recipient, dwelling in (
        ((WORKS,), RecipientType.PRIVATE, True),
        ((WORKS,), None, None),
        ((SOLD,), RecipientType.BUSINESS, None),
    ):
        with pytest.raises(InvalidTaxRateError):
            invoice_vat(lines, recipient, dwelling, reverse_charge=True)


@pytest.mark.req("RN-F-13")
@pytest.mark.parametrize(
    ("lines", "recipient", "warnings"),
    [
        (
            (WORKS, MATERIAL),
            RecipientType.PRIVATE,
            (InvoiceWarning.MATERIAL_NEAR_LIMIT, InvoiceWarning.BANK_PAYMENT_REQUIRED),
        ),
        ((WORKS,), RecipientType.PRIVATE, (InvoiceWarning.BANK_PAYMENT_REQUIRED,)),
        ((MATERIAL,), RecipientType.PRIVATE, (InvoiceWarning.MATERIAL_OVER_LIMIT,)),
        # Con una empresa iría al 21 % aunque no hubiera material.
        ((MATERIAL,), RecipientType.BUSINESS, ()),
    ],
)
def test_avisos_del_borrador(lines, recipient, warnings):
    vat = invoice_vat(lines, recipient, True, reverse_charge=False)

    assert invoice_warnings(vat.treatment, vat.decision) == warnings
