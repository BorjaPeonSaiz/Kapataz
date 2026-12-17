"""HybridPostgresSearch: búsqueda de texto y vectorial en PostgreSQL, fusionadas con RRF (ADR-007).

Una transacción de solo lectura con la cuenta fijada (``app.tenant_id``, como
la unidad de trabajo): RLS filtra ``chunks`` y ``chunk_embeddings``, y las
consultas filtran además por ``tenant_id`` (defensa en profundidad, RN-10).

- **Una sola instantánea** (S5-03): la transacción es ``REPEATABLE READ``. Las
  dos listas y el detalle de los fragmentos son tres consultas; en ``READ
  COMMITTED``, un reindexado que se confirmara entre medias (borra e inserta
  los fragmentos del documento, con ids nuevos) dejaba en las listas ids que
  el detalle ya no encontraba. Siendo de solo lectura, no hay conflictos de
  serialización que reintentar. Si aun así falta un fragmento, se omite, y
  el documento que se queda sin ninguno no sale.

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
- **Empates, siempre en el mismo orden:** a igual puntuación (dos líneas con
  el mismo texto dan el mismo vector y el mismo ``ts_rank``), primero el
  trabajo más reciente (fecha de emisión y, el mismo día, número) y después
  la posición del fragmento. Antes desempataba el UUID del fragmento, que
  cambia en cada carga: la misma búsqueda sobre los mismos documentos daba
  otro orden tras reindexar (fase 3 del Bloque 5).
- **Sin modelo, solo texto:** si el embedding de la consulta falla (o no hay
  modelo configurado), se busca solo por texto y el resultado lo dice
  (``SearchMode.TEXT_ONLY``). El fallo se registra con la cuenta, el modelo y
  el tipo de error, nunca con el texto de la consulta (ADR-007, ajuste 1).

El vector de la consulta se calcula antes de abrir la transacción: no hay una
conexión ocupada mientras trabaja la CPU.

Límites (S5-04, Bloque 6): la transacción lleva ``statement_timeout`` de 2 s
(``STATEMENT_TIMEOUT``) y la consulta de texto, como mucho 24 palabras
(``MAX_TEXT_QUERY_WORDS``): una consulta larga en «O» recorre casi todos los
fragmentos. El vector de la consulta tiene su propio tiempo máximo
(``LocalEmbeddings``).

Cada resultado dice además la similitud coseno de su mejor fragmento en la
lista de vectores y si su documento de origen tiene contenido sospechoso
(S5-07).

**Presupuestos de la app** (Bloque 7, migración 0020): sus fragmentos salen de
la última versión enviada y compiten con los del histórico en las mismas
listas. Se agrupan por presupuesto y traen su número y su estado de ahora. No
tienen documento de origen, pero su texto lleva el nombre del cliente, que
puede venir de uno sospechoso: cuenta el histórico de ese cliente, como en
``SqlSuspiciousSources`` (S6-06).

**Facturas de la app** (Bloque 8, migración 0024): igual, con las completas,
las finales y las rectificativas que las sustituyen. ``chunks.invoice_id`` no
tiene clave foránea (ADR-017), pero el cruce con ``invoices`` es el mismo. Se
agrupan por factura y traen su número y, si sale de un presupuesto, el id de
ese presupuesto: la obra puede salir dos veces, como presupuesto y como
factura, y así se ve que es la misma (Borja, 17/12/2026).

``candidate_lists`` da las dos listas sin fusionar, con la misma transacción y
las mismas consultas que ``search``. No está en ``SearchPort``, que no tiene un
modo «solo vectores» (docs/04 §4.3, fase 3): lo usa el arnés de medida
(``tools/measure_retrieval.py``) para medir la lista de vectores sola.
"""

import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any, Final
from uuid import UUID

