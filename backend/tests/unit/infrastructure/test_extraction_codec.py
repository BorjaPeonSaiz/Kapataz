"""Extraction ↔ filas de extraction_fields (ADR-017).

Ida y vuelta exacta y rechazo de datos corruptos.
"""

from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from kapataz.domain.billing.quantity import Percentage, Quantity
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
from tests.unit.domain.document_factories import extraction, money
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
    assert len(TRUTHS) == 148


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
