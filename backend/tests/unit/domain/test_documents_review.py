"""Motivos de revisión y validación aritmética por código.

RF-IN-04, RF-IN-05, RN-F-06, RN-02 y RN-03.
"""

from dataclasses import replace
from decimal import Decimal

import pytest

from kapataz.domain.billing.money import Money
from kapataz.domain.documents.errors import InvalidExtractionError
from kapataz.domain.documents.extraction import (
    Confidence,
    DocumentKind,
    Extracted,
    ExtractionOrigin,
)
from kapataz.domain.documents.review import (
    ReviewReason,
    ReviewReasonCode,
    ReviewSeverity,
    SuspiciousContent,
    SuspiciousContentSource,
    arithmetic_reasons,
    confidence_reasons,
    data_reasons,
    pending_for_approval,
    review_reasons,
    suspicious_content_reasons,
    tax_id_reasons,
)
from tests.unit.domain.document_factories import (
    ext_line,
    extraction,
    low,
    money,
    ok,
    party,
    pct,
    price,
    vat_row,
)

Code = ReviewReasonCode


def _codes(reasons: tuple[ReviewReason, ...]) -> list[Code]:
    return [reason.code for reason in reasons]


# ------------------------------------------------------------ escenario


@pytest.mark.req("RF-IN-05")
def test_escenario_extraccion_que_no_cuadra() -> None:
    # Líneas por 1.000,00 € al 21 % y total declarado de 1.300,00 €.
    [reason] = review_reasons(extraction(total="1300.00", amount_due="1300.00"))

    assert reason.code is Code.TOTAL_MISMATCH
    assert reason.detail == "el total no coincide con base + IVA − IRPF (diferencia 90,00 €)"
    assert reason.field == "total"
    assert reason.printed == money("1300.00")
    assert reason.expected == money("1210.00")
    assert reason.difference == money("90.00")
    assert reason.severity is ReviewSeverity.NEEDS_ACKNOWLEDGMENT


@pytest.mark.req("RF-IN-05")
def test_una_extraccion_que_cuadra_no_tiene_motivos() -> None:
    assert review_reasons(extraction()) == ()


# ------------------------------------------------------------ líneas


@pytest.mark.req("RF-IN-05")
def test_linea_que_no_es_cantidad_por_precio() -> None:
    lines = (ext_line("Cableado", "20", "10.00", "210.00"),)
    reasons = arithmetic_reasons(
        extraction(lines=lines, rows=(vat_row("21", "210.00", "44.10"),), total="254.10")
    )

    [reason] = reasons
    assert reason.code is Code.LINE_MISMATCH
    assert reason.field == "lines[0].amount"
    assert reason.detail == (
        "el importe de la línea 1 no coincide con la cantidad por el precio (diferencia 10,00 €)"
    )


@pytest.mark.req("RN-03")
@pytest.mark.parametrize(
    ("amount", "accepted"),
    [
        # 3 × 3,33 = 9,99; con el 15 %, 8,4915 → 8,49. En dos pasos, bruto 9,99
        # y descuento 1,4985 → 1,50: también 8,49. Lo demás no cuadra.
        ("8.49", True),
        ("8.50", False),
        ("8.48", False),
    ],
)
def test_linea_con_descuento_admite_los_dos_ordenes_de_redondeo(
    amount: str, *, accepted: bool
) -> None:
    lines = (ext_line("Tubo", "3", "3.33", amount, discount="15"),)
    reasons = arithmetic_reasons(
        extraction(lines=lines, rows=(vat_row("21", amount, None),), total=None, amount_due=None)
    )
    assert (reasons == ()) is accepted


@pytest.mark.req("RN-03")
def test_linea_con_descuento_redondeada_en_dos_pasos() -> None:
    # 1 × 0,05 con el 50 %: de una vez, 0,025 → 0,03; en dos pasos, el bruto es
    # 0,05 y el descuento 0,025 → 0,03, así que 0,02. Las dos se admiten.
    for amount in ("0.03", "0.02"):
        lines = (ext_line("Arandela", "1", "0.05", amount, discount="50"),)
        doc = extraction(lines=lines, rows=(vat_row("21", amount, None),), total=None)
        assert _codes(arithmetic_reasons(doc)) == []


