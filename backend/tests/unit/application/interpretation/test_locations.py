"""Posición de los campos extraídos en el PDF, para resaltarlos en la revisión (RF-IN-06).

Las palabras se colocan a mano: una fila cada 20 puntos y las palabras de
izquierda a derecha, como las daría pdfplumber o el TSV de Tesseract.
"""

from dataclasses import replace
from datetime import date

import pytest

from kapataz.application.interpretation.locations import (
    date_forms,
    locate_fields,
    money_forms,
    number_forms,
)
from kapataz.application.ports.pdf import DocumentPage, DocumentText, TextWord
from kapataz.domain.billing.money import Money
from kapataz.domain.documents.extraction import FieldLocation
from kapataz.domain.documents.source_document import TextSource
from tests.unit.domain.document_factories import (
    ext_line,
    extraction,
    money,
    ok,
    pct,
    vat_row,
)

pytestmark = pytest.mark.req("RF-IN-06")

ROW_HEIGHT = 20
CHAR_WIDTH = 5

INVOICE_ROWS = (
    "FACTURA N.º 2025-0042 Fecha: 14/03/2025",
    "Electricidad Ejemplo NIF: 12345678Z",
    "Calle Mayor 1, 39002 Santander",
    "Cliente: Construcciones Ruiz NIF B12345674",
    "Calle Alta 3, 39001 Santander",
    "Cuadro eléctrico 1 ud 800,00 800,00",
    "Cableado 20 m 10,00 200,00",
    "Base imponible 1.000,00",
    "IVA 21 % 210,00",
    "Total 1.210,00 €",
)


def _words(rows: tuple[str, ...]) -> tuple[TextWord, ...]:
    words = []
    for index, row in enumerate(rows):
        x = 10
        top = 10 + index * ROW_HEIGHT
        for text in row.split():
            width = CHAR_WIDTH * len(text)
            words.append(TextWord(text, x, top, x + width, top + 10))
            x += width + CHAR_WIDTH
    return tuple(words)


def _text(*pages: tuple[str, ...], source: TextSource = TextSource.PDF_TEXT) -> DocumentText:
    return DocumentText(
        tuple(
            DocumentPage(number, "\n".join(rows), source, _words(rows))
            for number, rows in enumerate(pages, start=1)
        )
    )


def _row(location: FieldLocation | None) -> int | None:
    return None if location is None else (location.top - 10) // ROW_HEIGHT


def test_situa_cada_campo_en_su_fila():
    located = locate_fields(extraction(), _text(INVOICE_ROWS))

    rows = {field.path: _row(field.extracted.location) for field in located.fields()}
    assert rows == {
        "issuer.name": 1,
        "issuer.tax_id": 1,
        "issuer.address": 2,
        "customer.name": 3,
        "customer.tax_id": 3,
        "customer.address": 4,
        "number": 0,
        "issue_date": 0,
        "valid_until": None,
        "due_date": None,
        "lines[0].concept": 5,
        "lines[0].quantity": 5,
        "lines[0].unit": 5,
        "lines[0].unit_price": 5,
        "lines[0].discount": None,
        "lines[0].amount": 5,
        # El tipo de una línea no está impreso en la fila: sin caja.
        "lines[0].vat_rate": None,
        "lines[1].concept": 6,
        "lines[1].quantity": 6,
        "lines[1].unit": 6,
        "lines[1].unit_price": 6,
        "lines[1].discount": None,
        "lines[1].amount": 6,
        "lines[1].vat_rate": None,
        "vat_breakdown[0].rate": 8,
        "vat_breakdown[0].base": 7,
        "vat_breakdown[0].amount": 8,
        "reverse_charge": None,
        "withholding_rate": None,
        "withholding_amount": None,
        "guarantee_rate": None,
        "guarantee_amount": None,
        "total": 9,
        "amount_due": 9,
    }
    assert all(
        field.extracted.location is None or field.extracted.location.page == 1
        for field in located.fields()
    )


def test_la_caja_cubre_las_palabras_del_valor():
    located = locate_fields(extraction(), _text(INVOICE_ROWS))

    # «Electricidad Ejemplo»: dos palabras de la fila 1, desde x = 10.
    assert located.issuer.name.location == FieldLocation(1, 10, 30, 10 + 5 * 12 + 5 + 5 * 7, 40)
    # «IVA 21 % 210,00»: en la fila de la cuota basta el número, «21».
    rate = located.vat_breakdown[0].rate.location
    assert rate is not None
    assert (rate.x0, rate.x1) == (10 + 5 * 3 + 5, 10 + 5 * 3 + 5 + 5 * 2)


