"""Fusión RRF agrupada por documento, k = 60 (ADR-007, RF-CO-04, docs/04 §4.3)."""

from fractions import Fraction
from itertools import pairwise
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.application.search.fusion import RRF_K, ChunkRef, fuse
from kapataz.domain.documents.ids import SourceDocumentId


def _doc(n: int) -> SourceDocumentId:
    return SourceDocumentId(UUID(int=n))


A, B, C, D, E, F = (_doc(n) for n in range(1, 7))


def _ref(document: SourceDocumentId, line: int | None = None) -> ChunkRef:
    """El fragmento del documento (``line`` None) o el de una de sus líneas."""
    return ChunkRef(document, line)


def _ids(result) -> list[SourceDocumentId]:
    return [document.source_document_id for document in result]


@pytest.mark.req("RF-CO-04")
def test_entran_el_que_solo_encuentra_el_texto_y_el_que_solo_encuentran_los_vectores() -> None:
    # El texto encuentra el nombre exacto (A); los vectores, la paráfrasis (B).
    result = fuse([_ref(A)], [_ref(B)])

    assert set(_ids(result)) == {A, B}
    by_id = {document.source_document_id: document for document in result}
    assert (by_id[A].text_rank, by_id[A].vector_rank) == (1, None)
    assert (by_id[B].text_rank, by_id[B].vector_rank) == (None, 1)


@pytest.mark.req("RF-CO-04")
def test_entran_los_dos_aunque_cada_lista_traiga_otros_delante() -> None:
    # A solo en texto, en 3.º; B solo en vectores, en 3.º. Con 5 resultados
    # y 4 documentos, los dos están.
    result = fuse([_ref(C), _ref(D), _ref(A)], [_ref(C), _ref(D), _ref(B)])

    assert _ids(result) == [C, D, A, B]


@pytest.mark.req("RF-CO-04")
def test_puntuacion_rrf_con_k_60() -> None:
    result = fuse([_ref(A), _ref(B)], [_ref(B), _ref(C)])

    scores = {document.source_document_id: document.score for document in result}
    assert RRF_K == 60
    assert scores[A] == Fraction(1, 61)
    assert scores[B] == Fraction(1, 62) + Fraction(1, 61)
    assert scores[C] == Fraction(1, 62)
    # Estar en las dos listas pesa más que ser primero en una.
    assert _ids(result) == [B, A, C]


@pytest.mark.req("RF-CO-04")
def test_agrupa_por_documento_antes_de_fusionar() -> None:
    # A tiene tres líneas en cabeza de la lista de texto: cuenta una vez, en
    # el puesto 1, y B queda en el 2 (no en el 4).
    text = [_ref(A, 0), _ref(A, 3), _ref(A), _ref(B)]

    result = fuse(text, [])

    assert _ids(result) == [A, B]
    assert result[0].score == Fraction(1, 61)
    assert result[1].text_rank == 2
    assert result[1].score == Fraction(1, 62)
    # Los fragmentos del documento, del mejor colocado al peor.
    assert [chunk.line_position for chunk in result[0].chunks] == [0, 3, None]
    assert [chunk.text_rank for chunk in result[0].chunks] == [1, 2, 3]


@pytest.mark.req("RF-CO-04")
def test_fragmentos_de_las_dos_listas_en_el_documento() -> None:
    result = fuse([_ref(A, 2), _ref(B)], [_ref(B, 1), _ref(A), _ref(A, 2), _ref(A, 0)])

    a = next(document for document in result if document.source_document_id == A)
    assert [(c.line_position, c.text_rank, c.vector_rank) for c in a.chunks] == [
        (2, 1, 3),
        (None, None, 2),
        (0, None, 4),
    ]


@pytest.mark.req("RF-CO-04")
def test_a_igual_posicion_primero_el_documento_y_luego_las_lineas_en_orden() -> None:
    # El del documento (1.º en texto) y la línea 1 (1.º en vectores) empatan;
    # la línea 5 es 2.ª en las dos.
    result = fuse([_ref(A), _ref(A, 5)], [_ref(A, 1), _ref(A, 5)])

    assert [c.line_position for c in result[0].chunks] == [None, 1, 5]


@pytest.mark.req("RF-CO-04")
def test_corta_en_el_limite_de_5() -> None:
    text = [_ref(_doc(n)) for n in range(1, 9)]

    result = fuse(text, [])

    assert _ids(result) == [_doc(n) for n in range(1, 6)]
    assert len(fuse(text, [], limit=2)) == 2


