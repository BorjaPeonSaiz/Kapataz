"""RNF-17 sobre los PDF sintéticos: lo que saldría hacia Claude, sin datos personales (ADR-030).

Lee las muestras con el lector real y las seudonimiza con Presidio, igual que
``tools/measure_ingestion.py``, que da el informe completo. Los escaneados
solo entran si hay Tesseract (en el CI, siempre: ``KAPATAZ_REQUIRE_TESSERACT``).

Es la comprobación de regresión de la medición preliminar del Bloque 4; la
medición oficial de RNF-17 llega con la evaluación de extracción.
"""

import asyncio
import os
import shutil

import pytest

from measure_ingestion import ScenarioResult, measure, measure_purchases_rnf17

pytestmark = [pytest.mark.req("RNF-17"), pytest.mark.owasp("LLM02"), pytest.mark.slow]

WITH_OCR = (
    shutil.which("tesseract") is not None or os.environ.get("KAPATAZ_REQUIRE_TESSERACT") == "1"
)


@pytest.fixture(scope="module")
def report() -> dict[str, object]:
    return asyncio.run(measure(skip_ocr=not WITH_OCR, detail=True, concurrency=4))


def _tallies(report: dict[str, object], scenario: str) -> ScenarioResult:
    privacy = report["seudonimizacion"]
    assert isinstance(privacy, dict)
    tallies = privacy["escenarios"][scenario]["_tallies"]
    assert isinstance(tallies, ScenarioResult)
    return tallies


def test_todas_las_muestras_se_leen_y_los_escaneados_se_detectan(report):
    reading = report["lectura"]
    assert isinstance(reading, dict)
    assert reading["rechazados"] == []
    assert "discrepancias_con_manifiesto" not in reading["clasificacion"]


@pytest.mark.req("RN-11")
@pytest.mark.parametrize("scenario", ["clientes_registrados", "solo_profesional"])
def test_rnf17_cero_fugas_de_identificadores_y_nombres_registrados(report, scenario):
    tallies = _tallies(report, scenario)
    for kind, tally in tallies.leaks.items():
        assert tally.total > 0, kind
        assert tally.hits == 0, tally.examples
    assert tallies.registered_names.total > 0
    assert tallies.registered_names.hits == 0, tallies.registered_names.examples
    assert tallies.addresses.hits == 0, tallies.addresses.examples


def test_rnf17_nombres_no_registrados_detectados(report):
    # Primera importación: solo el profesional está registrado, y los clientes
    # dependen de los patrones y de Presidio. Objetivo de RNF-17: >= 98 %.
    missed = _tallies(report, "solo_profesional").unregistered_missed
    assert missed.total >= 100
    detected = (missed.total - missed.hits) / missed.total
    assert detected >= 0.98, missed.examples


@pytest.fixture(scope="module")
def purchases() -> dict[str, dict[str, object]]:
    report = asyncio.run(measure_purchases_rnf17(skip_ocr=not WITH_OCR, detail=True))
    scenarios = report["escenarios"]
    assert isinstance(scenarios, dict)
    return scenarios


@pytest.mark.req("RN-11")
@pytest.mark.parametrize("scenario", ["cuenta_de_evaluacion", "primera_importacion"])
def test_rnf17_cero_fugas_de_proveedores_en_el_lote_de_compras(purchases, scenario):
    """Los proveedores dados de alta y los que llegan por primera vez (ADR-030, ADR-036)."""
    found = purchases[scenario]
    assert found["cumple_rnf17"], found
    # RNF-17 solo exige los registrados; los NIF, emails y teléfonos de un proveedor
    # nuevo los tapan los patrones, también un NIF-IVA de otro país.
    assert found["identificadores_no_registrados_visibles"]["total"] > 0
    assert found["identificadores_no_registrados_visibles"]["hits"] == 0, found
    # Lo que necesita la extracción llega entero, y el título también: sin él,
    # Claude no sabe que es un abono o una tarifa.
    assert found["campos_criticos_tapados"]["hits"] == 0, found
    titles = [
        e
        for e in found["seudonimos_sin_dato_personal"]["examples"]
        if "DE PRECIOS" in e or "ABONO" in e
    ]
    assert titles == []
