"""ReportLabRenderer: el PDF que sale de verdad, leído con pdfplumber (docs/07 §10, ADR-010)."""

import asyncio
import io
import time
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pdfplumber
import pytest
from PIL import Image

from kapataz.application.ports.pdf_render import (
    CommercialDocument,
    CommercialDocumentKind,
    DocumentCorrection,
    DocumentGuarantee,
    DocumentLine,
    DocumentParty,
    DocumentTaxRow,
    DocumentWithholding,
    PdfRenderError,
)
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.tax import TaxRate
from kapataz.infrastructure.pdf import reportlab_renderer
from kapataz.infrastructure.pdf.reportlab_renderer import (
    DEMO_MARK,
    DRAFT_MARK,
    UNNUMBERED,
    ReportLabRenderer,
)

pytestmark = pytest.mark.req("RF-PR-06")


def line(description: str = "Alicatado", **changes: Any) -> DocumentLine:
    values: dict[str, Any] = {
        "description": description,
        "quantity": Quantity.of("24"),
        "unit": "m²",
        "unit_price": Money.of("32.00"),
        "discount": None,
        "amount": Money.of("768.00"),
    }
    return DocumentLine(**{**values, **changes})


def document(**changes: Any) -> CommercialDocument:
    values: dict[str, Any] = {
        "kind": CommercialDocumentKind.QUOTE,
        "number": "P-2026-0014",
        "issue_date": date(2026, 12, 2),
        "valid_until": date(2027, 1, 1),
        "issuer": DocumentParty(
            name="Reformas Ejemplo S.L.",
            tax_id="B12345674",
            address="Calle Mayor 4, 28001 Madrid",
            phone="600 000 000",
            email="correo@example.com",
        ),
        "recipient": DocumentParty(name="Cliente Ejemplo"),
        "lines": (line(),),
        "base": Money.of("768.00"),
        "tax_rows": (
            DocumentTaxRow(
                rate=TaxRate(Decimal(10)), base=Money.of("768.00"), tax=Money.of("76.80")
            ),
        ),
        "total": Money.of("844.80"),
        "version": 1,
    }
    return CommercialDocument(**{**values, **changes})


def render(doc: CommercialDocument) -> bytes:
    return asyncio.run(ReportLabRenderer().render(doc))


def _level(char: Any) -> bool:
    """Una letra sin girar; lo que no es una letra (filetes, imágenes) también lo es."""
    return "matrix" not in char or char["matrix"][1] == 0


def upright(page: Any) -> str:
    """El texto horizontal de la página, sin las marcas en diagonal."""
    text: str = page.filter(_level).extract_text()
    return text


def texts(doc: CommercialDocument) -> list[str]:
    with pdfplumber.open(io.BytesIO(render(doc))) as pdf:
        return [upright(page) for page in pdf.pages]


def marks(doc: CommercialDocument) -> list[str]:
    """Las letras inclinadas de cada página, en el orden en que se dibujan."""
    with pdfplumber.open(io.BytesIO(render(doc))) as pdf:
        return ["".join(c["text"] for c in page.chars if not _level(c)) for page in pdf.pages]


def test_es_un_a4_con_texto_real_fuentes_incrustadas_y_metadatos():
    with pdfplumber.open(io.BytesIO(render(document(subject="Reforma de baño")))) as pdf:
        page = pdf.pages[0]
        assert (round(page.width), round(page.height)) == (595, 842)
        assert pdf.metadata["Title"] == "Presupuesto P-2026-0014"
        catalog = pdf.doc.catalog
        assert catalog["Lang"] == b"es-ES"
        fonts = {char["fontname"].split("+")[-1] for char in page.chars}
    assert fonts == {"Inter-Regular", "Inter-SemiBold", "Inter-Bold", "Poppins-SemiBold"} | {
        "Poppins-Bold"
    }


def test_la_cabecera_lleva_el_nombre_el_numero_y_las_fechas():
    [text] = texts(document())
    assert "Reformas Ejemplo S.L." in text.splitlines()[0]
    for value in ("PRESUPUESTO", "P-2026-0014", "Fecha: 02/12/2026", "Válido hasta: 01/01/2027"):
        assert value in text
    assert "Versión" not in text


