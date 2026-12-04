"""Un fragmento que ya no está no rompe la búsqueda (S5-03, ADR-007).

Con la instantánea única no debería pasar, pero si el detalle no trae un
fragmento de las listas, se omite, y el documento que se queda sin ninguno no
sale. Antes era un ``KeyError``.
"""

from datetime import date
from fractions import Fraction
from uuid import uuid4

import pytest

from kapataz.application.ports.search import ChunkKind
from kapataz.application.search.fusion import ChunkRef, FusedChunk, FusedDocument
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.infrastructure.search.hybrid_postgres_search import _Details, _hit

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.req("RNF-08")]


def _document(*lines: int | None) -> FusedDocument:
    return FusedDocument(
        source_document_id=SourceDocumentId(uuid4()),
        score=Fraction(1, 61),
        text_rank=1,
        vector_rank=None,
        chunks=tuple(
            FusedChunk(line, text_rank=n, vector_rank=None) for n, line in enumerate(lines, 1)
        ),
    )


def _details(content: str, line: int | None) -> _Details:
    return _Details(
        document_kind=DocumentKind.INVOICE,
        kind=ChunkKind.DOCUMENT if line is None else ChunkKind.LINE,
        line_position=line,
        customer_id=CustomerId(uuid4()),
        issue_date=date(2026, 3, 1),
        amount_cents=12_000,
        content=content,
        suspicious=False,
    )


def test_se_omite_el_fragmento_que_falta_y_sigue_el_resto():
    document = _document(None, 2)
    present, missing = uuid4(), uuid4()
    chunk_ids = {
        ChunkRef(document.source_document_id, None): missing,
        ChunkRef(document.source_document_id, 2): present,
    }

    hit = _hit(document, chunk_ids, {present: _details("Cuadro eléctrico", 2)}, {})

    assert hit is not None
    assert [(chunk.line_position, chunk.text) for chunk in hit.chunks] == [(2, "Cuadro eléctrico")]


def test_un_documento_sin_ningun_fragmento_no_sale():
    document = _document(None)
    chunk_ids = {ChunkRef(document.source_document_id, None): uuid4()}

    assert _hit(document, chunk_ids, {}, {}) is None