def test_fuera_de_una_fila_el_porcentaje_lleva_su_signo():
    rows = (*INVOICE_ROWS, "Retención aplicada: 15 %")
    original = extraction(withholding=("15", None))

    located = locate_fields(original, _text(rows))

    rate = located.withholding_rate.location
    assert rate is not None
    # «15» y «%», en dos palabras: la caja cubre las dos.
    start = 10 + 5 * len("Retención") + 5 + 5 * len("aplicada:") + 5
    assert (_row(rate), rate.x0, rate.x1) == (10, start, start + 5 * 2 + 5 + 5)


def test_precio_e_importe_iguales_tienen_cajas_distintas():
    located = locate_fields(extraction(), _text(INVOICE_ROWS))

    line = located.lines[0]
    assert line.unit_price.location is not None
    assert line.amount.location is not None
    # El importe es el último de la fila; el precio, el primero libre.
    assert line.amount.location.x0 > line.unit_price.location.x0


def test_no_cambia_valores_ni_confianzas():
    original = extraction()

    located = locate_fields(original, _text(INVOICE_ROWS))

    for before, after in zip(original.fields(), located.fields(), strict=True):
        assert (before.path, before.extracted.value, before.extracted.confidence) == (
            after.path,
            after.extracted.value,
            after.extracted.confidence,
        )


def test_sin_palabras_devuelve_la_misma_extraccion():
    original = extraction()
    text = DocumentText((DocumentPage(1, "\n".join(INVOICE_ROWS), TextSource.PDF_TEXT),))

    assert locate_fields(original, text) == original


def test_un_valor_que_no_esta_impreso_no_tiene_caja():
    original = extraction(number="F-9999", total="999.99")

    located = locate_fields(original, _text(INVOICE_ROWS))

    assert located.number.location is None
    assert located.total.location is None


def test_un_porcentaje_suelto_fuera_de_una_fila_no_se_situa():
    # «1» aparece en el domicilio, pero sin «%» al lado y sin importe al que anclarlo.
    original = extraction(withholding=("1", None))

    located = locate_fields(original, _text(INVOICE_ROWS))

    assert located.withholding_rate.location is None


def test_retencion_impresa_en_negativo_y_su_tipo_en_la_misma_fila():
    rows = (*INVOICE_ROWS[:-1], "Retención IRPF 15 % -150,00", "Total 1.060,00 €")
    original = extraction(withholding=("15", "150.00"), total="1060.00")

    located = locate_fields(original, _text(rows))

    assert _row(located.withholding_amount.location) == 9
    assert _row(located.withholding_rate.location) == 9
    assert _row(located.total.location) == 10


def test_concepto_partido_con_los_importes_en_la_segunda_fila():
    rows = (
        *INVOICE_ROWS[:5],
        "Demolición de tabique de ladrillo con medios",
        "manuales y carga de escombros 29,25 m² 9,71 284,02",
        *INVOICE_ROWS[7:],
    )
    concept = "Demolición de tabique de ladrillo con medios manuales y carga de escombros"
    original = extraction(
        lines=(ext_line(concept, "29.25", "9.71", "284.02", unit="m²", rate=None),)
    )

    located = locate_fields(original, _text(rows))

    line = located.lines[0]
    concept_box = line.concept.location
    assert concept_box is not None
    assert (_row(concept_box), concept_box.bottom) == (5, 10 + 6 * ROW_HEIGHT + 10)
    assert [_row(f.location) for f in (line.quantity, line.unit, line.unit_price, line.amount)] == [
        6,
        6,
        6,
        6,
    ]


def test_los_totales_en_la_segunda_pagina():
    first, second = INVOICE_ROWS[:7], INVOICE_ROWS[7:]

    located = locate_fields(extraction(), _text(first, second))

    assert located.total.location is not None
    assert located.total.location.page == 2
    assert located.lines[1].amount.location is not None
    assert located.lines[1].amount.location.page == 1


def test_fecha_escrita_en_letra():
    rows = ("Santander, a 14 de marzo de 2025", *INVOICE_ROWS[1:])

    located = locate_fields(extraction(), _text(rows))

    location = located.issue_date.location
    assert location is not None
    assert _row(location) == 0
    assert location.x1 - location.x0 > 5 * len("14demarzode2025")


