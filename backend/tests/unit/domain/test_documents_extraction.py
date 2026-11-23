"""Extraction y sus objetos de valor: lo impreso, campo a campo, con su confianza.

RF-IN-03 y RF-IN-04.
"""

from dataclasses import FrozenInstanceError, replace
from datetime import date

import pytest

from kapataz.domain.documents.errors import InvalidExtractionError
from kapataz.domain.documents.extraction import (
    MAX_LINES,
    MAX_TEXT_LENGTH,
    MAX_VAT_ROWS,
    Confidence,
    DocumentKind,
    Extracted,
    ExtractedParty,
    FieldLocation,
)
from tests.unit.domain.document_factories import (
    NOW,
    ext_line,
    extraction,
    ok,
    party,
    pct,
    vat_row,
)


@pytest.mark.req("RF-IN-03")
def test_la_extraccion_recoge_los_campos_de_rf_in_03() -> None:
    paths = [field.path for field in extraction().fields()]
    assert paths == [
        "issuer.name",
        "issuer.tax_id",
        "issuer.address",
        "customer.name",
        "customer.tax_id",
        "customer.address",
        "number",
        "issue_date",
        "valid_until",
        "due_date",
        *[
            f"lines[{i}].{name}"
            for i in range(2)
            for name in (
                "concept",
                "quantity",
                "unit",
                "unit_price",
                "discount",
                "amount",
                "vat_rate",
            )
        ],
        "vat_breakdown[0].rate",
        "vat_breakdown[0].base",
        "vat_breakdown[0].amount",
        "reverse_charge",
        "withholding_rate",
        "withholding_amount",
        "guarantee_rate",
        "guarantee_amount",
        "total",
        "amount_due",
    ]
    assert len(set(paths)) == len(paths)


@pytest.mark.req("RF-IN-04")
def test_cada_campo_lleva_su_confianza() -> None:
    assert {field.extracted.confidence for field in extraction().fields()} == {Confidence.HIGH}


@pytest.mark.req("RF-IN-03")
def test_la_extraccion_es_inmutable() -> None:
    doc = extraction()
    with pytest.raises(FrozenInstanceError):
        doc.total = ok(None)  # type: ignore[misc]


@pytest.mark.req("RF-IN-02")
def test_un_otro_no_tiene_extraccion() -> None:
    with pytest.raises(InvalidExtractionError):
        extraction(kind=DocumentKind.OTHER)


@pytest.mark.req("RF-IN-03")
def test_vencimiento_y_validez_segun_la_clase() -> None:
    with pytest.raises(InvalidExtractionError, match="factura"):
        replace(extraction(), valid_until=ok(date(2025, 4, 1)))
    with pytest.raises(InvalidExtractionError, match="presupuesto"):
        replace(extraction(kind=DocumentKind.QUOTE), due_date=ok(date(2025, 4, 1)))
    invoice = replace(extraction(), due_date=ok(date(2025, 4, 14)))
    quote = replace(extraction(kind=DocumentKind.QUOTE), valid_until=ok(date(2025, 4, 14)))
    assert invoice.due_date.value == quote.valid_until.value


@pytest.mark.req("RF-IN-03")
def test_limites_de_la_extraccion() -> None:
    line = ext_line("Punto de luz", "1", "45.00", "45.00")
    with pytest.raises(InvalidExtractionError):
        extraction(lines=(line,) * (MAX_LINES + 1))
    rows = tuple(vat_row(str(n), "1.00", None) for n in range(MAX_VAT_ROWS + 1))
    with pytest.raises(InvalidExtractionError):
        extraction(rows=rows)
    with pytest.raises(InvalidExtractionError, match="no repite"):
        extraction(rows=(vat_row("21", "1.00", "0.21"), vat_row("21.00", "2.00", "0.42")))
    with pytest.raises(InvalidExtractionError, match="zona horaria"):
        replace(extraction(), created_at=NOW.replace(tzinfo=None))


@pytest.mark.req("RF-IN-03")
@pytest.mark.parametrize("text", ["", " ", " x", "x ", "x" * (MAX_TEXT_LENGTH + 1)])
def test_textos_extraidos_no_validos(text: str) -> None:
    with pytest.raises(InvalidExtractionError):
        extraction(number=text)
    with pytest.raises(InvalidExtractionError):
        ext_line(text, "1", "1.00", "1.00")
    with pytest.raises(InvalidExtractionError):
        party(name=text)


@pytest.mark.req("RF-IN-03")
@pytest.mark.parametrize("tax_id", ["b12345674", "B-12345674", "B 12345674", "ES" + "1" * 19])
def test_el_nif_impreso_llega_normalizado(tax_id: str) -> None:
    with pytest.raises(InvalidExtractionError, match="NIF"):
        party(tax_id=tax_id)


@pytest.mark.req("RF-IN-03")
def test_el_nif_impreso_puede_ser_invalido_o_extranjero() -> None:
    # Se guarda lo impreso: la revisión dirá si es un NIF español válido.
    assert party(tax_id="B12345675").tax_id.value == "B12345675"
    assert party(tax_id="FR12345678901").tax_id.value == "FR12345678901"


@pytest.mark.req("RF-IN-03")
def test_el_historico_admite_tipos_de_iva_que_la_app_no_emite() -> None:
    # Un 18 % de años anteriores se guarda tal cual (RN-F-13: el histórico
    # conserva sus facturas como son).
    row = vat_row("18", "100.00", "18.00")
    assert row.rate.value == pct("18")


@pytest.mark.req("RF-IN-06")
def test_posicion_del_campo_en_el_pdf() -> None:
    location = FieldLocation(page=1, x0=10, top=20, x1=110, bottom=32)
    field = Extracted("B12345674", Confidence.HIGH, location)
    assert field.location == location
    assert field.is_present
    with pytest.raises(InvalidExtractionError, match="sin valor"):
        Extracted(None, Confidence.LOW, location)


@pytest.mark.req("RF-IN-06")
@pytest.mark.parametrize(
    ("page", "x0", "top", "x1", "bottom"),
    [(0, 0, 0, 1, 1), (1, 5, 0, 5, 1), (1, 0, 5, 1, 5), (1, -1, 0, 1, 1), (1, 0, -1, 1, 1)],
)
def test_posicion_imposible(page: int, x0: int, top: int, x1: int, bottom: int) -> None:
    with pytest.raises(InvalidExtractionError):
        FieldLocation(page=page, x0=x0, top=top, x1=x1, bottom=bottom)


@pytest.mark.req("RF-IN-04")
def test_un_campo_ausente_no_esta_presente() -> None:
    party_without_nif = ExtractedParty(
        name=ok("Construcciones Ruiz"),
        tax_id=Extracted(None, Confidence.HIGH),
        address=Extracted(None, Confidence.LOW),
    )
    assert not party_without_nif.tax_id.is_present
    assert party_without_nif.address.confidence is Confidence.LOW