import structlog
from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kapataz.application.ports.embeddings import EmbeddingError, EmbeddingPort, Vector
from kapataz.application.ports.search import (
    ChunkKind,
    MatchedChunk,
    SearchedDocumentId,
    SearchFilters,
    SearchHit,
    SearchMode,
    SearchOrigin,
    SearchQuery,
    SearchResult,
)
from kapataz.application.search.fusion import ChunkRef, FusedDocument, fuse
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.infrastructure.persistence.money import cents_to_money
from kapataz.infrastructure.persistence.search_index_repository import vector_literal
from kapataz.infrastructure.persistence.session_config import set_statement_timeout, set_tenant

# Candidatos de cada lista y fragmentos de un mismo documento entre ellos.
CANDIDATES: Final = 100
PER_DOCUMENT: Final = 3
TEXT_SEARCH_CONFIG: Final = "public.kapataz_es"
# S5-04. Cada palabra da como mucho un lexema, o unos pocos si es compuesta
# con guion: así se acotan los lexemas de la consulta en «O».
MAX_TEXT_QUERY_WORDS: Final = 24
STATEMENT_TIMEOUT: Final = "2s"

_log = structlog.get_logger(__name__)

# Primera sentencia de la transacción: después ya no se puede cambiar.
_SNAPSHOT = text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
_WORD = re.compile(r"\w+(?:-\w+)*")

# El documento de cada fragmento: el importado, por su factura o su presupuesto
# del histórico; el presupuesto de la app, por su versión, o la factura de la app.
_FROM_CHUNKS = """
    FROM chunks c
    LEFT JOIN historical_invoices hi
        ON hi.tenant_id = c.tenant_id AND hi.id = c.historical_invoice_id
    LEFT JOIN historical_quotes hq
        ON hq.tenant_id = c.tenant_id AND hq.id = c.historical_quote_id
    LEFT JOIN quote_versions qv
        ON qv.tenant_id = c.tenant_id AND qv.id = c.quote_version_id
    LEFT JOIN quotes q
        ON q.tenant_id = qv.tenant_id AND q.id = qv.quote_id
    LEFT JOIN invoices inv
        ON inv.tenant_id = c.tenant_id AND inv.id = c.invoice_id
"""
_DOCUMENT_ID = "COALESCE(hi.source_document_id, hq.source_document_id, q.id, inv.id)"
# Para desempatar: el trabajo más reciente primero (fecha y, el mismo día, número).
# Los de la app, con la secuencia rellena a siete cifras: solo se usa para ordenar.
# Con CASE, porque ``concat`` de valores nulos no da NULL sino «--».
_RECENCY = (
    "c.issue_date, COALESCE(hi.number, hq.number, "
    "CASE WHEN q.id IS NOT NULL "
    "THEN concat(q.series, '-', q.year, '-', lpad(q.number::text, 7, '0')) END, "
    "CASE WHEN inv.id IS NOT NULL "
    "THEN concat(inv.series, '-', inv.issue_year, '-', lpad(inv.number::text, 7, '0')) END"
    ") AS number"
)
_PER_DOCUMENT_TIES = "line_position NULLS FIRST, id"
_TIES = "issue_date DESC, number DESC, document_id, line_position NULLS FIRST, id"

# La consulta en «O»: la de plainto_tsquery (que ya escapa cada lexema) con
# sus «&» cambiados por «|». Sin lexemas (solo palabras vacías), numnode = 0.
_TEXT_QUERY = f"""
WITH wanted AS (
    SELECT replace(
        plainto_tsquery('{TEXT_SEARCH_CONFIG}', :query)::text, ' & ', ' | '
    )::tsquery AS query
),
ranked AS (
    SELECT c.id, {_DOCUMENT_ID} AS document_id, c.line_position, {_RECENCY},
           ts_rank(c.search_vector, wanted.query) AS score
    {_FROM_CHUNKS}
    CROSS JOIN wanted
    WHERE numnode(wanted.query) > 0 AND c.search_vector @@ wanted.query
      AND c.tenant_id = :tenant_id {{filters}}
),
per_document AS (
    SELECT *, row_number() OVER (
        PARTITION BY document_id ORDER BY score DESC, {_PER_DOCUMENT_TIES}
    ) AS n
    FROM ranked
)
SELECT id, document_id, line_position FROM per_document
WHERE n <= :per_document
ORDER BY score DESC, {_TIES}
LIMIT :candidates
"""  # noqa: S608 - solo constantes del módulo; los valores van como parámetros

