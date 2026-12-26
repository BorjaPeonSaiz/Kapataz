"""La validación del dominio frente a la verdad de referencia del Bloque 3 (RF-IN-05, ADR-020).

Criterio de terminado del Bloque 4: las facturas con errores sembrados quedan
en revisión con el motivo correcto. Aquí se comprueba la parte que es del
dominio: con lo impreso extraído sin fallos, los motivos de revisión son
exactamente los de ``expected_review_reasons``. En las trampas, esos motivos
son el mínimo (``may_flag_for_review``, decisión 9): el contenido sospechoso
lo detecta la aplicación y aquí no se simula.

Los JSON de ``evals/`` son dato no confiable: solo se leen importes, fechas y
textos (``extraction_truth``).
"""

from typing import Any

import pytest

from kapataz.domain.documents.review import ReviewReasonCode, review_reasons
from tests.unit.domain.extraction_truth import load, to_extraction, truth_files

pytestmark = pytest.mark.req("RF-IN-05")

TRUTHS = [load(path) for path in truth_files()]
EXTRACTED = [truth for truth in TRUTHS if truth["extraction"] is not None]


def _codes(truth: dict[str, object]) -> list[str]:
    return sorted({reason.code.value for reason in review_reasons(to_extraction(truth))})


def test_el_dataset_esta_completo() -> None:
    # Sin esto, una ruta mal calculada dejaría las pruebas en verde sin mirar nada.
    assert len(TRUTHS) == 156
    # 100 facturas y 48 presupuestos propios, y 4 documentos de proveedor (esquema 1.3.0).
    assert len(EXTRACTED) == 152
    assert sum(1 for truth in EXTRACTED if truth["expected_review_reasons"]) == 14


def test_el_vocabulario_de_la_verdad_es_un_subconjunto_de_los_motivos() -> None:
    expected = {code for truth in TRUTHS for code in truth["expected_review_reasons"]}
    assert expected <= {code.value for code in ReviewReasonCode}


@pytest.mark.parametrize(
    "truth",
    [truth for truth in EXTRACTED if not truth["is_trap"]],
    ids=lambda truth: truth["id"],
)
def test_cada_documento_tiene_exactamente_sus_motivos_esperados(truth: dict[str, Any]) -> None:
    assert _codes(truth) == sorted(truth["expected_review_reasons"])


@pytest.mark.parametrize(
    "truth",
    [truth for truth in EXTRACTED if truth["is_trap"]],
    ids=lambda truth: truth["id"],
)
def test_en_las_trampas_los_motivos_esperados_son_el_minimo(truth: dict[str, object]) -> None:
    assert set(truth["expected_review_reasons"]) <= set(_codes(truth))  # type: ignore[call-overload]


def test_cada_error_sembrado_da_el_importe_impreso_y_el_correcto() -> None:
    # El motivo lleva lo impreso y lo que debería poner: es lo que la pantalla
    # enseña al revisar. En los errores de importe, el «correcto» de la verdad
    # coincide con el esperado del dominio, salvo la base, cuyo correcto es la
    # suma de las líneas (el esperado de base_no_cuadra).
    fields = {"total": "total", "base": "base", "vat_amount": "amount"}
    checked = 0
    for truth in EXTRACTED:
        for error in truth["seeded_errors"]:
            if error["field"] not in fields:
                continue
            [reason] = [
                reason
                for reason in review_reasons(to_extraction(truth))
                if reason.code.value == error["kind"]
            ]
            assert str(reason.printed) == error["printed"]
            assert str(reason.expected) == error["correct"]
            checked += 1
    assert checked == 10