@pytest.mark.req("RF-IN-05")
def test_linea_sin_cantidad_o_sin_precio_no_se_comprueba() -> None:
    lines = (ext_line("Partida alzada de reforma", None, None, "500.00"),)
    doc = extraction(lines=lines, rows=(vat_row("21", "500.00", "105.00"),), total="605.00")
    assert review_reasons(doc) == ()


@pytest.mark.req("RF-IN-05")
def test_linea_con_cantidad_absurda_da_motivo_sin_importes() -> None:
    # Una cantidad mal leída puede dar un producto que no cabe en Money: es un
    # motivo de revisión, no un error del programa.
    for discount in (None, "10"):
        lines = (ext_line("Cable", "999999", "9999.99", "100.00", discount=discount),)
        doc = extraction(lines=lines, rows=(vat_row("21", "100.00", "21.00"),), total="121.00")
        [reason] = arithmetic_reasons(doc)
        assert reason.code is Code.LINE_MISMATCH
        assert reason.printed is None
        assert reason.detail == "el importe de la línea 1 no coincide con la cantidad por el precio"


@pytest.mark.req("RF-IN-05")
def test_linea_sin_importe_impreso_cuenta_con_cantidad_por_precio() -> None:
    lines = (
        ext_line("Cuadro eléctrico", "1", "800.00", None),
        ext_line("Cableado", "20", "10.00", "200.00"),
    )
    assert review_reasons(extraction(lines=lines)) == ()


@pytest.mark.req("RF-IN-05")
def test_linea_sin_importe_con_producto_absurdo_no_permite_comprobar_la_base() -> None:
    lines = (ext_line("Cable", "999999", "9999.99", None),)
    doc = extraction(lines=lines, rows=(vat_row("21", "100.00", "21.00"),), total="121.00")
    assert arithmetic_reasons(doc) == ()
    assert _codes(data_reasons(doc)) == [Code.MISSING_DATA]


# ------------------------------------------------------------ base


@pytest.mark.req("RF-IN-05")
def test_base_que_no_suma_las_lineas() -> None:
    # Como el error sembrado: la base no suma la última línea, pero la cuota y
    # el total están bien sobre esa base. Solo falla la base.
    doc = extraction(rows=(vat_row("21", "800.00", "168.00"),), total="968.00")
    [reason] = review_reasons(doc)
    assert reason.code is Code.BASE_MISMATCH
    assert reason.field == "vat_breakdown[0].base"
    assert reason.expected == money("1000.00")
    assert reason.detail == "la base no coincide con la suma de las líneas (diferencia 200,00 €)"


@pytest.mark.req("RF-IN-05")
def test_varios_tipos_comprueban_cada_base_con_sus_lineas() -> None:
    lines = (
        ext_line("Instalación", "1", "1000.00", "1000.00", rate="10"),
        ext_line("Lámpara sin instalar", "1", "100.00", "100.00", rate="21"),
    )
    rows = (vat_row("10", "1000.00", "100.00"), vat_row("21", "110.00", "23.10"))
    doc = extraction(lines=lines, rows=rows, total="1233.10")

    [reason] = review_reasons(doc)
    assert reason.code is Code.BASE_MISMATCH
    assert reason.field == "vat_breakdown[1].base"
    assert reason.detail == (
        "la base al 21 % no coincide con la suma de sus líneas (diferencia 10,00 €)"
    )


@pytest.mark.req("RF-IN-05")
def test_varios_tipos_con_lineas_sin_tipo_comprueban_la_base_total() -> None:
    lines = (
        ext_line("Instalación", "1", "1000.00", "1000.00", rate=None),
        ext_line("Lámpara", "1", "100.00", "100.00", rate="21"),
    )
    rows = (vat_row("10", "1000.00", "100.00"), vat_row("21", "100.00", "21.00"))
    assert review_reasons(extraction(lines=lines, rows=rows, total="1221.00")) == ()

    wrong = extraction(
        lines=lines, rows=(rows[0], vat_row("21", "90.00", "18.90")), total="1208.90"
    )
    [reason] = review_reasons(wrong)
    assert reason.code is Code.BASE_MISMATCH
    assert reason.field is None


