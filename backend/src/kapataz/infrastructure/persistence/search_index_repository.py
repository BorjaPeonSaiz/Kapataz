"""Índice de búsqueda: los fragmentos y vectores de un documento (ADR-007, migración 0015).

Reindexar un documento es borrar sus fragmentos (sus vectores se van en
cascada) e insertar los nuevos: el rol de la app no tiene ``UPDATE`` sobre
``chunks`` ni ``chunk_embeddings``.

El vector se pasa como texto («[0.1,0.2]») y se convierte en SQL: asyncpg no
tiene codificador para el tipo ``vector`` de pgvector sin registrarlo, y el
texto es su entrada estándar. Los componentes se escriben con ``repr`` de
``float``, que conserva el valor exacto.
"""

from collections.abc import Collection, Sequence
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.application.ports.embeddings import EmbeddingModel, Vector
from kapataz.application.ports.search import Chunk
from kapataz.domain.billing.ids import InvoiceId, QuoteId, QuoteVersionId
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import HistoricalInvoiceId, HistoricalQuoteId, SourceDocumentId
from kapataz.infrastructure.persistence.money import money_to_cents
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

# Solo lectura del histórico (ADR-017: no cambia): su id bloqueado con FOR
# SHARE, frente al FOR UPDATE del documento y el DELETE de la exclusión, y la
# lista de documentos que tienen histórico.
_LOCK_INVOICE = text(
    "SELECT id FROM historical_invoices "
    "WHERE tenant_id = :tenant_id AND source_document_id = :document_id FOR SHARE"
)
_LOCK_QUOTE = text(
    "SELECT id FROM historical_quotes "
    "WHERE tenant_id = :tenant_id AND source_document_id = :document_id FOR SHARE"
)
# Con ``customer_id``, solo los de ese cliente; con NULL, los de toda la cuenta.
_INDEXABLE_DOCUMENTS = text(
    "SELECT source_document_id FROM historical_invoices WHERE tenant_id = :tenant_id "
    "AND (CAST(:customer_id AS uuid) IS NULL OR customer_id = :customer_id) "
    "UNION ALL "
    "SELECT source_document_id FROM historical_quotes WHERE tenant_id = :tenant_id "
    "AND (CAST(:customer_id AS uuid) IS NULL OR customer_id = :customer_id) "
    "ORDER BY 1"
)
_DELETE_CHUNKS = text(
    "DELETE FROM chunks WHERE tenant_id = :tenant_id "
    "AND (historical_invoice_id = :historical_id OR historical_quote_id = :historical_id)"
)
# Los presupuestos de la app. El bloqueo y la versión van en dos sentencias: si
# la primera ha esperado a un envío, la segunda ya ve la versión que envió.
_LOCK_APP_QUOTE = text(
    "SELECT id FROM quotes WHERE tenant_id = :tenant_id AND id = :quote_id FOR SHARE"
)
_LAST_SENT_VERSION = text(
    "SELECT id FROM quote_versions WHERE tenant_id = :tenant_id AND quote_id = :quote_id "
    "AND sent_at IS NOT NULL ORDER BY version DESC LIMIT 1"
)
_INDEXABLE_QUOTES = text(
    "SELECT DISTINCT v.quote_id FROM quote_versions v "
    "JOIN quotes q ON q.tenant_id = v.tenant_id AND q.id = v.quote_id "
    "WHERE v.tenant_id = :tenant_id AND v.sent_at IS NOT NULL "
    "AND (CAST(:customer_id AS uuid) IS NULL OR q.customer_id = :customer_id) ORDER BY 1"
)
_DELETE_QUOTE_CHUNKS = text(
    "DELETE FROM chunks WHERE tenant_id = :tenant_id AND quote_version_id IN ("
    "SELECT id FROM quote_versions WHERE tenant_id = :tenant_id AND quote_id = :quote_id)"
)
# Las facturas de la app (migración 0024). FOR NO KEY UPDATE, y no FOR SHARE,
# para que el indexado de una factura y el de la rectificativa que la sustituye
# se esperen: dos FOR SHARE no se bloquean. No choca con el FOR KEY SHARE de la
# clave foránea de un cobro. Por orden de id, para que dos indexados no se
# bloqueen en cruz.
_LOCK_INVOICES = text(
    "SELECT id FROM invoices WHERE tenant_id = :tenant_id AND id = ANY(:ids) "
    "ORDER BY id FOR NO KEY UPDATE"
)
# Una emitida a la que cita una rectificativa por sustitución también emitida.
_INVOICE_STATE = text(
    "SELECT i.status = 'issued' AS issued, EXISTS ("
    "SELECT 1 FROM invoice_corrections ic "
    "JOIN invoices c ON c.tenant_id = ic.tenant_id AND c.id = ic.corrective_invoice_id "
    "WHERE ic.tenant_id = i.tenant_id AND ic.rectified_invoice_id = i.id "
    "AND c.status = 'issued' AND c.correction_type = 'substitution') AS substituted "
    "FROM invoices i WHERE i.tenant_id = :tenant_id AND i.id = :invoice_id"
)
_INDEXABLE_INVOICES = text(
    "SELECT id FROM invoices WHERE tenant_id = :tenant_id AND status = 'issued' "
    "AND (phase_type IN ('full', 'final') OR correction_type = 'substitution') "
    "AND (CAST(:customer_id AS uuid) IS NULL OR customer_id = :customer_id) ORDER BY id"
)
_DELETE_INVOICE_CHUNKS = text(
    "DELETE FROM chunks WHERE tenant_id = :tenant_id AND invoice_id = ANY(:ids)"
)
_INSERT_CHUNK = text(
    "INSERT INTO chunks (id, tenant_id, historical_invoice_id, historical_quote_id, "
    "quote_version_id, invoice_id, document_kind, chunk_kind, line_position, customer_id, "
    "issue_date, amount, content) "
    "VALUES (:id, :tenant_id, :historical_invoice_id, :historical_quote_id, "
    ":quote_version_id, :invoice_id, :document_kind, :chunk_kind, :line_position, "
    ":customer_id, :issue_date, :amount, :content)"
)
_INSERT_EMBEDDING = text(
    "INSERT INTO chunk_embeddings (tenant_id, chunk_id, model, embedding) "
    "VALUES (:tenant_id, :chunk_id, :model, CAST(CAST(:embedding AS text) AS vector))"
)