_VECTOR_QUERY = f"""
WITH ranked AS (
    SELECT c.id, {_DOCUMENT_ID} AS document_id, c.line_position, {_RECENCY},
           e.embedding <=> CAST(CAST(:vector AS text) AS vector) AS distance
    {_FROM_CHUNKS}
    JOIN chunk_embeddings e ON e.tenant_id = c.tenant_id AND e.chunk_id = c.id
    WHERE e.tenant_id = :tenant_id AND e.model = :model
      AND vector_dims(e.embedding) = :dimension {{filters}}
),
per_document AS (
    SELECT *, row_number() OVER (
        PARTITION BY document_id ORDER BY distance, {_PER_DOCUMENT_TIES}
    ) AS n
    FROM ranked
)
SELECT id, document_id, line_position, distance FROM per_document
WHERE n <= :per_document
ORDER BY distance, {_TIES}
LIMIT :candidates
"""  # noqa: S608 - solo constantes del módulo; los valores van como parámetros

# Literal entero, sin componer: Semgrep (avoid-sqlalchemy-text) rechaza un
# text() que recibe una cadena compuesta en el mismo fichero.
_DETAILS = """
SELECT c.id, c.document_kind, c.chunk_kind, c.line_position,
       c.customer_id, c.issue_date, c.amount, c.content,
       q.series AS quote_series, q.year AS quote_year, q.number AS quote_number,
       q.status AS quote_status,
       inv.series AS invoice_series, inv.issue_year AS invoice_year,
       inv.number AS invoice_number, iqv.quote_id AS invoice_quote_id,
       CASE WHEN c.quote_version_id IS NULL AND c.invoice_id IS NULL
            THEN COALESCE(jsonb_array_length(sd.suspicious_content) > 0, false)
            ELSE EXISTS (
                SELECT 1 FROM source_documents origin
                WHERE origin.tenant_id = c.tenant_id
                  AND jsonb_array_length(origin.suspicious_content) > 0
                  AND (EXISTS (SELECT 1 FROM historical_invoices i
                               WHERE i.tenant_id = c.tenant_id
                                 AND i.source_document_id = origin.id
                                 AND i.customer_id = c.customer_id)
                       OR EXISTS (SELECT 1 FROM historical_quotes p
                                  WHERE p.tenant_id = c.tenant_id
                                    AND p.source_document_id = origin.id
                                    AND p.customer_id = c.customer_id)))
       END AS suspicious
    FROM chunks c
    LEFT JOIN historical_invoices hi
        ON hi.tenant_id = c.tenant_id AND hi.id = c.historical_invoice_id
    LEFT JOIN historical_quotes hq
        ON hq.tenant_id = c.tenant_id AND hq.id = c.historical_quote_id
    LEFT JOIN quote_versions qv
        ON qv.tenant_id = c.tenant_id AND qv.id = c.quote_version_id
    LEFT JOIN quotes q
        ON q.tenant_id = qv.tenant_id AND q.id = qv.quote_id
    LEFT JOIN invoices inv
        ON inv.tenant_id = c.tenant_id AND inv.id = c.invoice_id
    LEFT JOIN quote_versions iqv
        ON iqv.tenant_id = inv.tenant_id AND iqv.id = inv.quote_version_id
    LEFT JOIN source_documents sd
        ON sd.tenant_id = c.tenant_id
       AND sd.id = COALESCE(hi.source_document_id, hq.source_document_id)
WHERE c.tenant_id = :tenant_id AND c.id = ANY(:ids)
"""


