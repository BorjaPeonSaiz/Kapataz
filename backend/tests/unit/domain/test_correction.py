"""Preparar rectificativas: qué ha pasado y cómo tenía que ser (``correction``).

RF-FA-04, RN-F-03 y RN-F-13 (``docs/08`` §10.2, ADR-037): cada motivo, la
segunda corrección de una misma factura, el anticipo, la garantía, la subida de
IVA y lo facturado de más en una obra.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.billing.codes import (
    BillingPhase,
    CorrectionType,
    InvoiceType,
    LineOrigin,
    RecipientType,
)
from kapataz.domain.billing.correction import (
    CORRECTION_RULES,
    CorrectionCause,
    CorrectionRequest,
    CorrectLine,
    CorrectVat,
    correction_target,
    prepare_correction,
    prepare_overbilling_correction,
)
from kapataz.domain.billing.errors import (
    CorrectionNotAvailableError,
    InvalidInvoiceError,
    InvoiceNotIssuedError,
    InvoiceSubstitutedError,
)
from kapataz.domain.billing.ids import InvoiceId, QuoteVersionId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Guarantee, Invoice, advance_line
from kapataz.domain.billing.line_item import RectifiedLine
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.phases import (
    CorrectionItem,
    CorrectionProposal,
    PriorPhase,
    RemovedWork,
)
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.tax import VatTreatment
from tests.unit.domain.billing_factories import (
    GENERAL,
    NOW,
    REDUCED,
    draft,
    issue,
    issue_at,
    line,
    money,
    quote_version,
)

DUE = date(2026, 12, 18)
Obstacle = CorrectionNotAvailableError


def correct(
    invoice: Invoice, *others: Invoice, cause: CorrectionCause, quoted=(), **data
) -> CorrectiveInvoice:
    """El borrador que corrige ``invoice``; ``others``, las demás de su grupo."""
    return prepare_correction(
        correction_target(invoice, (invoice, *others)),
        CorrectionRequest(cause=cause, **data),
        new_id=InvoiceId(uuid4()),
        created_at=NOW,
        quoted=quoted,
    )


def quantities(
    position: int, quantity: str | None, price: str, discount: str | None = None
) -> CorrectLine:
    return CorrectLine(
        position=position,
        quantity=None if quantity is None else Quantity.of(quantity),
        unit_price=money(price),
        discount=None if discount is None else Percentage.of(discount),
    )


@pytest.fixture
def invoice() -> Invoice:
    """24 m² a 32,00 € y un plato de ducha de 200,00 €: 968,00 € de base."""
    lines = (
        line("32.00", "24", description="Alicatado de paredes"),
        line("200.00", description="Plato de ducha"),
    )
    return issue_at(draft(*lines), 1, due=DUE)


def advance(gross: str, treatment: VatTreatment = GENERAL) -> Invoice:
    amount = money(gross)
    lines = (advance_line(amount, treatment, "Anticipo de reforma"),)
    version = quote_version()
    invoice = Invoice(
        id=InvoiceId(uuid4()),
        tenant_id=draft().tenant_id,
        customer_id=draft().customer_id,
        series=draft().series,
        treatment=treatment,
        lines=lines,
        created_at=NOW,
        description="Reforma",
        phase_type=BillingPhase.ADVANCE,
        quote_version_id=version.id,
        gross_amount=amount,
    )
    return issue(invoice, version=version)


# ------------------------------------------------------------ por diferencias


@pytest.mark.req("RF-FA-04")
@pytest.mark.req("RN-F-03")
@pytest.mark.parametrize(
    ("cause", "invoice_type"),
    [
        (CorrectionCause.WRONG_AMOUNT, InvoiceType.R4),
        (CorrectionCause.WORK_CHANGED, InvoiceType.R1),
    ],
)
def test_se_dice_el_valor_correcto_y_sale_la_diferencia(invoice, cause, invoice_type):
    fixed = correct(invoice, cause=cause, lines=(quantities(1, "20", "32.00"),))

    (only,) = fixed.lines
    assert only.description == "Alicatado de paredes: de 24 a 20"
    assert only.base == money("-128.00")
    assert only.rectifies == RectifiedLine(invoice.id, 1)
    assert only.corrected_quantity == Decimal(20)
    assert (fixed.invoice_type, fixed.correction_type) == (invoice_type, CorrectionType.DIFFERENCE)
    assert [item.invoice_id for item in fixed.rectified] == [invoice.id]
    assert fixed.rectified[0].rectified_base is None
    assert "F-2026-0001" in fixed.reason
    assert str(fixed.series) == "R"
    assert (fixed.treatment, fixed.recipient_type) == (invoice.treatment, invoice.recipient_type)
    assert fixed.due_date is None


@pytest.mark.req("RF-FA-04")
@pytest.mark.parametrize(
    ("correct_line", "text", "base"),
    [
        (quantities(1, "24", "30.00"), "precio de 32,00 € a 30,00 €", "-48.00"),
        (quantities(1, "24", "32.00", "10"), "descuento", "-76.80"),
        (quantities(1, "10", "30.00"), "queda en 10 a 30,00 €", "-468.00"),
        (quantities(1, None, "32.00"), "no realizado", "-768.00"),
        (quantities(1, "30", "32.00"), "de 24 a 30", "192.00"),
    ],
)
def test_el_texto_dice_que_ha_cambiado(invoice, correct_line, text, base):
    fixed = correct(invoice, cause=CorrectionCause.WRONG_AMOUNT, lines=(correct_line,))
    assert fixed.lines[0].description == f"Alicatado de paredes: {text}"
    assert fixed.lines[0].base == money(base)
    left = Decimal(0) if correct_line.quantity is None else correct_line.quantity.value
    assert fixed.lines[0].corrected_quantity == left


@pytest.mark.req("RN-F-03")
def test_una_segunda_correccion_no_resta_dos_veces(invoice):
    first = issue_at(
        correct(invoice, cause=CorrectionCause.WRONG_AMOUNT, lines=(quantities(1, "20", "32.00"),)),
        2,
    )

    # Ahora resulta que eran 18: solo faltan por quitar 2 m².
    second = correct(
        invoice,
        first,
        cause=CorrectionCause.WRONG_AMOUNT,
        lines=(quantities(1, "18", "32.00"), quantities(2, "1", "200.00")),
    )

    (only,) = second.lines
    assert only.base == money("-64.00")
    assert only.description == "Alicatado de paredes: queda en 18 a 32,00 €"
    target = correction_target(invoice, (invoice, first))
    assert target.line_base_today(1) == money("640.00")
    assert target.net_base == money("840.00")


@pytest.mark.req("RF-FA-04")
def test_sin_diferencia_no_se_crea_nada(invoice):
    for lines in ((), (quantities(1, "24", "32.00"),)):
        with pytest.raises(Obstacle) as error:
            correct(invoice, cause=CorrectionCause.WRONG_AMOUNT, lines=lines)
        assert error.value.reason == Obstacle.NOTHING_TO_CORRECT


@pytest.mark.req("RN-F-03")
def test_no_se_quita_mas_de_lo_facturado(invoice):
    removed = issue_at(correct(invoice, cause=CorrectionCause.NOT_DUE), 2)
    with pytest.raises(Obstacle) as error:
        correct(
            invoice,
            removed,
            cause=CorrectionCause.WRONG_AMOUNT,
            lines=(quantities(1, "1", "-10.00"),),
        )
    assert error.value.reason == Obstacle.EXCEEDS_INVOICED


@pytest.mark.req("RF-FA-04")
def test_datos_que_no_son_de_ese_motivo(invoice):
    with pytest.raises(InvalidInvoiceError, match="no son los de ese motivo"):
        CorrectionRequest(cause=CorrectionCause.NOT_DUE, lines=(quantities(1, "1", "1.00"),))
    with pytest.raises(InvalidInvoiceError, match="no son los de ese motivo"):
        CorrectionRequest(cause=CorrectionCause.WRONG_AMOUNT, line_texts={1: "Otro"})
    with pytest.raises(InvalidInvoiceError, match="no son los de ese motivo"):
        CorrectionRequest(cause=CorrectionCause.WRONG_VAT)
    with pytest.raises(InvalidInvoiceError, match="solo se corrige una vez"):
        CorrectionRequest(
            cause=CorrectionCause.WRONG_AMOUNT,
            lines=(quantities(1, "1", "1.00"), quantities(1, "2", "1.00")),
        )
    for position in (0, 3):
        with pytest.raises(InvalidInvoiceError, match="no es de la factura"):
            correct(
                invoice,
                cause=CorrectionCause.WRONG_AMOUNT,
                lines=(quantities(position, "1", "1.00"),),
            )
    with pytest.raises(InvalidInvoiceError, match="Solo un anticipo"):
        correct(invoice, cause=CorrectionCause.WRONG_AMOUNT, gross_amount=money("1.00"))


# ------------------------------------------------------------ no tenía que existir


@pytest.mark.req("RF-FA-04")
def test_la_que_no_tenia_que_existir_se_quita_entera(invoice):
    adjusted = issue_at(
        correct(invoice, cause=CorrectionCause.WORK_CHANGED, lines=(quantities(1, "20", "32.00"),)),
        2,
    )

    removed = correct(invoice, adjusted, cause=CorrectionCause.NOT_DUE)

    assert [item.base for item in removed.lines] == [money("-640.00"), money("-200.00")]
    assert [item.corrected_quantity for item in removed.lines] == [Decimal(0), Decimal(0)]
    assert removed.invoice_type is InvoiceType.R4
    # Quitada, ya no queda nada que quitar.
    done = issue_at(removed, 3)
    target = correction_target(invoice, (invoice, adjusted, done))
    assert target.net_base.is_zero()
    assert target.obstacle(CorrectionCause.NOT_DUE) == Obstacle.NOTHING_TO_CORRECT


# ------------------------------------------------------------ por sustitución


@pytest.mark.req("RF-FA-04")
@pytest.mark.req("RN-F-03")
def test_un_dato_mal_copia_la_factura_entera(invoice):
    fixed = correct(
        invoice,
        cause=CorrectionCause.WRONG_DATA,
        description="Reforma de cocina",
        line_texts={2: " Plato de resina "},
        reason="El trabajo era otro",
    )

    assert fixed.correction_type is CorrectionType.SUBSTITUTION
    assert fixed.invoice_type is InvoiceType.R4
    assert [item.description for item in fixed.lines] == ["Alicatado de paredes", "Plato de resina"]
    assert fixed.totals.base == invoice.totals.base
    assert (fixed.description, fixed.reason) == ("Reforma de cocina", "El trabajo era otro")
    # Hereda el plazo: corregir un dato no lo alarga.
    assert fixed.due_date == DUE
    (cited,) = fixed.rectified
    assert (cited.rectified_base, cited.rectified_tax) == (
        invoice.totals.base,
        invoice.totals.tax,
    )


@pytest.mark.req("RN-F-03")
def test_al_sustituir_se_citan_tambien_sus_diferencias(invoice):
    adjusted = issue_at(
        correct(invoice, cause=CorrectionCause.WORK_CHANGED, lines=(quantities(1, "20", "32.00"),)),
        2,
    )

    fixed = correct(invoice, adjusted, cause=CorrectionCause.WRONG_DATA)

    assert [item.invoice_id for item in fixed.rectified] == [invoice.id, adjusted.id]
    assert fixed.totals.base == money("840.00")
    assert all(item.rectifies is None for item in fixed.lines)
    assert all(item.corrected_quantity is None for item in fixed.lines)
    assert fixed.net_invoiced.base.is_zero()


@pytest.mark.req("RF-FA-04")
@pytest.mark.req("RN-F-03")
def test_la_que_sustituye_se_corrige_desde_lo_que_dejaron_las_diferencias(invoice):
    adjusted = issue_at(
        correct(invoice, cause=CorrectionCause.WRONG_AMOUNT, lines=(quantities(1, "20", "32.00"),)),
        2,
    )
    new = issue_at(correct(invoice, adjusted, cause=CorrectionCause.WRONG_DATA), 3, due=DUE)
    group = (invoice, adjusted, new)

    # Eran 18: solo faltan por quitar 2 m², no 6 desde los 24 de la original.
    (only,) = correct(
        new, *group[:2], cause=CorrectionCause.WRONG_AMOUNT, lines=(quantities(1, "18", "32.00"),)
    ).lines
    assert only.base == money("-64.00")
    assert only.description == "Alicatado de paredes: queda en 18 a 32,00 €"
    assert correction_target(new, group).line_base_today(1) == money("640.00")

    # Y si la sustituta se vuelve a sustituir, también.
    second = issue_at(correct(new, *group[:2], cause=CorrectionCause.WRONG_DATA), 4, due=DUE)
    later = (*group, second)
    assert correction_target(second, later).line_base_today(1) == money("640.00")
    # Quitarla entera no resta dos veces lo que ya se ajustó.
    removed = correct(second, *group, cause=CorrectionCause.NOT_DUE)
    assert removed.totals.base == money("-840.00")


@pytest.mark.req("RF-FA-04")
def test_una_linea_sin_texto_no_vale(invoice):
    with pytest.raises(InvalidInvoiceError, match="necesita su texto"):
        correct(invoice, cause=CorrectionCause.WRONG_DATA, line_texts={1: "  "})


@pytest.mark.req("RF-FA-04")
def test_que_facturas_se_corrigen(invoice):
    with pytest.raises(InvoiceNotIssuedError):
        correction_target(draft(line("1.00")), ())

    adjusted = issue_at(
        correct(invoice, cause=CorrectionCause.WRONG_AMOUNT, lines=(quantities(1, "20", "32.00"),)),
        2,
    )
    with pytest.raises(Obstacle) as error:
        correction_target(adjusted, (invoice, adjusted))
    assert error.value.reason == Obstacle.DIFFERENCE_CORRECTIVE

    new = issue_at(correct(invoice, adjusted, cause=CorrectionCause.WRONG_DATA), 3, due=DUE)
    group = (invoice, adjusted, new)
    with pytest.raises(InvoiceSubstitutedError) as substituted:
        correction_target(invoice, group)
    assert substituted.value.substituted_by == new.id
    # La que la sustituye sí, y sigue siendo la fase de la original.
    assert correction_target(new, group).phase is BillingPhase.FULL


# ------------------------------------------------------------ garantía y correcciones comunes


@pytest.mark.req("RF-FA-04")
@pytest.mark.req("RF-FA-05")
def test_con_garantia_solo_por_diferencias():
    guarantee = Guarantee(rate=Percentage.of("5"), due_date=date(2027, 12, 1))
    invoice = issue_at(draft(line("1000.00")).with_guarantee(guarantee), 1)
    target = correction_target(invoice, (invoice,))

    assert {cause for cause in CorrectionCause if target.obstacle(cause) is not None} == {
        CorrectionCause.WRONG_DATA,
        CorrectionCause.WRONG_VAT,
    }
    with pytest.raises(Obstacle) as error:
        correct(invoice, cause=CorrectionCause.WRONG_DATA)
    assert error.value.reason == Obstacle.GUARANTEE
    lower = correct(
        invoice, cause=CorrectionCause.WORK_CHANGED, lines=(quantities(1, "1", "900.00"),)
    )
    assert lower.guarantee is None


# ------------------------------------------------------------ el IVA equivocado


def _private(base: str, treatment: VatTreatment = REDUCED) -> Invoice:
    private = draft(
        line(base),
        treatment=treatment,
        recipient_type=RecipientType.PRIVATE,
        dwelling_over_two_years=True,
    )
    return issue_at(private, 1, due=DUE)


@pytest.mark.req("RN-F-13")
@pytest.mark.parametrize("recipient", [RecipientType.PRIVATE, RecipientType.COMMUNITY])
def test_el_iva_no_se_sube_a_quien_no_es_empresario(recipient):
    with pytest.raises(Obstacle) as error:
        correct(
            _private("1000.00"),
            cause=CorrectionCause.WRONG_VAT,
            vat=CorrectVat(recipient_type=recipient, dwelling_over_two_years=False),
        )
    assert error.value.reason == Obstacle.VAT_INCREASE
    assert error.value.extra_vat == money("110.00")


@pytest.mark.req("RN-F-13")
def test_a_una_empresa_si_se_le_corrige_al_alza():
    fixed = correct(
        _private("1000.00"),
        cause=CorrectionCause.WRONG_VAT,
        vat=CorrectVat(recipient_type=RecipientType.BUSINESS, dwelling_over_two_years=None),
    )
    assert (fixed.treatment, fixed.invoice_type) == (GENERAL, InvoiceType.R1)
    assert fixed.correction_type is CorrectionType.SUBSTITUTION
    assert fixed.recipient_type is RecipientType.BUSINESS


@pytest.mark.req("RN-F-13")
def test_se_baja_al_10_y_se_puede_invertir():
    invoice = issue_at(draft(line("1000.00")), 1, due=DUE)
    lower = correct(
        invoice,
        cause=CorrectionCause.WRONG_VAT,
        vat=CorrectVat(recipient_type=RecipientType.PRIVATE, dwelling_over_two_years=True),
    )
    assert lower.totals.total_amount == money("1100.00")
    reverse = correct(
        invoice,
        cause=CorrectionCause.WRONG_VAT,
        vat=CorrectVat(
            recipient_type=RecipientType.BUSINESS,
            dwelling_over_two_years=None,
            reverse_charge=True,
        ),
    )
    assert reverse.treatment.is_reverse_charge


@pytest.mark.req("RN-F-13")
def test_el_mismo_iva_no_corrige_nada_y_falta_la_vivienda():
    same = CorrectVat(recipient_type=RecipientType.PRIVATE, dwelling_over_two_years=True)
    with pytest.raises(Obstacle) as error:
        correct(_private("1000.00"), cause=CorrectionCause.WRONG_VAT, vat=same)
    assert error.value.reason == Obstacle.NOTHING_TO_CORRECT
    with pytest.raises(InvalidInvoiceError, match="más de dos años"):
        correct(
            _private("1000.00"),
            cause=CorrectionCause.WRONG_VAT,
            vat=CorrectVat(recipient_type=RecipientType.PRIVATE, dwelling_over_two_years=None),
        )


@pytest.mark.req("RN-F-13")
def test_marcar_mal_el_material_tambien_es_iva_equivocado():
    # 1.000 € de obra al 21 % porque 500 € iban como material.
    lines = (line("500.00"), line("500.00", is_material=True))
    invoice = issue_at(
        draft(*lines, recipient_type=RecipientType.PRIVATE, dwelling_over_two_years=True), 1
    )
    vat = CorrectVat(
        recipient_type=RecipientType.PRIVATE,
        dwelling_over_two_years=True,
        lines={2: (False, False)},
    )
    fixed = correct(invoice, cause=CorrectionCause.WRONG_VAT, vat=vat)
    assert fixed.treatment == REDUCED
    assert not fixed.lines[1].is_material


# ------------------------------------------------------------ anticipos


@pytest.mark.req("RN-F-12")
@pytest.mark.req("RF-FA-04")
def test_un_anticipo_se_corrige_por_lo_cobrado():
    invoice = advance("1000.00")

    fixed = correct(invoice, cause=CorrectionCause.WRONG_AMOUNT, gross_amount=money("900.00"))

    assert fixed.gross_amount == money("-100.00")
    assert fixed.totals.total_amount == money("-100.00")
    # La segunda parte de lo que hay hoy: 900,00 €.
    first = issue(fixed, 2, version=quote_version(_version_of(invoice)))
    second = correct(
        invoice, first, cause=CorrectionCause.WORK_CHANGED, gross_amount=money("899.99")
    )
    assert second.totals.total_amount == money("-0.01")
    whole = correct(invoice, first, cause=CorrectionCause.NOT_DUE)
    assert whole.totals.total_amount == money("-900.00")


@pytest.mark.req("RN-F-12")
def test_un_dato_mal_en_un_anticipo_conserva_lo_cobrado():
    invoice = advance("999.99", REDUCED)
    fixed = correct(invoice, cause=CorrectionCause.WRONG_DATA, line_texts={1: "Anticipo de cocina"})
    assert fixed.totals.total_amount == money("999.99")
    assert fixed.gross_amount == money("999.99")
    assert fixed.lines[0].description == "Anticipo de cocina"


@pytest.mark.req("RN-F-12")
def test_un_anticipo_necesita_el_importe_correcto():
    invoice = advance("1000.00")
    cause = CorrectionCause.WRONG_AMOUNT
    with pytest.raises(InvalidInvoiceError, match="por el importe cobrado"):
        correct(invoice, cause=cause)
    with pytest.raises(InvalidInvoiceError, match="por el importe cobrado"):
        correct(invoice, cause=cause, gross_amount=money("1"), lines=(quantities(1, "1", "1.00"),))
    with pytest.raises(InvalidInvoiceError, match="negativo"):
        correct(invoice, cause=cause, gross_amount=money("-1"))
    with pytest.raises(Obstacle) as error:
        correct(invoice, cause=cause, gross_amount=money("1000.00"))
    assert error.value.reason == Obstacle.NOTHING_TO_CORRECT


def _version_of(invoice: Invoice) -> QuoteVersionId:
    assert invoice.quote_version_id is not None
    return invoice.quote_version_id


# ------------------------------------------------------------ lo facturado de más


def _phase(invoice: Invoice) -> PriorPhase:
    assert invoice.number is not None
    assert invoice.issue_date is not None
    return PriorPhase(
        invoice_id=invoice.id,
        number=invoice.number,
        issue_date=invoice.issue_date,
        phase_type=(
            BillingPhase.PROGRESS if invoice.gross_amount is None else BillingPhase.ADVANCE
        ),
        base=invoice.totals.base,
        tax=invoice.totals.tax,
        treatment=invoice.treatment,
    )


@pytest.mark.req("RN-F-12")
def test_lo_facturado_de_mas_detalla_lo_que_no_se_ha_hecho():
    first, last = issue_at(draft(line("3000.00")), 1), issue_at(draft(line("4000.00")), 2)
    work = line("5000.00", origin=LineOrigin.QUOTE).quote_line_id
    assert work is not None
    proposal = CorrectionProposal(
        treatment=GENERAL,
        items=(
            CorrectionItem(rectified=_phase(last), base=money("-4000.00")),
            CorrectionItem(rectified=_phase(first), base=money("-1000.00")),
        ),
        removed_works=(
            RemovedWork(
                quote_line_id=work,
                description="Pintura",
                quoted_base=money("5000.00"),
                realized_base=Money.zero(),
            ),
        ),
    )

    fixed = prepare_overbilling_correction(proposal, (first, last), new_id=uuid4, created_at=NOW)

    assert [item.invoice_id for item in fixed.rectified] == [last.id, first.id]
    assert [item.base for item in fixed.lines] == [money("-4000.00"), money("-1000.00")]
    assert fixed.reason == "Trabajos no realizados: Pintura (-5000,00 €)"
    assert (fixed.invoice_type, fixed.gross_amount) == (proposal.invoice_type, None)

    # Corregida junto con otra, ya no se sabe cuánto queda de cada una.
    group = (first, last, issue_at(fixed, 3))
    target = correction_target(first, group)
    for cause in (
        CorrectionCause.NOT_DUE,
        CorrectionCause.WRONG_DATA,
        CorrectionCause.WRONG_VAT,
    ):
        assert target.obstacle(cause) == Obstacle.SHARED_CORRECTION
    assert target.obstacle(CorrectionCause.WRONG_AMOUNT) is None


@pytest.mark.req("RN-F-12")
def test_quitar_un_anticipo_entero_no_deja_un_centimo():
    invoice = advance("999.99", REDUCED)
    proposal = CorrectionProposal(
        treatment=REDUCED,
        items=(CorrectionItem(rectified=_phase(invoice), base=-invoice.totals.base),),
        removed_works=(),
    )
    fixed = prepare_overbilling_correction(proposal, (invoice,), new_id=uuid4, created_at=NOW)
    assert fixed.totals.total_amount == money("-999.99")
    assert fixed.reason == "Se facturó más que el trabajo realizado"


# ------------------------------------------------------------ propiedades

_QUANTITIES = st.integers(min_value=1, max_value=99_999).map(lambda n: f"{n / 1000:.3f}")
_PRICES = st.integers(min_value=1, max_value=99_999).map(lambda n: f"{n // 100}.{n % 100:02d}")
_LINES = st.lists(st.tuples(_QUANTITIES, _PRICES), min_size=1, max_size=4)


@pytest.mark.req("RN-F-03")
@given(_LINES, st.data())
def test_corregir_dos_veces_deja_la_base_correcta(lines, data):
    """Por mucho que se corrija, lo facturado es lo último que se ha dicho."""
    invoice = issue_at(draft(*(line(price, quantity) for quantity, price in lines)), 1)
    group: tuple[Invoice, ...] = (invoice,)
    for sequence in (2, 3):
        right = [data.draw(st.tuples(_QUANTITIES, _PRICES)) for _ in lines]
        wanted = tuple(
            quantities(position, quantity, price)
            for position, (quantity, price) in enumerate(right, start=1)
        )
        try:
            fixed = correct(invoice, *group[1:], cause=CorrectionCause.WRONG_AMOUNT, lines=wanted)
        except Obstacle as error:
            assert error.reason == Obstacle.NOTHING_TO_CORRECT  # noqa: PT017
            continue
        group = (*group, issue_at(fixed, sequence))
        expected = sum_money(line(price, quantity).base for quantity, price in right)
        assert correction_target(invoice, group).net_base == expected


@pytest.mark.req("RF-FA-04")
def test_cada_motivo_tiene_su_regla():
    assert CORRECTION_RULES.keys() == set(CorrectionCause)
    assert all(rule.invoice_type.is_corrective for rule in CORRECTION_RULES.values())