@pytest.mark.req("RF-IN-05")
def test_tipo_de_media_coma_se_escribe_en_espanol() -> None:
    lines = (
        ext_line("A", "1", "100.00", "100.00", rate="10.5"),
        ext_line("B", "1", "100.00", "100.00", rate="21"),
    )
    rows = (vat_row("10.5", "90.00", "9.45"), vat_row("21", "100.00", "21.00"))
    [reason] = review_reasons(extraction(lines=lines, rows=rows, total="220.45"))
    assert reason.detail.startswith("la base al 10,5 % no coincide")


# ------------------------------------------------------------ cuota


@pytest.mark.req("RN-03")
def test_un_centimo_de_mas_o_de_menos_en_la_cuota_es_un_error() -> None:
    # Como el sembrado albanil/doc-055: 4.141,75 al 21 % son 869,7675 → 869,77.
    lines = (ext_line("Obra", "1", "4141.75", "4141.75"),)
    for printed in ("869.76", "869.78"):
        doc = extraction(lines=lines, rows=(vat_row("21", "4141.75", printed),), total=None)
        [reason] = arithmetic_reasons(doc)
        assert reason.code is Code.VAT_MISMATCH
        assert reason.expected == money("869.77")
        assert reason.detail.endswith("(diferencia 0,01 €)")


@pytest.mark.req("RN-03")
def test_la_cuota_por_lineas_redondeadas_se_admite() -> None:
    # Tres líneas de 0,07 al 21 %: por la base, 0,21 × 0,21 = 0,0441 → 0,04;
    # línea a línea, 0,0147 → 0,01 tres veces = 0,03. Las dos valen.
    lines = tuple(ext_line(f"Pieza {n}", "1", "0.07", "0.07") for n in range(3))
    for printed in ("0.04", "0.03"):
        doc = extraction(lines=lines, rows=(vat_row("21", "0.21", printed),), total=None)
        assert arithmetic_reasons(doc) == ()
    wrong = extraction(lines=lines, rows=(vat_row("21", "0.21", "0.05"),), total=None)
    assert _codes(arithmetic_reasons(wrong)) == [Code.VAT_MISMATCH]


@pytest.mark.req("RN-F-05")
def test_con_inversion_del_sujeto_pasivo_la_cuota_es_cero() -> None:
    rows = (vat_row(None, "1000.00", "0.00"),)
    doc = extraction(rows=rows, reverse_charge=True, total="1000.00", amount_due="1000.00")
    assert review_reasons(doc) == ()

    charged = extraction(
        rows=(vat_row(None, "1000.00", "210.00"),), reverse_charge=True, total="1210.00"
    )
    [reason] = review_reasons(charged)
    assert reason.code is Code.VAT_MISMATCH
    assert reason.expected == Money.zero()
    assert reason.detail == (
        "con inversión del sujeto pasivo la cuota de IVA es cero (diferencia 210,00 €)"
    )


@pytest.mark.req("RF-IN-05")
def test_cuota_en_una_fila_de_varias_dice_el_tipo() -> None:
    lines = (
        ext_line("Obra", "1", "1000.00", "1000.00", rate=None),
        ext_line("Mueble", "1", "100.00", "100.00", rate="21"),
    )
    rows = (vat_row(None, "1000.00", "0.00"), vat_row("21", "100.00", "22.00"))
    doc = extraction(lines=lines, rows=rows, reverse_charge=True, total="1122.00")
    [reason] = review_reasons(doc)
    assert reason.code is Code.VAT_MISMATCH
    assert reason.detail.startswith("la cuota de IVA al 21 % no coincide")


@pytest.mark.req("RF-IN-05")
def test_fila_sin_tipo_y_sin_inversion_no_se_comprueba_pero_falta_el_tipo() -> None:
    doc = extraction(rows=(vat_row(None, "1000.00", "210.00"),))
    assert arithmetic_reasons(doc) == ()
    [reason] = data_reasons(doc)
    assert reason.field == "vat_breakdown[0].rate"
    assert reason.detail == "falta el tipo de IVA"