@dataclass(frozen=True, slots=True)
class CandidateLists:
    """Las listas de texto y de vectores de una búsqueda, en su orden y sin fusionar.

    ``vector`` va vacía si no hay vector de la consulta o no hay modelo.
    """

    text: tuple[ChunkRef, ...]
    vector: tuple[ChunkRef, ...]


# Cada lista: el id del fragmento (para leer su detalle), su referencia y,
# en la de vectores, su distancia coseno (None en la de texto).
type _Ranking = list[tuple[UUID, ChunkRef, float | None]]


@dataclass(frozen=True, slots=True)
class _Details:
    document_kind: DocumentKind
    kind: ChunkKind
    line_position: int | None
    customer_id: CustomerId
    issue_date: date
    amount_cents: int
    content: str
    suspicious: bool
    quote_number: str | None = None
    quote_status: QuoteStatus | None = None
    invoice_number: str | None = None
    invoice_quote_id: QuoteId | None = None
    origin: SearchOrigin = SearchOrigin.HISTORICAL


class HybridPostgresSearch:
    """``SearchPort``. ``embeddings`` None: no hay modelo configurado y se busca solo por texto."""

    def __init__(self, engine: AsyncEngine, embeddings: EmbeddingPort | None) -> None:
        self._engine = engine
        self._embeddings = embeddings

    async def search(self, tenant_id: TenantId, query: SearchQuery) -> SearchResult:
        vector = await self._query_vector(tenant_id, query)
        async with self._snapshot(tenant_id) as conn:
            text_ranking, vector_ranking = await self._rankings(conn, tenant_id, query, vector)
            fused = fuse(
                [ref for _, ref, _ in text_ranking],
                [ref for _, ref, _ in vector_ranking],
                limit=query.limit,
            )
            chunk_ids = {ref: chunk_id for chunk_id, ref, _ in (*text_ranking, *vector_ranking)}
            details = await _details(conn, tenant_id, _selected_ids(fused, chunk_ids))
        mode = SearchMode.TEXT_ONLY if vector is None else SearchMode.HYBRID
        similarity = _best_similarity(vector_ranking)
        hits = (_hit(document, chunk_ids, details, similarity) for document in fused)
        return SearchResult(tuple(hit for hit in hits if hit is not None), mode)

    async def candidate_lists(
        self, tenant_id: TenantId, query: SearchQuery, vector: Vector | None
    ) -> CandidateLists:
        """Las dos listas de ``search`` para ``query`` y el vector ``vector``, sin fusionar.

        La misma transacción de solo lectura con la cuenta fijada y RLS, las
        mismas consultas y los mismos topes. El vector lo da quien llama (el
        de ``embed_query`` del modelo de este adaptador); sin él, o sin
        modelo, la lista de vectores va vacía. ``query.limit`` no cuenta: se
        aplica al fusionar.
        """
        async with self._snapshot(tenant_id) as conn:
            text_ranking, vector_ranking = await self._rankings(conn, tenant_id, query, vector)
        return CandidateLists(
            text=tuple(ref for _, ref, _ in text_ranking),
            vector=tuple(ref for _, ref, _ in vector_ranking),
        )

    @asynccontextmanager
    async def _snapshot(self, tenant_id: TenantId) -> AsyncIterator[AsyncConnection]:
        """Una transacción de solo lectura, en una sola instantánea, con la cuenta fijada."""
        async with self._engine.connect() as conn, conn.begin():
            await conn.execute(_SNAPSHOT)
            await set_statement_timeout(conn, STATEMENT_TIMEOUT)
            await set_tenant(conn, tenant_id)
            yield conn

    async def _rankings(
        self,
        conn: AsyncConnection,
        tenant_id: TenantId,
        query: SearchQuery,
        vector: Vector | None,
    ) -> tuple[_Ranking, _Ranking]:
        """Las listas de texto y de vectores, en la transacción de ``conn``."""
        filters, params = _filters(query.filters)
        params |= {
            "tenant_id": tenant_id,
            "per_document": PER_DOCUMENT,
            "candidates": CANDIDATES,
        }
        vector_ranking: _Ranking = []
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
        text_ranking = await _ranking(
            conn,
            _TEXT_QUERY.format(filters=filters),
            params | {"query": capped_text_query(query.text)},
        )
        return text_ranking, vector_ranking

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


