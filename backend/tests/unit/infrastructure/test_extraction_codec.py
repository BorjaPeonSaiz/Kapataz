"""Extraction ↔ filas de extraction_fields (ADR-017).

Ida y vuelta exacta y rechazo de datos corruptos.
"""

from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.documents.errors import InvalidExtractionError
from kapataz.domain.documents.extraction import (
    Confidence,
    DocumentKind,
    Extracted,
    ExtractionOrigin,
    FieldLocation,
)
from kapataz.infrastructure.persistence.extraction_codec import (
    CorruptExtractionError,
    FieldRecord,
    from_records,
    to_records,
    value_to_text,
)
from tests.unit.domain.document_factories import (
    ext_line,
    extraction,
    money,
    supplier_extraction,
)
from tests.unit.domain.extraction_truth import load, to_extraction, truth_files

pytestmark = [pytest.mark.req("RF-IN-03"), pytest.mark.req("RF-IN-04")]

# Los 148 documentos sintéticos con extracción (ADR-020): varios tipos de IVA,
# inversión del sujeto pasivo, retenciones, garantías, presupuestos y escaneados.
TRUTHS = [truth for truth in map(load, truth_files()) if truth["extraction"] is not None]


def _roundtrip(original):
    return from_records(
        extraction_id=original.id,
        origin=original.origin.value,
        kind=original.kind.value,
        created_at=original.created_at,
        records=to_records(original),
    )


def test_la_verdad_de_referencia_esta_entera():
    assert len(TRUTHS) == 152


@pytest.mark.parametrize("truth", TRUTHS, ids=lambda truth: truth["id"])
def test_cada_extraccion_sintetica_vuelve_igual(truth):
    original = to_extraction(truth)
    assert _roundtrip(original) == original


def test_conserva_confianza_posicion_y_campos_ausentes():
    base = extraction()
    original = replace(
        base,
        origin=ExtractionOrigin.REVIEW,
        total=Extracted(money("1210.00"), Confidence.MEDIUM, FieldLocation(1, 400, 700, 520, 712)),
        # Ausente con confianza baja: «no he sabido leerlo».
        withholding_amount=Extracted(None, Confidence.LOW),
    )
    records = {record.path: record for record in to_records(original)}

    assert records["total"] == FieldRecord(
        "total", "1210.00", "medium", FieldLocation(1, 400, 700, 520, 712)
    )
    assert records["withholding_amount"] == FieldRecord("withholding_amount", None, "low", None)
    assert records["reverse_charge"].value == "false"
    assert records["issue_date"].value == "2025-03-14"
    assert _roundtrip(original) == original


def test_los_valores_se_guardan_en_texto_canonico():
    assert value_to_text(money("-0.50")) == "-0.50"
    assert value_to_text(Quantity(Decimal("12.500"))) == "12.5"
    assert value_to_text(Quantity(Decimal(100))) == "100"
    assert value_to_text(Percentage(Decimal("21.00"))) == "21"
    assert value_to_text(True) == "true"


def test_un_presupuesto_vuelve_como_presupuesto():
    original = extraction(kind=DocumentKind.QUOTE)
    assert _roundtrip(original).kind is DocumentKind.QUOTE


def _records_with(path: str, value: str | None):
    return [
        replace(record, value=value) if record.path == path else record
        for record in to_records(extraction())
    ]


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("total", "1210.5"),  # importe sin dos decimales
        ("total", "1.210,00"),
        ("total", "-0.00"),
        ("lines[0].quantity", "1.000"),  # decimal con ceros sobrantes
        ("lines[0].discount", "abc"),
        ("issue_date", "14/03/2025"),
        ("reverse_charge", "si"),
    ],
)
def test_un_valor_que_no_es_canonico_es_un_dato_corrupto(path, value):
    original = extraction()
    with pytest.raises(CorruptExtractionError, match=path.replace("[", r"\[").replace("]", r"\]")):
        from_records(
            extraction_id=original.id,
            origin="model",
            kind="factura",
            created_at=original.created_at,
            records=_records_with(path, value),
        )


