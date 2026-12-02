"""HybridPostgresSearch: búsqueda de texto y vectorial en PostgreSQL, fusionadas con RRF (ADR-007).

Una transacción de solo lectura con la cuenta fijada (``app.tenant_id``, como
la unidad de trabajo): RLS filtra ``chunks`` y ``chunk_embeddings``, y las
consultas filtran además por ``tenant_id`` (defensa en profundidad, RN-10).
Los filtros de la consulta (cliente, clase y fechas) van en SQL, antes de
ordenar.

- **Texto:** ``search_vector`` (configuración ``public.kapataz_es``, con
  ``unaccent``) contra la consulta en ``O``: cada palabra suma, y un documento
  que no las tiene todas también sale, más abajo. ``websearch_to_tsquery`` y
  ``plainto_tsquery`` piden todas las palabras (``Y``), y una consulta de
  cuatro palabras dejaría fuera casi todo. Se ordena por ``ts_rank``.
- **Vectores:** distancia coseno (``<=>``) exacta, sin índice aproximado
  (decisión 6), solo con los vectores del **modelo en uso** (LLM08: los de
  otro modelo no se comparan) y de su dimensión.
- **Por documento:** cada lista trae como mucho ``PER_DOCUMENT`` fragmentos de
  un mismo documento y ``CANDIDATES`` en total, para que un documento de 50
  líneas parecidas no tape a los demás. La fusión agrupa por documento y
  aplica RRF con k = 60 (``application.search.fusion``).
- **Sin modelo, solo texto:** si el embedding de la consulta falla (o no hay
  modelo configurado), se busca solo por texto y el resultado lo dice
  (``SearchMode.TEXT_ONLY``). El fallo se registra con la cuenta, el modelo y
  el tipo de error, nunca con el texto de la consulta (ADR-007, ajuste 1).

El vector de la consulta se calcula antes de abrir la transacción: no hay una
conexión ocupada mientras trabaja la CPU.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kapataz.application.ports.embeddings import EmbeddingError, EmbeddingPort, Vector
from kapataz.application.ports.search import (
    ChunkKind,
    MatchedChunk,
    SearchFilters,
    SearchHit,
    SearchMode,
    SearchQuery,
    SearchResult,
)
from kapataz.application.search.fusion import ChunkRef, FusedDocument, fuse
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.infrastructure.persistence.money import cents_to_money
from kapataz.infrastructure.persistence.search_index_repository import vector_literal

# Candidatos de cada lista y fragmentos de un mismo documento entre ellos.
CANDIDATES: Final = 100
PER_DOCUMENT: Final = 3
TEXT_SEARCH_CONFIG: Final = "public.kapataz_es"

_log = structlog.get_logger(__name__)

_SET_TENANT = text("SELECT set_config('app.tenant_id', :tenant_id, true)")
_READ_ONLY = text("SET TRANSACTION READ ONLY")

# El documento de origen de cada fragmento, por su factura o su presupuesto.
_FROM_CHUNKS = """
    FROM chunks c
    LEFT JOIN historical_invoices hi
        ON hi.tenant_id = c.tenant_id AND hi.id = c.historical_invoice_id
    LEFT JOIN historical_quotes hq
        ON hq.tenant_id = c.tenant_id AND hq.id = c.historical_quote_id
