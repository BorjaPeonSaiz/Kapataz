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

from measure_ingestion import ScenarioResult, measure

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