def test_desde_la_version_2_se_imprime_la_version():
    [text] = texts(document(version=2))
    assert "Versión 2" in text
    assert "P-2026-0014 · versión 2 · Página 1 de 1" in text


def test_las_partes_no_pintan_huecos_y_el_asunto_solo_sale_si_existe():
    [text] = texts(document())
    assert "NIF B12345674" in text
    assert "600 000 000 · correo@example.com" in text
    assert text.count("NIF") == 2, "solo el del profesional, en su bloque y en el pie"
    assert "—" not in text
    assert "Asunto" not in text
    assert "Asunto" in texts(document(subject="Reforma"))[0]


def test_sin_datos_del_profesional_no_se_inventa_nada():
    [text] = texts(document(issuer=None))
    assert "DE" not in text.split()
    assert "P-2026-0014 · Página 1 de 1" in text


def test_la_columna_de_descuento_solo_existe_si_hay_alguno():
    assert "Dto." not in texts(document())[0]
    [text] = texts(document(lines=(line(discount=Percentage.of("12.50")), line("Otra"))))
    assert "Dto." in text
    assert "12,5 %" in text


def test_una_linea_sin_precio_de_un_borrador_lo_dice():
    [text] = texts(document(lines=(line(unit_price=None, amount=None),), is_draft=True))
    assert "sin precio" in text


@pytest.mark.req("RN-02")
def test_los_totales_son_los_del_documento_con_una_fila_por_tipo():
    rows = (
        DocumentTaxRow(rate=TaxRate(Decimal(10)), base=Money.of("12000"), tax=Money.of("1200")),
        DocumentTaxRow(rate=TaxRate(Decimal(21)), base=Money.of("100"), tax=Money.of("21")),
    )
    # Un total que no cuadra se imprime tal cual: el PDF no calcula nada.
    doc = document(base=Money.of("12100"), tax_rows=rows, total=Money.of("99999.99"))
    [text] = texts(replace(doc, totals_notes=("Aviso de los dos tipos.",)))
    assert "Base imponible 12.100,00 €" in text
    assert "IVA 10 % sobre 12.000,00 € 1200,00 €" in text
    assert "IVA 21 % sobre 100,00 € 21,00 €" in text
    assert "Total 99.999,99 €" in text
    assert "Aviso de los dos tipos." in text


def test_con_el_iva_pendiente_no_hay_total_con_iva():
    [text] = texts(document(tax_rows=(), total=None, vat_pending=True, is_draft=True))
    assert "IVA por determinar" in text
    assert "Total sin IVA 768,00 €" in text


def test_las_condiciones_conservan_sus_lineas_y_acaban_con_la_validez():
    [text] = texts(document(conditions="Forma de pago: al acabar.\nGarantía de un año."))
    lines = text.splitlines()
    start = lines.index("Condiciones")
    assert lines[start + 1 : start + 4] == [
        "Forma de pago: al acabar.",
        "Garantía de un año.",
        "Este presupuesto es válido hasta el 01/01/2027.",
    ]


def test_muchas_lineas_se_reparten_con_cabecera_pie_y_totales_acompanados():
    for count in range(18, 60):
        pages = texts(document(lines=tuple(line(f"Partida-{n}.") for n in range(count))))
        printed = [word for text in pages for word in text.split() if word.startswith("Partida-")]
        assert printed == [f"Partida-{n}." for n in range(count)]
        for number, text in enumerate(pages, start=1):
            assert f"Página {number} de {len(pages)}" in text
            assert ("Concepto" in text) == ("Partida-" in text)
        with_totals = next(text for text in pages if "Base imponible" in text)
        assert with_totals.count("Partida-") >= 2


def test_un_concepto_muy_largo_se_parte_dentro_de_su_celda_sin_perder_nada():
    words = [f"palabra{n}" for n in range(90)]
    [text, *_] = texts(document(lines=(line(" ".join(words)), line("Última"))))
    assert [word for word in text.split() if word.startswith("palabra")] == words