"""
_DOCUMENT_ID = "COALESCE(hi.source_document_id, hq.source_document_id)"

# La consulta en «O»: la de plainto_tsquery (que ya escapa cada lexema) con
# sus «&» cambiados por «|». Sin lexemas (solo palabras vacías), numnode = 0.
_TEXT_QUERY = f"""
WITH q AS (
    SELECT replace(
        plainto_tsquery('{TEXT_SEARCH_CONFIG}', :query)::text, ' & ', ' | '
    )::tsquery AS query
),
ranked AS (
    SELECT c.id, {_DOCUMENT_ID} AS document_id, c.line_position,
           ts_rank(c.search_vector, q.query) AS score
    {_FROM_CHUNKS}
    CROSS JOIN q
    WHERE numnode(q.query) > 0 AND c.search_vector @@ q.query
      AND c.tenant_id = :tenant_id {{filters}}
),
per_document AS (
    SELECT *, row_number() OVER (PARTITION BY document_id ORDER BY score DESC, id) AS n
    FROM ranked
)
SELECT id, document_id, line_position FROM per_document
WHERE n <= :per_document
ORDER BY score DESC, id
LIMIT :candidates
"""  # noqa: S608 - solo constantes del módulo; los valores van como parámetros

_VECTOR_QUERY = f"""
WITH ranked AS (
    SELECT c.id, {_DOCUMENT_ID} AS document_id, c.line_position,
           e.embedding <=> CAST(CAST(:vector AS text) AS vector) AS distance
    {_FROM_CHUNKS}
    JOIN chunk_embeddings e ON e.tenant_id = c.tenant_id AND e.chunk_id = c.id
    WHERE e.tenant_id = :tenant_id AND e.model = :model
      AND vector_dims(e.embedding) = :dimension {{filters}}
),
per_document AS (
    SELECT *, row_number() OVER (PARTITION BY document_id ORDER BY distance, id) AS n
    FROM ranked
)
SELECT id, document_id, line_position FROM per_document
WHERE n <= :per_document
ORDER BY distance, id
LIMIT :candidates
"""  # noqa: S608 - solo constantes del módulo; los valores van como parámetros

# Literal entero, sin componer: Semgrep (avoid-sqlalchemy-text) rechaza un
# text() que recibe una cadena compuesta en el mismo fichero.
_DETAILS = """
SELECT c.id, COALESCE(hi.source_document_id, hq.source_document_id) AS document_id,
       c.document_kind, c.chunk_kind, c.line_position,
       c.customer_id, c.issue_date, c.amount, c.content
    FROM chunks c
    LEFT JOIN historical_invoices hi
        ON hi.tenant_id = c.tenant_id AND hi.id = c.historical_invoice_id
    LEFT JOIN historical_quotes hq
        ON hq.tenant_id = c.tenant_id AND hq.id = c.historical_quote_id
