"""Los ``Literal`` de ``api/schemas/documents.py`` son los valores de los enums del dominio (R4-09).

La API no expone entidades del dominio (ADR-002): sus esquemas repiten los
valores como ``Literal`` para que el contrato OpenAPI los enumere. Si el
dominio gana un valor y el esquema no, la respuesta falla al serializar (500);
si el esquema gana uno que el dominio no tiene, el contrato miente. Esta
prueba exige que coincidan.
"""

from enum import StrEnum
from types import NoneType, UnionType
from typing import Any, Literal, Union, get_args, get_origin

import pytest
from pydantic import BaseModel

from kapataz.api.schemas.documents import (
    ConfidenceValue,
    DocumentDetailOut,
    DocumentKindValue,
    DocumentStatusValue,
    ExtractableKindValue,
    ExtractionOut,
    FailureValue,
    OtherKindValue,
    ReviewReasonCodeValue,
    SeverityValue,
    SuspiciousContentOut,
)
from kapataz.domain.documents.extraction import Confidence, DocumentKind, ExtractionOrigin
from kapataz.domain.documents.review import (
    ReviewReasonCode,
    ReviewSeverity,
    SuspiciousContentSource,
)
from kapataz.domain.documents.source_document import (
    DocumentStatus,
    FailureReason,
    OtherDocumentKind,
    TextSource,
)

pytestmark = [pytest.mark.req("RF-IN-05"), pytest.mark.req("RF-IN-06")]


def _literal_values(annotation: Any) -> set[object]:
    """Los valores de un ``Literal``, también dentro de ``Literal[...] | None``."""
    if get_origin(annotation) in (Union, UnionType):
        [literal] = [arg for arg in get_args(annotation) if arg is not NoneType]
        return _literal_values(literal)
    assert get_origin(annotation) is Literal, annotation
    return set(get_args(annotation))


def _field(model: type[BaseModel], name: str) -> Any:
    return model.model_fields[name].annotation


def _values(enum: type[StrEnum], *, without: frozenset[StrEnum] = frozenset()) -> set[object]:
    return {member.value for member in enum if member not in without}


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        pytest.param(DocumentStatusValue, _values(DocumentStatus), id="DocumentStatus"),
        pytest.param(DocumentKindValue, _values(DocumentKind), id="DocumentKind"),
        pytest.param(
            ExtractableKindValue,
            # Solo una factura o un presupuesto tienen extracción (RF-IN-02).
            _values(DocumentKind, without=frozenset({DocumentKind.OTHER})),
            id="DocumentKind-extraible",
        ),
        pytest.param(OtherKindValue, _values(OtherDocumentKind), id="OtherDocumentKind"),
        pytest.param(FailureValue, _values(FailureReason), id="FailureReason"),
        pytest.param(ReviewReasonCodeValue, _values(ReviewReasonCode), id="ReviewReasonCode"),
        pytest.param(SeverityValue, _values(ReviewSeverity), id="ReviewSeverity"),
        pytest.param(ConfidenceValue, _values(Confidence), id="Confidence"),
        pytest.param(
            _field(ExtractionOut, "origin"), _values(ExtractionOrigin), id="ExtractionOrigin"
        ),
        pytest.param(
            _field(SuspiciousContentOut, "source"),
            _values(SuspiciousContentSource),
            id="SuspiciousContentSource",
        ),
        pytest.param(
            _field(DocumentDetailOut, "text_source"), _values(TextSource), id="TextSource"
        ),
    ],
)
def test_el_literal_de_la_api_tiene_los_valores_del_enum(
    annotation: Any, expected: set[object]
) -> None:
    assert _literal_values(annotation) == expected