def test_una_palabra_sin_espacios_no_se_sale_ni_tarda():
    doc = document(lines=tuple(line("W" * 1000) for _ in range(200)))
    start = time.perf_counter()
    content = render(doc)
    assert time.perf_counter() - start < 20, "medir cada prefijo tardaba más de un minuto"
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        letters = [char for char in pdf.pages[1].chars if char["text"] == "W"]
        assert len(letters) == 1000
        assert max(char["x1"] for char in letters) < pdf.pages[1].width / 2 + 60
        assert min(char["top"] for char in letters) > 0
        assert max(char["bottom"] for char in letters) < pdf.pages[1].height - 56


@pytest.mark.owasp("A05")
def test_las_etiquetas_de_un_texto_se_imprimen_tal_cual():
    """Un concepto con marcas de ReportLab no lee ficheros ni sale a la red."""
    attack = "<img src='http://127.0.0.1:1/x.png'/> <b>negrita</b> &amp;"
    [text] = texts(document(subject=attack, conditions=attack, lines=(line(attack),)))
    assert text.replace("\n", " ").count("<b>negrita</b>") == 3


def test_los_nombres_con_otras_letras_se_leen_y_lo_imposible_se_cambia_por_un_interrogante():
    [text] = texts(document(recipient=DocumentParty(name="Ștefan Łukasz 😀 Muñoz")))
    assert "Ștefan Łukasz ? Muñoz" in text


def test_la_marca_de_borrador_solo_en_los_borradores_y_en_todas_las_paginas():
    lines = tuple(line(f"Partida {n}") for n in range(60))
    assert marks(document()) == [""]
    found = marks(document(lines=lines, is_draft=True))
    assert len(found) > 1
    assert set(found) == {DRAFT_MARK}


@pytest.mark.req("RN-13")
@pytest.mark.parametrize("is_draft", [True, False])
def test_la_marca_de_demostracion_entera_dentro_del_papel_y_con_su_banda(is_draft):
    doc = document(is_demo=True, is_draft=is_draft)
    assert marks(doc) == [(DRAFT_MARK if is_draft else "") + DEMO_MARK]
    with pdfplumber.open(io.BytesIO(render(doc))) as pdf:
        page = pdf.pages[0]
        assert DEMO_MARK in upright(page).splitlines()[-1]
        for char in page.chars:
            if not _level(char):
                assert char["x0"] >= 0
                assert char["x1"] <= page.width
                assert char["top"] >= 0
                assert char["bottom"] <= page.height


def test_el_logotipo_ocupa_su_hueco_sin_deformarse_y_sustituye_al_nombre():
    buffer = io.BytesIO()
    Image.new("RGB", (400, 100), "#B04E24").save(buffer, "PNG")
    with pdfplumber.open(io.BytesIO(render(document(logo_png=buffer.getvalue())))) as pdf:
        [image] = pdf.pages[0].images
        width, height = image["x1"] - image["x0"], image["bottom"] - image["top"]
        first = upright(pdf.pages[0]).splitlines()[0]
    assert width == pytest.approx(45 * 72 / 25.4, abs=0.5)
    assert width / height == pytest.approx(4, abs=0.05)
    assert "Reformas" not in first


def invoice(**changes: Any) -> CommercialDocument:
    values: dict[str, Any] = {
        "kind": CommercialDocumentKind.INVOICE,
        "number": "F-2026-0013",
        "version": None,
        "valid_until": None,
        "due_date": date(2027, 1, 2),
        "iban": "ES91 2100 0418 4502 0005 1332",
    }
    return document(**{**values, **changes})


@pytest.mark.req("RF-FA-07")
def test_la_factura_comparte_el_bastidor_con_su_rotulo_y_sin_validez():
    [text] = texts(invoice())
    assert "FACTURA" in text
    assert "Fecha de expedición: 02/12/2026" in text
    assert "Vencimiento: 02/01/2027" in text
    assert "ES91 2100 0418 4502 0005 1332" in text
    assert "válido hasta" not in text.lower()
    assert "Fecha de operación" not in text