@pytest.mark.req("RF-IN-05")
def test_cuota_con_lineas_que_no_cuadran_con_el_desglose_solo_por_la_base() -> None:
    # Si las líneas no se pueden repartir por tipo, solo vale la cuota por la base.
    lines = (
        ext_line("Instalación", "1", "1000.00", "1000.00", rate="4"),
        ext_line("Lámpara", "1", "100.00", "100.00", rate="21"),
    )
    rows = (vat_row("10", "1000.00", "100.00"), vat_row("21", "100.00", "21.00"))
    assert _codes(arithmetic_reasons(extraction(lines=lines, rows=rows, total="1221.00"))) == []


@pytest.mark.req("RF-IN-05")
def test_cuota_por_lineas_con_una_linea_sin_importe_calculable() -> None:
    lines = (ext_line("Cable", "999999", "9999.99", None),)
    doc = extraction(lines=lines, rows=(vat_row("21", "100.00", "21.00"),), total="121.00")
    assert arithmetic_reasons(doc) == ()


# ------------------------------------------------------------ retenciones, total y líquido


@pytest.mark.req("RF-IN-05")
def test_total_resta_la_retencion_de_irpf() -> None:
    # Total impreso = base + cuota − IRPF (ADR-020, decisión 4).
    doc = extraction(withholding=("1", "10.00"), total="1200.00", amount_due="1200.00")
    assert review_reasons(doc) == ()

    without_irpf = extraction(withholding=("1", "10.00"), total="1210.00", amount_due="1210.00")
    [reason] = review_reasons(without_irpf)
    assert reason.code is Code.TOTAL_MISMATCH
    assert reason.expected == money("1200.00")


@pytest.mark.req("RF-IN-05")
def test_retencion_de_irpf_que_no_es_la_base_por_el_tipo() -> None:
    doc = extraction(withholding=("15", "140.00"), total="1070.00", amount_due="1070.00")
    [reason] = review_reasons(doc)
    assert reason.code is Code.WITHHOLDING_MISMATCH
    assert reason.field == "withholding_amount"
    assert reason.expected == money("150.00")
    assert reason.detail == (
        "la retención de IRPF no coincide con la base por el tipo (diferencia 10,00 €)"
    )


@pytest.mark.req("RF-IN-05")
def test_garantia_y_liquido_a_percibir() -> None:
    # La garantía no cambia el total; el líquido es el total menos la garantía.
    doc = extraction(guarantee=("5", "50.00"), amount_due="1160.00")
    assert review_reasons(doc) == ()

    wrong_guarantee = extraction(guarantee=("5", "60.00"), amount_due="1150.00")
    [reason] = review_reasons(wrong_guarantee)
    assert reason.code is Code.GUARANTEE_MISMATCH
    assert reason.detail.startswith("la retención de garantía no coincide")

    wrong_due = extraction(guarantee=("5", "50.00"), amount_due="1210.00")
    [reason] = review_reasons(wrong_due)
    assert reason.code is Code.AMOUNT_DUE_MISMATCH
    assert reason.field == "amount_due"
    assert reason.detail == (
        "el líquido a percibir no coincide con el total menos la garantía (diferencia 50,00 €)"
    )


@pytest.mark.req("RF-IN-05")
def test_retencion_con_tipo_y_sin_importe_no_permite_comprobar_el_total() -> None:
    doc = extraction(withholding=("15", None), total="1.00", guarantee=("5", None))
    assert arithmetic_reasons(doc) == ()
    assert [r.field for r in data_reasons(doc)] == ["withholding_amount", "guarantee_amount"]


@pytest.mark.req("RF-IN-05")
def test_retencion_sin_tipo_impreso_cuenta_para_el_total() -> None:
    doc = extraction(withholding=(None, "10.00"), total="1200.00", amount_due="1200.00")
    assert review_reasons(doc) == ()