WHERE c.tenant_id = :tenant_id AND c.id = ANY(:ids)
"""


@dataclass(frozen=True, slots=True)
class _Details:
    document_kind: DocumentKind
    kind: ChunkKind
    line_position: int | None
    customer_id: CustomerId
    issue_date: date
    amount_cents: int
    content: str


class HybridPostgresSearch:
    """``SearchPort``. ``embeddings`` None: no hay modelo configurado y se busca solo por texto."""

    def __init__(self, engine: AsyncEngine, embeddings: EmbeddingPort | None) -> None:
        self._engine = engine
        self._embeddings = embeddings

    async def search(self, tenant_id: TenantId, query: SearchQuery) -> SearchResult:
        vector = await self._query_vector(tenant_id, query)
        async with self._engine.connect() as conn, conn.begin():
            await conn.execute(_READ_ONLY)
            await conn.execute(_SET_TENANT, {"tenant_id": str(tenant_id)})
            filters, params = _filters(query.filters)
            params |= {
                "tenant_id": tenant_id,
                "per_document": PER_DOCUMENT,
                "candidates": CANDIDATES,
            }
            text_ranking = await _ranking(
                conn, _TEXT_QUERY.format(filters=filters), params | {"query": query.text}
            )
            vector_ranking: list[tuple[UUID, ChunkRef]] = []
            if vector is not None and self._embeddings is not None:
                model = self._embeddings.model
                vector_ranking = await _ranking(
                    conn,
                    _VECTOR_QUERY.format(filters=filters),
                    params
                    | {
                        "vector": vector_literal(vector),
                        "model": model.id,
                        "dimension": model.dimension,
                    },
                )
            fused = fuse(
                [ref for _, ref in text_ranking],
                [ref for _, ref in vector_ranking],
                limit=query.limit,
            )
            chunk_ids = {ref: chunk_id for chunk_id, ref in (*text_ranking, *vector_ranking)}
            details = await _details(conn, tenant_id, _selected_ids(fused, chunk_ids))
        mode = SearchMode.TEXT_ONLY if vector is None else SearchMode.HYBRID
        return SearchResult(tuple(_hit(document, chunk_ids, details) for document in fused), mode)

    async def _query_vector(self, tenant_id: TenantId, query: SearchQuery) -> Vector | None:
        if self._embeddings is None:
            return None
        model = self._embeddings.model
        try:
            vector = await self._embeddings.embed_query(query.text)
        except EmbeddingError as error:
            # Nunca el texto de la consulta ni el mensaje del error.
            _log.warning(
                "busqueda_solo_texto",
                tenant_id=str(tenant_id),
                modelo=model.id,
                motivo=type(error).__name__,
            )
            return None
        if len(vector) != model.dimension:
            # Un vector de otra dimensión haría fallar a pgvector: se trata como un
            # fallo del modelo y la búsqueda sigue solo por texto.
            _log.warning(
                "busqueda_solo_texto",
                tenant_id=str(tenant_id),
                modelo=model.id,
                motivo="dimension_distinta",
            )
            return None
        return vector


def _filters(filters: SearchFilters) -> tuple[str, dict[str, Any]]:
    """Condiciones fijas, con los valores como parámetros: nada del usuario entra en el SQL."""
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if filters.customer_id is not None:
        clauses.append("AND c.customer_id = :customer_id")
        params["customer_id"] = filters.customer_id
    if filters.kind is not None:
        clauses.append("AND c.document_kind = :document_kind")
        params["document_kind"] = filters.kind.value
    if filters.issued_from is not None:
        clauses.append("AND c.issue_date >= :issued_from")
        params["issued_from"] = filters.issued_from
    if filters.issued_to is not None:
        clauses.append("AND c.issue_date <= :issued_to")
        params["issued_to"] = filters.issued_to
    return " ".join(clauses), params


async def _ranking(
    conn: AsyncConnection, statement: str, params: dict[str, Any]
) -> list[tuple[UUID, ChunkRef]]:
    rows = await conn.execute(text(statement), params)
    return [
        (row.id, ChunkRef(SourceDocumentId(row.document_id), row.line_position)) for row in rows
    ]


def _selected_ids(fused: Sequence[FusedDocument], chunk_ids: dict[ChunkRef, UUID]) -> list[UUID]:
    return [
        chunk_ids[ChunkRef(document.source_document_id, chunk.line_position)]
        for document in fused
        for chunk in document.chunks
    ]


async def _details(
    conn: AsyncConnection, tenant_id: TenantId, ids: list[UUID]
) -> dict[UUID, _Details]:
    if not ids:
        return {}
    rows = await conn.execute(text(_DETAILS), {"tenant_id": tenant_id, "ids": ids})
    return {
        row.id: _Details(
            document_kind=DocumentKind(row.document_kind),
            kind=ChunkKind(row.chunk_kind),
            line_position=row.line_position,
            customer_id=CustomerId(row.customer_id),
            issue_date=row.issue_date,
            amount_cents=row.amount,
            content=row.content,
        )
        for row in rows
    }


def _hit(
    document: FusedDocument, chunk_ids: dict[ChunkRef, UUID], details: dict[UUID, _Details]
) -> SearchHit:
    chunks = [
        (chunk, details[chunk_ids[ChunkRef(document.source_document_id, chunk.line_position)]])
        for chunk in document.chunks
    ]
    first = chunks[0][1]
    return SearchHit(
        source_document_id=document.source_document_id,
        kind=first.document_kind,
        customer_id=first.customer_id,
        issue_date=first.issue_date,
        score=float(document.score),
        text_rank=document.text_rank,
        vector_rank=document.vector_rank,
        chunks=tuple(
            MatchedChunk(
                line_position=detail.line_position,
                kind=detail.kind,
                text=detail.content,
                amount=cents_to_money(detail.amount_cents),
                text_rank=chunk.text_rank,
                vector_rank=chunk.vector_rank,
            )
            for chunk, detail in chunks
        ),
    )