def test_ocr_igual_que_la_capa_de_texto():
    located = locate_fields(extraction(), _text(INVOICE_ROWS, source=TextSource.OCR))

    assert _row(located.customer.tax_id.location) == 3


def test_el_concepto_de_cada_linea_se_busca_despues_del_anterior():
    rows = (
        *INVOICE_ROWS[:5],
        "Cableado 10 m 10,00 100,00",
        "Cableado 10 m 10,00 100,00",
        *INVOICE_ROWS[7:],
    )
    lines = (
        ext_line("Cableado", "10", "10.00", "100.00", unit="m"),
        ext_line("Cableado", "10", "10.00", "100.00", unit="m"),
    )

    located = locate_fields(
        extraction(lines=lines, rows=(vat_row("21", "200.00", "42.00"),)), _text(rows)
    )

    assert [_row(line.concept.location) for line in located.lines] == [5, 6]
    assert [_row(line.amount.location) for line in located.lines] == [5, 6]


def test_formas_impresas():
    assert {"1.234,56", "1234,56", "1,234.56", "1234.56", "-1.234,56"} <= money_forms(
        money("1234.56")
    )
    assert {"21", "21,0", "21,00", "21.00"} <= number_forms(pct("21").value)
    assert {"10,5", "10,50"} <= number_forms(pct("10.5").value)
    assert "10" not in number_forms(pct("10.5").value)
    assert {"14/03/2025", "14-03-2025", "14.03.2025", "2025-03-14", "14/3/2025"} <= date_forms(
        date(2025, 3, 14)
    )


def test_el_tipo_de_una_linea_en_su_fila():
    rows = (*INVOICE_ROWS[:5], "Cuadro eléctrico 1 ud 800,00 21 800,00", *INVOICE_ROWS[6:])
    lines = (
        replace(ext_line("Cuadro eléctrico", "1", "800.00", "800.00"), vat_rate=ok(pct("21"))),
    )

    located = locate_fields(
        extraction(lines=lines, rows=(vat_row("21", "800.00", "168.00"),), total="968.00"),
        _text(rows),
    )

    assert _row(located.lines[0].vat_rate.location) == 5
    assert located.lines[0].amount.location != located.lines[0].unit_price.location


def test_un_importe_que_no_esta_en_la_fila_de_su_linea_no_se_toma_de_otra():
    rows = (*INVOICE_ROWS[:5], "Cuadro eléctrico", *INVOICE_ROWS[6:])
    located = locate_fields(extraction(), _text(rows))

    assert located.lines[0].concept.location is not None
    assert located.lines[0].amount.location is None
    assert isinstance(located.lines[0].amount.value, Money)


# ------------------------------------------------------------ asunto del trabajo


@pytest.mark.req("RF-IN-03")
def test_el_asunto_se_situa_detras_de_su_etiqueta_sin_incluirla():
    rows = (*INVOICE_ROWS[:5], "Asunto: Reforma eléctrica de cocina.", *INVOICE_ROWS[5:])
    original = extraction(subject=ok("Reforma eléctrica de cocina"))

    located = locate_fields(original, _text(rows))

    box = located.subject.location if located.subject else None
    assert box is not None
    assert _row(box) == 5
    # La etiqueta «Asunto:» y su espacio quedan fuera de la caja.
    assert box.x0 == 10 + CHAR_WIDTH * (len("Asunto:") + 1)


@pytest.mark.req("RF-IN-03")
def test_el_asunto_en_dos_renglones_se_situa_por_su_principio():
    rows = (
        *INVOICE_ROWS[:5],
        "Descripción del trabajo: Renovación completa de la instalación",
        "eléctrica de la vivienda",
        *INVOICE_ROWS[5:],
    )
    subject = "Renovación completa de la instalación eléctrica de la vivienda"
    original = extraction(subject=ok(subject))

    located = locate_fields(original, _text(rows))

    assert located.subject is not None
    assert _row(located.subject.location) == 5


@pytest.mark.req("RF-IN-03")
def test_el_asunto_sin_leer_o_vacio_no_tiene_caja():
    unread = locate_fields(extraction(), _text(INVOICE_ROWS))
    absent = locate_fields(extraction(subject=ok(None)), _text(INVOICE_ROWS))

    assert unread.subject is None
    assert absent.subject == ok(None)