@pytest.mark.req("RF-FA-07")
def test_el_borrador_de_una_factura_no_lleva_numero_sino_su_marca():
    doc = invoice(number=None, is_draft=True)
    [text] = texts(doc)
    assert UNNUMBERED in text
    assert "None" not in text
    assert marks(doc) == [DRAFT_MARK]
    with pdfplumber.open(io.BytesIO(render(doc))) as pdf:
        assert pdf.metadata["Title"] == "Factura (borrador)"


@pytest.mark.req("RF-FA-10")
def test_la_fase_y_la_fecha_de_operacion_van_en_la_cabecera():
    [text] = texts(invoice(phase="Anticipo", operation_date=date(2026, 11, 30)))
    assert "Anticipo" in text
    assert "Fecha de operación: 30/11/2026" in text


@pytest.mark.req("RF-FA-05", "RF-FA-15")
def test_la_retencion_y_la_garantia_acaban_en_lo_que_se_paga_ahora():
    [text] = texts(
        invoice(
            withholding=DocumentWithholding(rate=Percentage.of("15"), amount=Money.of("115.20")),
            guarantee=DocumentGuarantee(
                rate=Percentage.of("5"), due_date=date(2027, 12, 16), amount=Money.of("42.24")
            ),
            amount_due=Money.of("687.36"),
        )
    )
    plain = text.replace("\N{THIN SPACE}", " ")
    assert "Retención IRPF 15 %" in plain
    assert "Garantía 5 %, hasta el 16/12/2027" in plain
    assert "A pagar ahora 687,36 €" in plain


@pytest.mark.req("RN-F-05", "RN-F-13")
def test_las_menciones_legales_y_las_notas_de_pago_se_imprimen():
    zero = DocumentTaxRow(rate=None, base=Money.of("768.00"), tax=Money.of("0.00"))
    [text] = texts(
        invoice(
            tax_rows=(zero,),
            total=Money.of("768.00"),
            legal_mentions=("Mención de la inversión.",),
            payment_notes=("Nota de las formas de pago.",),
        )
    )
    assert "Cuota de IVA" in text
    assert "0,00 €" in text
    assert "Mención de la inversión." in text
    assert "Nota de las formas de pago." in text


@pytest.mark.req("RF-FA-04", "RN-F-03")
@pytest.mark.parametrize("substitution", [True, False])
def test_la_rectificativa_cita_lo_que_rectifica(substitution):
    replaced = (Money.of("1000.00"), Money.of("210.00")) if substitution else None
    [text] = texts(
        invoice(
            kind=CommercialDocumentKind.CORRECTIVE_INVOICE,
            number="R-2026-0001",
            correction=DocumentCorrection(
                rectified=(("F-2026-0009", date(2026, 11, 2)),),
                reason="Precio equivocado",
                replaced=replaced,
            ),
        )
    )
    assert "FACTURA RECTIFICATIVA" in text
    assert "Factura F-2026-0009 de 02/11/2026" in text
    assert "Motivo: Precio equivocado" in text
    assert ("por sustitución" in text) is substitution
    assert ("Base rectificada: 1000,00 €. Cuota rectificada: 210,00 €." in text) is substitution


@pytest.mark.req("RF-FA-07")
def test_la_factura_no_lleva_qr_ni_verifactu_y_le_guarda_el_sitio():
    """40 mm libres encima del pie de la primera página, también si está llena."""
    for count in range(1, 45):
        doc = invoice(lines=tuple(line(f"Partida {n}") for n in range(count)))
        with pdfplumber.open(io.BytesIO(render(doc))) as pdf:
            first = pdf.pages[0]
            foot = first.height - 20 * 72 / 25.4
            room = [w for w in first.extract_words() if foot - 40 * 72 / 25.4 < w["bottom"] < foot]
            assert room == [], count
            assert not any(page.images for page in pdf.pages)
            text = "".join(page.extract_text() for page in pdf.pages).lower()
        assert "verifactu" not in text.replace("*", "")


def test_un_fallo_no_filtra_nada_del_documento(monkeypatch):
    def broken(_document: CommercialDocument) -> bytes:
        raise ValueError("Cliente Ejemplo")

    monkeypatch.setattr(reportlab_renderer, "_draw", broken)
    with pytest.raises(PdfRenderError) as caught:
        render(document())
    assert "Cliente" not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
