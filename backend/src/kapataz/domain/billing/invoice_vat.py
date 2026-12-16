"""Tipo de IVA de un borrador de factura y avisos que salen de él (RN-F-13, ``docs/08`` §8).

El usuario no elige el tipo: sale del destinatario, la vivienda y las líneas
(``works_vat``). Lo único que elige es la inversión del sujeto pasivo, y solo
con una empresa (RF-FA-05).
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.errors import InvalidTaxRateError, MixedVatLinesError
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from kapataz.domain.billing.works_vat import (
    VatRateReason,
    WorksLine,
    WorksVatDecision,
    decide_works_vat,
    material_share,
    requires_dwelling_age,
    works_treatment,
)

_GENERAL = VatTreatment.taxed(TaxRate.general())


@dataclass(frozen=True, slots=True)
class InvoiceVat:
    """El tratamiento de la factura y la decisión de la obra de la que sale.

    Sin decisión, el 21 % es provisional (faltan el destinatario o la vivienda
    y no se puede emitir) o la factura solo lleva cosas de fuera de la obra.
    """

    treatment: VatTreatment
    decision: WorksVatDecision | None


def works_decision(
    lines: Iterable[WorksLine],
    recipient_type: RecipientType | None,
    dwelling_over_two_years: bool | None,  # noqa: FBT001
) -> WorksVatDecision | None:
    """La decisión del tipo de la obra, o None si aún faltan datos para tomarla."""
    if recipient_type is None or (
        requires_dwelling_age(recipient_type) and dwelling_over_two_years is None
    ):
        return None
    return decide_works_vat(recipient_type, dwelling_over_two_years, material_share(lines))


def is_outside_only(lines: Sequence[LineItem]) -> bool:
    """Una factura solo con lo que no forma parte de la obra: va al 21 % (RN-F-13)."""
    return bool(lines) and all(line.outside_works for line in lines)


def invoice_vat(
    lines: Sequence[LineItem],
    recipient_type: RecipientType | None,
    dwelling_over_two_years: bool | None,  # noqa: FBT001
    *,
    reverse_charge: bool,
) -> InvoiceVat:
    """Tratamiento de una factura completa con esas líneas (RN-F-13).

    Lanza ``MixedVatLinesError`` si la obra no va al 21 % y hay líneas de fuera
    de ella: van en su propia factura.
    """
    if is_outside_only(lines):
        if reverse_charge:
            msg = "Lo que no forma parte de la obra va al 21 %, sin inversión del sujeto pasivo."
            raise InvalidTaxRateError(msg)
        return InvoiceVat(_GENERAL, None)
    decision = works_decision(lines, recipient_type, dwelling_over_two_years)
    if recipient_type is None or decision is None:
        if reverse_charge:
            msg = "La inversión del sujeto pasivo solo cabe con un empresario como destinatario."
            raise InvalidTaxRateError(msg)
        return InvoiceVat(_GENERAL, None)
    treatment = works_treatment(decision, recipient_type, reverse_charge=reverse_charge)
    if treatment != _GENERAL and any(line.outside_works for line in lines):
        msg = "Lo que no forma parte de la obra va al 21 % en su propia factura."
        raise MixedVatLinesError(msg)
    return InvoiceVat(treatment, decision)


class InvoiceWarning(StrEnum):
    """Avisos de un borrador, en el orden en que se enseñan (``docs/08`` §8.4)."""

    MATERIAL_OVER_LIMIT = "material_over_limit"
    MATERIAL_NEAR_LIMIT = "material_near_limit"
    BANK_PAYMENT_REQUIRED = "bank_payment_required"


def invoice_warnings(
    treatment: VatTreatment, decision: WorksVatDecision | None
) -> tuple[InvoiceWarning, ...]:
    """Lo que conviene saber antes de emitir; ninguno de estos impide hacerlo."""
    warnings: list[InvoiceWarning] = []
    if decision is not None:
        # Solo si el material es lo único que impide el 10 %: con una empresa
        # iría al 21 % igualmente.
        if decision.reasons == (VatRateReason.MATERIAL_OVER_LIMIT,):
            warnings.append(InvoiceWarning.MATERIAL_OVER_LIMIT)
        if decision.warn_material_near_limit:
            warnings.append(InvoiceWarning.MATERIAL_NEAR_LIMIT)
    if treatment.rate == TaxRate.reduced():
        warnings.append(InvoiceWarning.BANK_PAYMENT_REQUIRED)
    return tuple(warnings)