@pytest.mark.req("RF-CO-04")
def test_listas_vacias() -> None:
    assert fuse([], []) == ()


@pytest.mark.req("RF-CO-04")
def test_solo_texto_conserva_su_orden() -> None:
    # Sin vectores (modelo caído, SearchMode.TEXT_ONLY) es la lista de texto tal cual.
    result = fuse([_ref(C), _ref(A), _ref(B)], [])

    assert _ids(result) == [C, A, B]


@pytest.mark.req("RF-CO-04")
def test_un_fragmento_repetido_cuenta_en_su_primera_posicion() -> None:
    result = fuse([_ref(A), _ref(B), _ref(A)], [])

    assert _ids(result) == [A, B]
    assert [chunk.text_rank for chunk in result[0].chunks] == [1]


# ------------------------------------------------------------ desempate


@pytest.mark.req("RF-CO-04")
def test_desempate_por_rango_de_texto() -> None:
    # C (1.º en texto, 4.º en vectores) y D (4.º y 1.º) empatan exactamente:
    # 1/61 + 1/64. Mismo mejor rango (1): va antes el mejor en texto.
    # E (2.º y 2.º) suma más que ellos y F (3.º y 3.º), menos.
    text = [_ref(C), _ref(E), _ref(F), _ref(D)]
    vector = [_ref(D), _ref(E), _ref(F), _ref(C)]

    result = fuse(text, vector)

    scores = {document.source_document_id: document.score for document in result}
    assert scores[C] == scores[D] == Fraction(1, 61) + Fraction(1, 64)
    assert _ids(result) == [E, C, D, F]
    # Y no depende del orden en que se le pasen las listas.
    assert _ids(fuse(list(text), list(vector))) == [E, C, D, F]


@pytest.mark.req("RF-CO-04")
def test_empates_de_documentos_que_solo_trae_una_lista() -> None:
    # C (texto, 1.º) y D (vectores, 1.º) empatan con 1/61; A (texto, 2.º) y
    # B (vectores, 2.º), con 1/62. En cada empate, primero el de texto.
    text = [_ref(C), _ref(A)]
    vector = [_ref(D), _ref(B)]

    assert _ids(fuse(text, vector)) == [C, D, A, B]


@pytest.mark.req("RF-CO-04")
def test_desempate_solo_texto_frente_a_solo_vectores() -> None:
    # A solo en texto y B solo en vectores, los dos 1.º: empate exacto. Va
    # primero el que encuentra el texto (nombres exactos).
    assert _ids(fuse([_ref(A)], [_ref(B)])) == [A, B]
    assert _ids(fuse([_ref(B)], [_ref(A)])) == [B, A]


@pytest.mark.req("RF-CO-04")
def test_parametros_no_validos() -> None:
    with pytest.raises(ValueError, match="constante"):
        fuse([], [], k=0)
    with pytest.raises(ValueError, match="resultado"):
        fuse([], [], limit=0)


_REFS = st.lists(
    st.builds(ChunkRef, st.integers(1, 8).map(_doc), st.one_of(st.none(), st.integers(0, 4))),
    max_size=25,
)


@pytest.mark.req("RF-CO-04")
@given(text=_REFS, vector=_REFS, limit=st.integers(1, 10))
def test_propiedades_de_la_fusion(text, vector, limit) -> None:
    result = fuse(text, vector, limit=limit)

    found = {ref.source_document_id for ref in (*text, *vector)}
    # Determinista y sin documentos repetidos.
    assert fuse(text, vector, limit=limit) == result
    assert len(set(_ids(result))) == len(result) == min(limit, len(found))
    # Ordenado por puntuación, de mayor a menor.
    assert all(a.score >= b.score for a, b in pairwise(result))
    # Ningún documento que no esté en ninguna lista; todos los que caben, sí.
    assert set(_ids(result)) <= found
    if len(found) <= limit:
        assert set(_ids(result)) == found
    for document in result:
        expected = sum(
            (Fraction(1, RRF_K + r) for r in (document.text_rank, document.vector_rank) if r),
            start=Fraction(0),
        )
        assert document.score == expected
        assert document.chunks
        assert all(
            chunk.text_rank is not None or chunk.vector_rank is not None
            for chunk in document.chunks
        )
