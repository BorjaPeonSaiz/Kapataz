"""El asunto del trabajo en la verdad de referencia (ADR-020, decisión 1 del Bloque 5).

``extraction_from_truth`` (la conversión de ``demo_history`` que comparten el
espacio de demostración y las pruebas del dominio) lee ``extraction.subject``:
sin la clave, «sin leer»; con ``null``, «no está impreso»; con texto, el
asunto con confianza alta. Los JSON de ``evals/`` son dato no confiable:
solo se leen y se validan con el dominio.
"""

from copy import deepcopy
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from demo_history import DemoHistoryError, extraction_from_truth
from kapataz.domain.documents.errors import InvalidExtractionError
from kapataz.domain.documents.extraction import (
    SUBJECT_PATH,
    Confidence,
    Extracted,
    is_subject_text,
)
from kapataz.domain.documents.ids import ExtractionId
from tests.unit.domain.extraction_truth import load, to_extraction, truth_files

pytestmark = [pytest.mark.req("RF-IN-03"), pytest.mark.req("RF-IN-09")]

NOW = datetime(2026, 12, 1, tzinfo=UTC)
TRUTHS = [load(path) for path in truth_files()]
EXTRACTED = [truth for truth in TRUTHS if truth["extraction"] is not None]


def _truth(**printed: Any) -> dict[str, Any]:
    """La primera verdad con extracción, sin asunto y con los cambios de ``printed``."""
    truth = deepcopy(EXTRACTED[0])
    truth["extraction"].pop("subject", None)
    truth["extraction"].update(printed)
    return truth


def _convert(truth: dict[str, Any]):
    return extraction_from_truth(truth, extraction_id=ExtractionId(uuid4()), created_at=NOW)


def test_sin_la_clave_el_asunto_queda_sin_leer():
    extraction = _convert(_truth())

    assert extraction.subject is None
    assert SUBJECT_PATH not in {field.path for field in extraction.fields()}


def test_con_null_el_asunto_no_esta_impreso():
    assert _convert(_truth(subject=None)).subject == Extracted(None, Confidence.HIGH)


def test_con_texto_el_asunto_se_lee_con_confianza_alta():
    extraction = _convert(_truth(subject="Reforma de baño"))

    assert extraction.subject == Extracted("Reforma de baño", Confidence.HIGH)


def test_un_asunto_que_no_es_texto_se_rechaza_sin_ensenar_su_valor():
    with pytest.raises(DemoHistoryError, match="forma esperada en subject") as caught:
        _convert(_truth(subject=["Reforma", 12345]))

    assert "12345" not in str(caught.value)


def test_un_asunto_sin_normalizar_lo_rechaza_el_dominio():
    # La verdad llega ya normalizada; no se arregla en silencio.
    with pytest.raises(InvalidExtractionError):
        _convert(_truth(subject="Reforma  de baño"))


def test_cada_asunto_de_la_verdad_cabe_en_el_dominio_y_llega_tal_cual():
    with_subject = [truth for truth in EXTRACTED if "subject" in truth["extraction"]]

    for truth in with_subject:
        expected = truth["extraction"]["subject"]
        extraction = to_extraction(truth)
        assert extraction.subject == Extracted(expected, Confidence.HIGH), truth["id"]
        assert expected is None or is_subject_text(expected), truth["id"]
