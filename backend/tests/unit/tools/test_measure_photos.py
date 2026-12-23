"""Las reglas de recuento y del umbral de ``measure_photos`` (docs/04 §4.8, RF-IN-10).

Datos escritos para esta prueba: las reglas se fijaron antes de medir y no se
ajustan mirando los resultados.
"""

from pathlib import Path

import pytest

from measure_photos import (
    CriticalField,
    PhotoResult,
    ReadableText,
    Truth,
    critical_fields,
    field_found,
    load_truths,
    propose_threshold,
    real_photos,
    report,
    score,
    select_documents,
)

pytestmark = pytest.mark.req("RF-IN-10")


def _result(confidence: float, *, found: int, readable: int = 4, pages: int = 1) -> PhotoResult:
    names = [f"campo{index}" for index in range(readable)]
    return PhotoResult(
        doc_id="albanil/doc-001",
        variant="buena/leve",
        pages=pages,
        confidences=[confidence],
        readable=names,
        found=names[:found],
        seconds=2.0,
    )


def test_campos_criticos_de_un_tipo_y_de_un_desglose():
    single = critical_fields(
        {
            "number": "F-2025-0002",
            "date": "2025-02-03",
            "issuer": {"tax_id": "12345678Z"},
            "customer": {"tax_id": None},
            "base": "844.77",
            "vat_rate": "21",
            "vat_amount": "177.40",
            "total": "1022.17",
            "vat_breakdown": [{"rate": "21", "base": "844.77", "amount": "177.40"}],
        }
    )
    multiple = critical_fields(
        {
            "number": "F-1",
            "base": None,
            "vat_breakdown": [
                {"rate": "21", "base": "100.00", "amount": "21.00"},
                {"rate": "10", "base": "50.00", "amount": "5.00"},
            ],
        }
    )

    assert [item.name for item in single] == [
        "numero",
        "fecha",
        "nif_emisor",
        "base",
        "tipo_iva",
        "cuota_iva",
        "total",
    ]
    assert [item.name for item in multiple].count("base") == 2
    assert [item.value for item in multiple if item.name == "tipo_iva"] == ["21", "10"]


@pytest.mark.parametrize(
    ("item", "text", "expected"),
    [
        (CriticalField("numero", "texto", "F-2025-0002"), "Factura número: F-2025-0002", True),
        # Espacios, guiones y puntos no cuentan; las letras y las cifras, sí.
        (CriticalField("nif_emisor", "texto", "12345678Z"), "NIF 12.345.678-Z", True),
        (CriticalField("nif_emisor", "texto", "12345678Z"), "NIF 12345678", False),
        (CriticalField("fecha", "fecha", "2025-02-03"), "Fecha: 03/02/2025", True),
        (CriticalField("fecha", "fecha", "2025-02-03"), "Fecha: 3 de febrero de 2025", True),
        (CriticalField("fecha", "fecha", "2025-02-03"), "Fecha: 13 de febrero de 2025", False),
        (CriticalField("total", "importe", "1022.17"), "Total: 1.022,17 €", True),
        (CriticalField("total", "importe", "1022.17"), "Total: 1022,17€", True),
        (CriticalField("total", "importe", "1022.17"), "Total: 1.022,11 €", False),
        (CriticalField("tipo_iva", "tipo", "21"), "IVA 21 %:", True),
        (CriticalField("tipo_iva", "tipo", "21"), "IVA 21%:", True),
        (CriticalField("tipo_iva", "tipo", "21"), "IVA 2l %:", False),
    ],
)
def test_un_campo_se_encuentra_con_sus_formas_impresas(item, text, expected):
    assert field_found(item, ReadableText.of(text)) is expected


def test_un_campo_que_no_esta_en_el_original_no_cuenta_contra_la_foto():
    truth = Truth(
        doc_id="albanil/doc-001",
        professional="albanil",
        layout="tabla_clasica",
        pdf=Path("no-se-lee.pdf"),
        pages=1,
        fields=(
            CriticalField("numero", "texto", "F-1"),
            CriticalField("total", "importe", "10.00"),
        ),
    )

    result = score(
        truth, ReadableText.of("Factura F-1"), None, variant="real", seconds=0.0, rejected=None
    )

    assert result.readable == ["numero"]
    assert result.not_in_original == ["total"]


def test_umbral_con_como_mucho_el_5_por_ciento_de_las_completas_por_debajo():
    complete = [_result(float(value), found=4) for value in range(70, 90)]  # 20 completas
    incomplete = [_result(50.0, found=1), _result(95.0, found=2)]

    # Con 20 completas cabe una por debajo: el umbral es la segunda más baja (71).
    assert propose_threshold(complete + incomplete, max_false=0.05) == 71
    assert propose_threshold(complete[:10], max_false=0.05) == 70
    assert propose_threshold(incomplete, max_false=0.05) is None


def test_la_confianza_de_un_documento_es_la_de_su_pagina_peor():
    result = _result(90.0, found=4, pages=2)
    result.confidences = [92.0, 41.5]

    assert result.confidence == 41.5


def test_el_informe_separa_las_aceptadas_de_las_que_se_repiten():
    results = [_result(float(value), found=4) for value in range(70, 90)]
    results.append(_result(30.0, found=0))
    results.append(_result(85.0, found=2))

    data = report(results)

    split = data["con_el_umbral_propuesto"]
    assert split["umbral"] == 71
    assert split["repite_la_foto"]["fotos"] == 2
    assert split["completas_rechazadas"] == 1
    assert split["incompletas_aceptadas"] == 1
    assert data["tiempo_una_pagina"]["cumple_rnf05"] is True


def test_la_seleccion_es_fija_y_cubre_cada_profesional_y_maquetacion():
    truths = load_truths()

    first = select_documents(truths, seed=20261223, per_group=2)
    again = select_documents(truths, seed=20261223, per_group=2)

    assert first == again
    groups = {(truth.professional, truth.layout) for truth in truths}
    assert len(first) == 2 * len(groups)
    assert {(truth.professional, truth.layout) for truth in first} == groups


def test_fotos_reales_de_una_hoja_o_de_varias_en_orden(tmp_path):
    folder = tmp_path / "albanil"
    folder.mkdir()
    (folder / "doc-001.jpg").write_bytes(b"una")
    for page in (10, 2, 1):
        (folder / f"doc-002-{page}.jpg").write_bytes(f"hoja {page}".encode())
    (folder / "doc-002-nota.txt").write_bytes(b"no es una foto")

    assert real_photos(tmp_path, "albanil/doc-001") == [b"una"]
    assert real_photos(tmp_path, "albanil/doc-002") == [b"hoja 1", b"hoja 2", b"hoja 10"]
    assert real_photos(tmp_path, "albanil/doc-003") == []