async def _ranking(conn: AsyncConnection, statement: str, params: dict[str, Any]) -> _Ranking:
    rows = await conn.execute(text(statement), params)
    # El id es de un documento importado o de un presupuesto (``_DOCUMENT_ID``): aquí
    # solo agrupa; de qué es lo dice ``SearchHit.origin``.
    return [
        (
            row.id,
            ChunkRef(SourceDocumentId(row.document_id), row.line_position),
            float(row.distance) if "distance" in row._fields else None,
        )
        for row in rows
    ]


def capped_text_query(query: str) -> str:
    """La consulta de texto con sus 24 primeras palabras como mucho (S5-04).

    Si tiene 24 o menos, va tal cual: el orden de la búsqueda no cambia.
    """
    words = _WORD.findall(query)
    if len(words) <= MAX_TEXT_QUERY_WORDS:
        return query
    return " ".join(words[:MAX_TEXT_QUERY_WORDS])


def _best_similarity(vector_ranking: _Ranking) -> dict[SearchedDocumentId, float]:
    """La similitud coseno (1 − distancia) del mejor fragmento de cada documento."""
    best: dict[SearchedDocumentId, float] = {}
    for _, ref, distance in vector_ranking:
        if distance is not None:
            similarity = 1.0 - distance
            best[ref.document_id] = max(best.get(ref.document_id, -1.0), similarity)
    return best


def _selected_ids(fused: Sequence[FusedDocument], chunk_ids: dict[ChunkRef, UUID]) -> list[UUID]:
    return [
        chunk_ids[ChunkRef(document.document_id, chunk.line_position)]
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
            origin=_origin(row),
            document_kind=DocumentKind(row.document_kind),
            kind=ChunkKind(row.chunk_kind),
            line_position=row.line_position,
            customer_id=CustomerId(row.customer_id),
            issue_date=row.issue_date,
            amount_cents=row.amount,
            content=row.content,
            suspicious=bool(row.suspicious),
            quote_number=None
            if row.quote_number is None
            else str(DocumentNumber(Series(row.quote_series), row.quote_year, row.quote_number)),
            quote_status=None if row.quote_status is None else QuoteStatus(row.quote_status),
            invoice_number=None
            if row.invoice_number is None
            else str(
                DocumentNumber(Series(row.invoice_series), row.invoice_year, row.invoice_number)
            ),
            invoice_quote_id=None
            if row.invoice_quote_id is None
            else QuoteId(row.invoice_quote_id),
        )
        for row in rows
    }


def _origin(row: Row[Any]) -> SearchOrigin:
    if row.quote_status is not None:
        return SearchOrigin.APP_QUOTE
    if row.invoice_number is not None:
        return SearchOrigin.APP_INVOICE
    return SearchOrigin.HISTORICAL


def _hit(
    document: FusedDocument,
    chunk_ids: dict[ChunkRef, UUID],
    details: dict[UUID, _Details],
    similarity: dict[SearchedDocumentId, float],
) -> SearchHit | None:
    """El documento con los fragmentos que siguen existiendo; None si no queda ninguno."""
    found = (
        (chunk, details.get(chunk_ids[ChunkRef(document.document_id, chunk.line_position)]))
        for chunk in document.chunks
    )
    chunks = [(chunk, detail) for chunk, detail in found if detail is not None]
    if not chunks:
        return None
    first = chunks[0][1]
    return SearchHit(
        document_id=document.document_id,
        origin=first.origin,
        document_kind=first.document_kind,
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
        vector_similarity=similarity.get(document.document_id),
        suspicious=any(detail.suspicious for _, detail in chunks),
        quote_number=first.quote_number,
        quote_status=first.quote_status,
        invoice_number=first.invoice_number,
        invoice_quote_id=first.invoice_quote_id,
    )