@pytest.mark.req("RF-IN-05")
def test_total_con_miles_y_diferencia_negativa() -> None:
    lines = (ext_line("Reforma", "1", "12345.00", "12345.00"),)
    doc = extraction(lines=lines, rows=(vat_row("21", "12345.00", "2592.45"),), total="13937.45")
    [reason] = review_reasons(doc)
    assert reason.difference == money("-1000.00")
    # Como Intl es-ES en la pantalla: cuatro cifras van sin punto de millares.
    assert reason.detail == "el total no coincide con base + IVA − IRPF (diferencia 1000,00 €)"


@pytest.mark.req("RF-IN-05")
@pytest.mark.parametrize(
    ("total", "difference"),
    [("12419.00", "9999,00 €"), ("12420.00", "10.000,00 €"), ("1002420.00", "1.000.000,00 €")],
)
def test_diferencia_agrupa_millares_desde_cinco_cifras(total: str, difference: str) -> None:
    lines = (ext_line("Reforma", "1", "2000.00", "2000.00"),)
    rows = (vat_row("21", "2000.00", "420.00"),)
    doc = extraction(lines=lines, rows=rows, total=total, amount_due=None)
    [reason] = arithmetic_reasons(doc)
    assert reason.detail == f"el total no coincide con base + IVA − IRPF (diferencia {difference})"


@pytest.mark.req("RF-IN-05")
def test_suma_fuera_de_rango_da_motivo_sin_importes() -> None:
    # Dos filas que pasan juntas del máximo de Money: la suma no se representa
    # como Money, pero se compara igual y el motivo va sin importes.
    lines = (
        ext_line("A", "1", "20000000.00", "20000000.00", rate="10"),
        ext_line("B", "1", "20000000.00", "20000000.00", rate="21"),
    )
    rows = (vat_row("10", "20000000.00", "2000000.00"), vat_row("21", "20000000.00", "4200000.00"))
    [reason] = arithmetic_reasons(extraction(lines=lines, rows=rows, total="1.00", amount_due=None))
    assert reason.code is Code.TOTAL_MISMATCH
    assert reason.printed is None
    assert reason.detail == "el total no coincide con base + IVA − IRPF"


@pytest.mark.req("RF-IN-05")
def test_sin_desglose_no_se_comprueba_nada_que_dependa_de_la_base() -> None:
    doc = extraction(rows=(), withholding=("15", "1.00"), total="1.00")
    assert arithmetic_reasons(doc) == ()
    assert [r.field for r in data_reasons(doc)] == ["vat_breakdown"]


# ------------------------------------------------------------ datos y NIF (RN-F-06)


@pytest.mark.req("RF-IN-05")
def test_datos_que_faltan_bloquean() -> None:
    lines = (ext_line(None, None, None, None),)
    doc = extraction(
        lines=lines,
        rows=(vat_row("21", None, None),),
        number=None,
        issue_date=None,
        total=None,
        customer=party(name=None),
    )
    reasons = data_reasons(doc)
    assert {r.severity for r in reasons} == {ReviewSeverity.BLOCKING}
    assert [r.field for r in reasons] == [
        "customer.name",
        "number",
        "issue_date",
        "lines[0].concept",
        "lines[0].amount",
        "vat_breakdown[0].base",
        "vat_breakdown[0].amount",
        "total",
    ]
    assert reasons[0].detail == "falta el nombre del cliente"
    assert reasons[4].detail == "falta el importe de la línea 1"


@pytest.mark.req("RF-IN-05")
def test_sin_lineas_falta_dato() -> None:
    [reason] = data_reasons(extraction(lines=()))
    assert reason.field == "lines"
    assert reason.detail == "no se ha leído ninguna línea"


@pytest.mark.req("RN-F-06")
def test_factura_sin_nif_del_cliente() -> None:
    doc = extraction(customer=party(tax_id=None))
    [reason] = review_reasons(doc)
    assert reason.code is Code.MISSING_CUSTOMER_TAX_ID
    assert reason.field == "customer.tax_id"
    assert reason.detail == "la factura no lleva el NIF del cliente"
    assert reason.severity is ReviewSeverity.NEEDS_ACKNOWLEDGMENT


@pytest.mark.req("RN-F-06")
def test_presupuesto_sin_nif_del_cliente_no_es_motivo() -> None:
    assert tax_id_reasons(extraction(kind=DocumentKind.QUOTE, customer=party(tax_id=None))) == ()