def vector_literal(vector: Vector) -> str:
    """El vector en la sintaxis de entrada de pgvector."""
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


class SqlSearchIndexRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def lock_historical(
        self, document_id: SourceDocumentId
    ) -> HistoricalInvoiceId | HistoricalQuoteId | None:
        params = {"tenant_id": self._scope.tenant_id, "document_id": document_id}
        invoice = await self._session.scalar(_LOCK_INVOICE, params)
        if invoice is not None:
            return HistoricalInvoiceId(invoice)
        quote = await self._session.scalar(_LOCK_QUOTE, params)
        return None if quote is None else HistoricalQuoteId(quote)

    async def indexable_documents(
        self, customer_id: CustomerId | None = None
    ) -> tuple[SourceDocumentId, ...]:
        rows = await self._session.scalars(
            _INDEXABLE_DOCUMENTS,
            {"tenant_id": self._scope.tenant_id, "customer_id": customer_id},
        )
        return tuple(SourceDocumentId(row) for row in rows)

    async def replace_document(
        self,
        historical_id: HistoricalInvoiceId | HistoricalQuoteId,
        chunks: Sequence[Chunk],
        *,
        vectors: Sequence[Vector] | None,
        model: EmbeddingModel | None,
    ) -> None:
        if any(chunk.historical_id != historical_id for chunk in chunks):
            msg = "Todos los fragmentos son del mismo documento del histórico."
            raise ValueError(msg)
        self._check(chunks, vectors, model)
        await self._session.execute(
            _DELETE_CHUNKS, {"tenant_id": self._scope.tenant_id, "historical_id": historical_id}
        )
        await self._insert(chunks, vectors, model)

    async def lock_quote(self, quote_id: QuoteId) -> QuoteVersionId | None:
        params = {"tenant_id": self._scope.tenant_id, "quote_id": quote_id}
        if await self._session.scalar(_LOCK_APP_QUOTE, params) is None:
            return None
        version = await self._session.scalar(_LAST_SENT_VERSION, params)
        return None if version is None else QuoteVersionId(version)

    async def indexable_quotes(self, customer_id: CustomerId | None = None) -> tuple[QuoteId, ...]:
        rows = await self._session.scalars(
            _INDEXABLE_QUOTES, {"tenant_id": self._scope.tenant_id, "customer_id": customer_id}
        )
        return tuple(QuoteId(row) for row in rows)

    async def replace_quote(
        self,
        quote_id: QuoteId,
        chunks: Sequence[Chunk],
        *,
        vectors: Sequence[Vector] | None,
        model: EmbeddingModel | None,
    ) -> None:
        versions = {chunk.quote_version_id for chunk in chunks}
        if None in versions or len(versions) > 1:
            msg = "Todos los fragmentos son de la misma versión del presupuesto."
            raise ValueError(msg)
        self._check(chunks, vectors, model)
        await self._session.execute(
            _DELETE_QUOTE_CHUNKS, {"tenant_id": self._scope.tenant_id, "quote_id": quote_id}
        )
        await self._insert(chunks, vectors, model)

    async def lock_invoice(
        self, invoice_id: InvoiceId, *, replaces: Collection[InvoiceId] = ()
    ) -> bool | None:
        tenant_id = self._scope.tenant_id
        await self._session.execute(
            _LOCK_INVOICES, {"tenant_id": tenant_id, "ids": [invoice_id, *replaces]}
        )
        # Después del bloqueo: si hubo que esperar, ya se ve lo que confirmó el otro.
        row = (
            await self._session.execute(
                _INVOICE_STATE, {"tenant_id": tenant_id, "invoice_id": invoice_id}
            )
        ).one_or_none()
        if row is None or not row.issued:
            return None
        return bool(row.substituted)

    async def indexable_invoices(
        self, customer_id: CustomerId | None = None
    ) -> tuple[InvoiceId, ...]:
        rows = await self._session.scalars(
            _INDEXABLE_INVOICES, {"tenant_id": self._scope.tenant_id, "customer_id": customer_id}
        )
        return tuple(InvoiceId(row) for row in rows)

    async def replace_invoice(
        self,
        invoice_id: InvoiceId,
        chunks: Sequence[Chunk],
        *,
        vectors: Sequence[Vector] | None,
        model: EmbeddingModel | None,
        replaces: Collection[InvoiceId] = (),
    ) -> None:
        if any(chunk.invoice_id != invoice_id for chunk in chunks):
            msg = "Todos los fragmentos son de la misma factura."
            raise ValueError(msg)
        self._check(chunks, vectors, model)
        await self._session.execute(
            _DELETE_INVOICE_CHUNKS,
            {"tenant_id": self._scope.tenant_id, "ids": [invoice_id, *replaces]},
        )
        await self._insert(chunks, vectors, model)

    def _check(
        self,
        chunks: Sequence[Chunk],
        vectors: Sequence[Vector] | None,
        model: EmbeddingModel | None,
    ) -> None:
        for chunk in chunks:
            self._scope.check(chunk.tenant_id)
        if (vectors is None) != (model is None):
            raise ValueError("Los vectores van con su modelo, y el modelo con sus vectores.")
        if vectors is not None and len(vectors) != len(chunks):
            raise ValueError("Un vector por fragmento.")
        if (
            vectors is not None
            and model is not None
            and any(len(vector) != model.dimension for vector in vectors)
        ):
            raise ValueError("El vector no tiene la dimensión de su modelo.")

    async def _insert(
        self,
        chunks: Sequence[Chunk],
        vectors: Sequence[Vector] | None,
        model: EmbeddingModel | None,
    ) -> None:
        if not chunks:
            return
        rows = [_chunk_values(chunk) for chunk in chunks]
        await self._session.execute(_INSERT_CHUNK, rows)
        if vectors is not None and model is not None:
            await self._session.execute(
                _INSERT_EMBEDDING,
                [
                    {
                        "tenant_id": self._scope.tenant_id,
                        "chunk_id": row["id"],
                        "model": model.id,
                        "embedding": vector_literal(vector),
                    }
                    for row, vector in zip(rows, vectors, strict=True)
                ],
            )


def _chunk_values(chunk: Chunk) -> dict[str, Any]:
    is_invoice = chunk.document_kind is DocumentKind.INVOICE
    return {
        "id": uuid4(),
        "tenant_id": chunk.tenant_id,
        "historical_invoice_id": chunk.historical_id if is_invoice else None,
        "historical_quote_id": None if is_invoice else chunk.historical_id,
        "quote_version_id": chunk.quote_version_id,
        "invoice_id": chunk.invoice_id,
        "document_kind": chunk.document_kind.value,
        "chunk_kind": chunk.kind.value,
        "line_position": chunk.line_position,
        "customer_id": chunk.customer_id,
        "issue_date": chunk.issue_date,
        "amount": money_to_cents(chunk.amount),
        "content": chunk.text,
    }
