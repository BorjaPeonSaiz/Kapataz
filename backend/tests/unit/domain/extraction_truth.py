"""Convierte la verdad de referencia del Bloque 3 (``evals/extraction``) en ``Extraction``.

Los JSON son dato de prueba no confiable (ADR-020, ``evals/README.md``): aquí
solo se leen sus campos de importes, fechas y textos para construir objetos del
dominio; ningún texto se interpreta. La conversión es la de
``demo_history.extraction_from_truth``, la misma que carga el espacio de
demostración: cada campo con confianza alta, que es lo que daría un extractor
perfecto, así que la prueba mide solo la validación.

El asunto (``extraction.subject``) llega por la misma conversión: sin la clave
en el JSON, la extracción queda «sin leer» (``subject`` None), y con ``null``,
leída y sin asunto impreso.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from demo_history import TRUTH_DIR, extraction_from_truth
from kapataz.domain.documents.extraction import Extraction
from kapataz.domain.documents.ids import ExtractionId

_CREATED_AT = datetime(2026, 11, 23, tzinfo=UTC)


def truth_files() -> list[Path]:
    return sorted(TRUTH_DIR.glob("*/doc-*.json"))


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def to_extraction(truth: dict[str, Any]) -> Extraction:
    return extraction_from_truth(truth, extraction_id=ExtractionId(uuid4()), created_at=_CREATED_AT)