def test_faltan_o_sobran_campos():
    original = extraction()
    records = to_records(original)
    common: dict[str, Any] = {
        "extraction_id": original.id,
        "origin": "model",
        "kind": "factura",
        "created_at": original.created_at,
    }
    with pytest.raises(CorruptExtractionError, match="Falta el campo total"):
        from_records(**common, records=[r for r in records if r.path != "total"])
    with pytest.raises(CorruptExtractionError, match="no son consecutivas"):
        from_records(
            **common,
            records=[r for r in records if not r.path.startswith("lines[0].")],
        )
    with pytest.raises(CorruptExtractionError, match="campos que no conoce"):
        from_records(**common, records=[*records, FieldRecord("comentario", "x", "high", None)])


# ---------------------------------------------------------------- asunto (Bloque 5, decisión 1)


def test_el_asunto_leido_vuelve_con_su_confianza_y_su_posicion():
    subject = Extracted("Reforma de baño", Confidence.MEDIUM, FieldLocation(1, 40, 180, 300, 192))
    original = extraction(subject=subject)
    records = {record.path: record for record in to_records(original)}

    assert records["subject"] == FieldRecord(
        "subject", "Reforma de baño", "medium", FieldLocation(1, 40, 180, 300, 192)
    )
    assert _roundtrip(original) == original


def test_el_asunto_leido_y_ausente_no_es_un_asunto_sin_leer():
    absent = extraction(subject=Extracted(None, Confidence.HIGH))
    unread = extraction()

    assert _roundtrip(absent).subject == Extracted(None, Confidence.HIGH)
    # Sin fila: las extracciones guardadas antes de la 0014.
    assert "subject" not in {record.path for record in to_records(unread)}
    assert _roundtrip(unread).subject is None


def test_un_asunto_guardado_sin_normalizar_no_se_carga():
    original = extraction(subject=Extracted("Reforma de baño", Confidence.HIGH))
    records = [
        replace(record, value="Reforma  de baño") if record.path == "subject" else record
        for record in to_records(original)
    ]
    with pytest.raises(InvalidExtractionError, match="asunto"):
        from_records(
            extraction_id=original.id,
            origin="model",
            kind="factura",
            created_at=original.created_at,
            records=records,
        )


# ------------------------------------------------------------ documentos de proveedor (Bloque 9b)


def _supplier_with_reference(reference):
    line = ext_line("Cable", "1000", "0.1234", "123.40", unit="m", reference=reference)
    return supplier_extraction(DocumentKind.SUPPLIER_DELIVERY_NOTE, lines=(line,))


def test_el_precio_con_cuatro_decimales_y_la_referencia_vuelven_iguales():
    original = _supplier_with_reference(Extracted("CAB-25", Confidence.MEDIUM))
    records = {record.path: record.value for record in to_records(original)}

    assert records["lines[0].unit_price"] == "0.1234"
    assert records["lines[0].item_reference"] == "CAB-25"
    assert _roundtrip(original) == original


def test_una_referencia_ausente_no_es_una_sin_leer():
    absent = _supplier_with_reference(Extracted(None, Confidence.HIGH))
    unread = _supplier_with_reference(None)

    assert _roundtrip(absent).lines[0].item_reference == Extracted(None, Confidence.HIGH)
    assert "lines[0].item_reference" not in {record.path for record in to_records(unread)}
    assert _roundtrip(unread).lines[0].item_reference is None


@pytest.mark.parametrize("value", ["0.12345", "1.2", "1.200", "0,12", "-0.00"])
def test_un_precio_que_no_es_canonico_es_un_dato_corrupto(value):
    original = _supplier_with_reference(None)
    with pytest.raises(CorruptExtractionError):
        from_records(
            extraction_id=original.id,
            origin="model",
            kind=original.kind.value,
            created_at=original.created_at,
            records=[
                replace(record, value=value) if record.path == "lines[0].unit_price" else record
                for record in to_records(original)
            ],
        )
