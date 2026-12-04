"""Fusión RRF de la búsqueda de texto y la vectorial, agrupada por documento (ADR-007).

Reciprocal Rank Fusion (Cormack, Clarke y Büttcher, 2009), con k = 60 fijado
antes de medir (Borja, 01/12/2026; docs/04 §4.3):

1. **Agrupar por documento** cada lista por separado. La lista llega ordenada
   por fragmentos, del mejor al peor; el rango de un documento en esa lista es
   la posición (desde 1) de su mejor fragmento entre los documentos
   distintos. Así un documento con diez líneas parecidas no ocupa diez
   puestos ni suma diez veces: la unidad de relevancia es el documento.
2. **Fusionar:** puntuación = Σ 1 / (k + rango) sobre las listas en las que
   aparece. Un documento que solo encuentra una de las dos búsquedas entra
   igual (RF-CO-04): por eso se fusiona y no se intersecta.
3. **Ordenar** de mayor a menor puntuación, con un desempate estable y total:
   el mejor rango en cualquiera de las listas, después el de la lista de
   texto (la que encuentra los nombres exactos; sin él, detrás) y, por
   último, el identificador del documento, que solo está para que el orden
   sea total: con las dos listas bien formadas no llega a decidir. Dos
   ejecuciones con las mismas listas dan siempre el mismo orden.

La puntuación se calcula con ``Fraction``: los empates son exactos y no
dependen del orden de las sumas en coma flotante.

Es una función pura, sin E/S: ``HybridPostgresSearch`` le pasa las dos listas
que devuelve PostgreSQL ya filtradas por cuenta y por modelo.
"""

__all__ = [
    "RRF_K",
    "ChunkRef",
    "FusedChunk",
    "FusedDocument",
    "fuse",
]

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from kapataz.application.ports.search import DEFAULT_RESULTS
from kapataz.domain.documents.ids import SourceDocumentId

RRF_K: Final = 60
# El rango de texto de un documento que no está en esa lista: detrás de cualquiera.
_NO_RANK: Final = 2**31


@dataclass(frozen=True, slots=True)
class ChunkRef:
    """Un fragmento de una lista: su documento y su línea (None, el del documento)."""

    source_document_id: SourceDocumentId
    line_position: int | None


@dataclass(frozen=True, slots=True)
class FusedChunk:
    """Un fragmento del documento fusionado y su posición (desde 1) en cada lista de fragmentos."""

    line_position: int | None
    text_rank: int | None
    vector_rank: int | None

    @property
    def best_rank(self) -> int:
        return min(rank for rank in (self.text_rank, self.vector_rank) if rank is not None)


@dataclass(frozen=True, slots=True)
class FusedDocument:
    """Un documento tras la fusión.

    ``text_rank`` y ``vector_rank`` son su rango ya agrupado por documento en
    cada lista (None si no aparece). ``chunks`` son los fragmentos que lo
    trajeron, del mejor colocado al peor (a igual posición, primero el del
    documento y después las líneas en su orden).
    """

    source_document_id: SourceDocumentId
    score: Fraction
    text_rank: int | None
    vector_rank: int | None
    chunks: tuple[FusedChunk, ...]


def fuse(
    text_ranking: Sequence[ChunkRef],
    vector_ranking: Sequence[ChunkRef],
    *,
    limit: int = DEFAULT_RESULTS,
    k: int = RRF_K,
) -> tuple[FusedDocument, ...]:
    """Fusiona las dos listas de fragmentos y devuelve los ``limit`` mejores documentos.

    Cada lista va del fragmento más relevante al menos. Un fragmento repetido
    en la misma lista cuenta en su primera posición. Una lista vacía es una
    búsqueda que no ha encontrado nada (o, la vectorial, que no se ha hecho):
    el resultado es entonces el de la otra lista sola, en su orden.
    """
    if k < 1:
        raise ValueError("La constante de RRF es positiva.")
    if limit < 1:
        raise ValueError("Se pide al menos un resultado.")
    text_chunks, text_documents = _ranks(text_ranking)
    vector_chunks, vector_documents = _ranks(vector_ranking)

    fused: list[FusedDocument] = []
    for document in text_documents.keys() | vector_documents.keys():
        text_rank = text_documents.get(document)
        vector_rank = vector_documents.get(document)
        score = sum(
            (Fraction(1, k + rank) for rank in (text_rank, vector_rank) if rank is not None),
            start=Fraction(0),
        )
        positions = {
            ref.line_position
            for ref in (*text_chunks, *vector_chunks)
            if ref.source_document_id == document
        }
        chunks = sorted(
            (
                FusedChunk(
                    line_position=position,
                    text_rank=text_chunks.get(ChunkRef(document, position)),
                    vector_rank=vector_chunks.get(ChunkRef(document, position)),
                )
                for position in positions
            ),
            key=_chunk_order,
        )
        fused.append(
            FusedDocument(
                source_document_id=document,
                score=score,
                text_rank=text_rank,
                vector_rank=vector_rank,
                chunks=tuple(chunks),
            )
        )
    fused.sort(key=_order)
    return tuple(fused[:limit])


def _ranks(
    ranking: Sequence[ChunkRef],
) -> tuple[dict[ChunkRef, int], dict[SourceDocumentId, int]]:
    """Posición de cada fragmento y rango agrupado de cada documento, desde 1."""
    chunks: dict[ChunkRef, int] = {}
    documents: dict[SourceDocumentId, int] = {}
    for ref in ranking:
        if ref in chunks:
            continue
        chunks[ref] = len(chunks) + 1
        documents.setdefault(ref.source_document_id, len(documents) + 1)
    return chunks, documents


def _chunk_order(chunk: FusedChunk) -> tuple[int, int]:
    return (chunk.best_rank, -1 if chunk.line_position is None else chunk.line_position)


def _order(document: FusedDocument) -> tuple[Fraction, int, int, str]:
    ranks = [rank for rank in (document.text_rank, document.vector_rank) if rank is not None]
    # Sin rango de texto va detrás de cualquiera que lo tenga: el mayor posible.
    text_rank = document.text_rank if document.text_rank is not None else _NO_RANK
    return (-document.score, min(ranks), text_rank, str(document.source_document_id))