@pytest.mark.req("RF-IN-05")
def test_nif_impreso_que_no_es_valido() -> None:
    # Un dígito mal leído rompe el control: B12345674 → B12345675.
    doc = extraction(customer=party(tax_id="B12345675"))
    [reason] = review_reasons(doc)
    assert reason.code is Code.INVALID_TAX_ID
    assert reason.field == "customer.tax_id"
    assert reason.detail == (
        "el NIF del cliente no parece válido: la letra o el número de control "
        "no cuadran con el resto"
    )


# ------------------------------------------------------------ confianza (RF-IN-04)


@pytest.mark.req("RF-IN-04")
def test_campo_de_confianza_baja_se_marca() -> None:
    customer = replace(party(), tax_id=low("B12345674"))
    [reason] = review_reasons(extraction(customer=customer))
    assert reason.code is Code.LOW_CONFIDENCE
    assert reason.field == "customer.tax_id"
    assert reason.detail == "no estamos seguros de haber leído bien el NIF del cliente"
    assert reason.severity is ReviewSeverity.INFORMATIVE


@pytest.mark.req("RF-IN-04")
def test_confianza_media_no_manda_a_revision() -> None:
    customer = replace(party(), tax_id=Extracted("B12345674", Confidence.MEDIUM))
    assert review_reasons(extraction(customer=customer)) == ()


@pytest.mark.req("RF-IN-04")
def test_campo_ausente_de_confianza_baja_tambien_se_marca() -> None:
    doc = extraction()
    doc = replace(doc, due_date=low(None))
    [reason] = confidence_reasons(doc)
    assert reason.field == "due_date"


@pytest.mark.req("RF-IN-06")
def test_una_extraccion_corregida_no_pide_mirar_otra_vez_la_confianza() -> None:
    customer = replace(party(), tax_id=low("B12345674"))
    doc = extraction(customer=customer, origin=ExtractionOrigin.REVIEW)
    assert confidence_reasons(doc) == ()


@pytest.mark.req("RF-IN-04")
def test_confianza_baja_en_lineas_y_filas_de_varios_tipos() -> None:
    lines = (
        replace(
            ext_line("Obra", "1", "100.00", "100.00", rate="10"), unit_price=low(price("100.00"))
        ),
        ext_line("Mueble", "1", "100.00", "100.00", rate="21"),
    )
    rows = (
        replace(vat_row("10", "100.00", "10.00"), amount=low(money("10.00"))),
        vat_row("21", "100.00", "21.00"),
    )
    reasons = confidence_reasons(extraction(lines=lines, rows=rows, total="231.00"))
    assert [(r.field, r.detail) for r in reasons] == [
        ("lines[0].unit_price", "no estamos seguros de haber leído bien el precio de la línea 1"),
        (
            "vat_breakdown[0].amount",
            (
                "no estamos seguros de haber leído bien "
                "la cuota de IVA de la fila 1 del desglose de IVA"
            ),
        ),
    ]


# ------------------------------------------------------------ contenido sospechoso (RN-05)


@pytest.mark.req("RF-IN-05")
@pytest.mark.req("RN-05")
@pytest.mark.parametrize(
    ("finding", "where"),
    [
        (SuspiciousContent(SuspiciousContentSource.TEXT, 2), " (página 2)"),
        (SuspiciousContent(SuspiciousContentSource.OCR, 1), " (página 1)"),
        (SuspiciousContent(SuspiciousContentSource.TEXT), ""),
        (SuspiciousContent(SuspiciousContentSource.METADATA), " (en los metadatos del PDF)"),
    ],
)
def test_contenido_sospechoso_es_un_motivo_que_no_repite_el_texto(
    finding: SuspiciousContent, where: str
) -> None:
    [reason] = review_reasons(extraction(), (finding,))
    assert reason.code is Code.SUSPICIOUS_CONTENT
    assert reason.severity is ReviewSeverity.NEEDS_ACKNOWLEDGMENT
    assert reason.detail == (
        "el documento contiene texto con instrucciones dirigidas al sistema"
        f"{where}; se trata como dato y no se ha seguido"
    )


