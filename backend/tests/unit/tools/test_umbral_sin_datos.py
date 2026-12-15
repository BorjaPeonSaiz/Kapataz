"""El barrido del umbral de «no hay datos» de ``measure_retrieval`` (hueco 22, RF-CO-06).

Resultados de búsqueda inventados: dos consultas con relevantes (una paráfrasis
que solo llega por vectores) y una sin relevantes.
"""

from datetime import date
from uuid import UUID

import pytest

from kapataz.application.ports.search import SearchHit, SearchOrigin
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from measure_retrieval import (
    HitEvidence,
    Mode,
    QueryRun,
    kept_documents,
    threshold_evidence,
    threshold_sweep,
)
from retrieval_dataset import Query, QueryKind, Review, Split
from synthetic.model import Trade

pytestmark = pytest.mark.req("RF-CO-06")


def _evidence(document: str, *, by_text: bool, similarity: float | None) -> HitEvidence:
    hit = SearchHit(
        document_id=SourceDocumentId(UUID(int=len(document))),
        origin=SearchOrigin.HISTORICAL,
        document_kind=DocumentKind.INVOICE,
        customer_id=CustomerId(UUID(int=1)),
        issue_date=date(2026, 1, 1),
        score=0.03,
        text_rank=1 if by_text else None,
        vector_rank=None if similarity is None else 1,
        chunks=(),
        vector_similarity=similarity,
    )
    return HitEvidence.of(document, hit)


def _query(query_id: str, relevant: set[str]) -> Query:
    return Query(
        id=query_id,
        split=Split.DEV,
        trade=Trade.BRICKLAYER,
        kind=QueryKind.PARAPHRASE,
        text="consulta inventada",
        rule=None,
        review=Review(),
        relevant=frozenset(relevant),
    )


def _run(*evidence: HitEvidence) -> QueryRun:
    ranked = tuple(item.document for item in evidence)
    return QueryRun(
        ranked={Mode.HYBRID: ranked, Mode.TEXT: (), Mode.VECTOR: ()},
        vector_only_hits=sum(not item.by_text for item in evidence),
        hybrid_ms=None,
        text_ms=0.0,
        embed_ms=None,
        hybrid_evidence=evidence,
    )


QUERIES = (
    _query("q1", {"a", "b"}),
    _query("q2", {"c"}),
    _query("q3", set()),
)
RUNS = (
    _run(
        _evidence("a", by_text=True, similarity=0.10),
        _evidence("b", by_text=False, similarity=0.30),
        _evidence("x", by_text=False, similarity=0.12),
    ),
    _run(_evidence("c", by_text=True, similarity=None)),
    _run(
        _evidence("y", by_text=False, similarity=0.25),
        _evidence("z", by_text=False, similarity=0.18),
    ),
)


def test_lo_que_coincide_por_texto_se_queda_con_cualquier_umbral():
    [first, _, third] = RUNS

    assert kept_documents(first.hybrid_evidence, 0.5) == ("a",)
    assert kept_documents(first.hybrid_evidence, None) == ("a", "b", "x")
    assert kept_documents(third.hybrid_evidence, 0.2) == ("y",)


def test_el_barrido_cuenta_relevantes_perdidos_y_consultas_vacias():
    rows = {row["umbral"]: row for row in threshold_sweep(QUERIES, RUNS, [None, 0.26, 0.31])}

    assert rows[None]["relevantes_perdidos"] == 0
    assert rows[None]["sin_relevantes_vacias"] == 0
    assert rows[None]["recall_at_5"] == 1.0
    # 0,26 vacía la consulta sin relevantes y conserva la paráfrasis (0,30).
    assert rows[0.26]["relevantes_perdidos"] == 0
    assert rows[0.26]["sin_relevantes_vacias"] == 1
    # 0,31 ya pierde la paráfrasis: el recall solo puede bajar.
    assert rows[0.31]["relevantes_perdidos"] == 1
    assert rows[0.31]["recall_at_5"] == pytest.approx(0.75)
    assert rows[0.31]["con_relevantes_vacias"] == 0


def test_la_regla_deja_el_umbral_bajo_la_parafrasis_mas_floja_con_margen():
    evidence = threshold_evidence(QUERIES, RUNS)

    assert evidence["similitud_minima_relevante_solo_vectores"] == 0.3
    assert evidence["umbral_propuesto"] == 0.28
    [no_relevant] = evidence["sin_relevantes"]
    assert no_relevant["similitud_maxima_solo_vectores"] == 0.25
    assert no_relevant["por_texto"] == 0


def test_sin_parafrasis_solo_por_vectores_no_hay_umbral_propuesto():
    evidence = threshold_evidence(QUERIES[1:2], RUNS[1:2])

    assert evidence["umbral_propuesto"] is None
