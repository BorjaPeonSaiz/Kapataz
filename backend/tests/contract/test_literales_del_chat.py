"""Los ``Literal`` de los esquemas del chat y de las propuestas son los valores del dominio.

Como en la ingesta (``test_literales_de_documentos.py``): si el dominio gana
un valor y el esquema no, la respuesta falla o lo pierde; si el esquema gana
uno que el dominio no tiene, el contrato miente.
"""

from typing import get_args

import pytest

from kapataz.api.schemas.chat import (
    ENTITY_KINDS,
    DocumentTypeValue,
    EntityKindValue,
    QuoteStatusValue,
)
from kapataz.api.schemas.pending_actions import PendingActionStatusValue, WriteToolValue
from kapataz.application.agent.references import DocumentType, RefKind
from kapataz.domain.assistant.pending_action import PendingActionStatus
from kapataz.domain.assistant.tools import TOOL_CATALOG, ToolKind
from kapataz.domain.billing.quote import QuoteStatus


@pytest.mark.req("RF-CO-03")
def test_las_clases_de_fuente_y_los_estados_de_presupuesto_son_los_del_dominio():
    assert set(ENTITY_KINDS) == set(RefKind)
    assert set(ENTITY_KINDS.values()) == set(get_args(EntityKindValue))
    assert set(get_args(DocumentTypeValue)) == {kind.value for kind in DocumentType}
    assert set(get_args(QuoteStatusValue)) == {status.value for status in QuoteStatus}


@pytest.mark.req("RN-04")
def test_los_estados_y_las_herramientas_de_las_propuestas_son_los_del_dominio():
    assert set(get_args(PendingActionStatusValue)) == {s.value for s in PendingActionStatus}
    assert set(get_args(WriteToolValue)) == {
        name.value for name, spec in TOOL_CATALOG.items() if spec.kind is ToolKind.WRITE
    }