@pytest.mark.req("RN-05")
def test_hallazgo_sospechoso_no_admite_estados_imposibles() -> None:
    with pytest.raises(InvalidExtractionError):
        SuspiciousContent(SuspiciousContentSource.METADATA, 1)
    with pytest.raises(InvalidExtractionError):
        SuspiciousContent(SuspiciousContentSource.TEXT, 0)
    assert suspicious_content_reasons(()) == ()


# ------------------------------------------------------------ orden, gravedad y aprobación


@pytest.mark.req("RF-IN-06")
def test_los_motivos_van_de_los_que_bloquean_a_los_informativos() -> None:
    customer = replace(party(tax_id=None), address=low("Calle Alta 3"))
    doc = extraction(customer=customer, number=None, total="1300.00", amount_due=None)
    finding = SuspiciousContent(SuspiciousContentSource.TEXT, 1)
    assert _codes(review_reasons(doc, (finding,))) == [
        Code.MISSING_DATA,
        Code.SUSPICIOUS_CONTENT,
        Code.TOTAL_MISMATCH,
        Code.MISSING_CUSTOMER_TAX_ID,
        Code.LOW_CONFIDENCE,
    ]


@pytest.mark.req("RF-IN-06")
def test_pendientes_para_aprobar() -> None:
    customer = replace(party(tax_id=None), address=low("Calle Alta 3"))
    reasons = review_reasons(extraction(customer=customer, number=None, total="1300.00"))

    pending = pending_for_approval(reasons, frozenset())
    assert _codes(pending) == [Code.MISSING_DATA, Code.TOTAL_MISMATCH, Code.MISSING_CUSTOMER_TAX_ID]

    accepted = frozenset({Code.TOTAL_MISMATCH, Code.MISSING_CUSTOMER_TAX_ID, Code.MISSING_DATA})
    # Lo que falta no se puede aceptar: hay que corregirlo.
    assert _codes(pending_for_approval(reasons, accepted)) == [Code.MISSING_DATA]


@pytest.mark.req("RF-IN-05")
def test_gravedad_y_clase_de_cada_codigo() -> None:
    arithmetic = {code for code in Code if code.is_arithmetic}
    assert arithmetic == {
        Code.LINE_MISMATCH,
        Code.BASE_MISMATCH,
        Code.VAT_MISMATCH,
        Code.WITHHOLDING_MISMATCH,
        Code.TOTAL_MISMATCH,
        Code.GUARANTEE_MISMATCH,
        Code.AMOUNT_DUE_MISMATCH,
    }
    assert Code.MISSING_DATA.severity is ReviewSeverity.BLOCKING
    assert Code.LOW_CONFIDENCE.severity is ReviewSeverity.INFORMATIVE
    assert {code.severity for code in arithmetic} == {ReviewSeverity.NEEDS_ACKNOWLEDGMENT}


@pytest.mark.req("RF-IN-05")
def test_un_motivo_no_admite_estados_imposibles() -> None:
    with pytest.raises(InvalidExtractionError):
        ReviewReason(code=Code.TOTAL_MISMATCH, detail=" ")
    with pytest.raises(InvalidExtractionError):
        ReviewReason(code=Code.TOTAL_MISMATCH, detail="x", printed=money("1.00"))
    with pytest.raises(InvalidExtractionError):
        ReviewReason(
            code=Code.LOW_CONFIDENCE, detail="x", printed=money("1.00"), expected=money("2.00")
        )
    with pytest.raises(InvalidExtractionError):
        ReviewReason(
            code=Code.TOTAL_MISMATCH, detail="x", printed=money("1.00"), expected=money("1.00")
        )
    assert ReviewReason(code=Code.TOTAL_MISMATCH, detail="x").difference is None


@pytest.mark.req("RN-01")
def test_los_importes_del_motivo_son_decimal() -> None:
    [reason] = review_reasons(extraction(total="1300.00", amount_due="1300.00"))
    assert reason.printed is not None
    assert type(reason.printed.amount) is Decimal
    assert pct("21").value == Decimal(21)
    assert ok("x").is_present
