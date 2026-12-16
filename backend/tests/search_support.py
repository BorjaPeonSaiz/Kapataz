"""Fragmentos y vectores de la búsqueda (migración 0015) para las pruebas contra PostgreSQL.

Hasta la fase 2.2 del Bloque 5 no hay repositorio ni tarea de indexado: las
pruebas escriben con SQL, con el rol de la app y la cuenta fijada, igual que
lo hará el indexado. Los vectores son de juguete: lo que se prueba es la
tabla, no un modelo.
"""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID, uuid4

from kapataz.domain.documents.historical import HistoricalInvoice
from kapataz.infrastructure.persistence.money import money_to_cents
from tests.documents_support import Historical
from tests.integration.conftest import APP_ROLE, TestDatabase
from tests.integration.persistence.sql_support import Statement, run_transaction

INSERT_CHUNK = (
    "INSERT INTO chunks (id, tenant_id, historical_invoice_id, historical_quote_id, "
    "quote_version_id, document_kind, chunk_kind, line_position, customer_id, issue_date, "
    "amount, content) "
    "VALUES (:id, :tenant_id, :historical_invoice_id, :historical_quote_id, "
    ":quote_version_id, :document_kind, :chunk_kind, :line_position, :customer_id, "
    ":issue_date, :amount, :content)"
)
# El vector llega como texto («[1,0,0]»): asyncpg no tiene codificador para
# ``vector`` sin registrarlo, y el texto es la entrada estándar del tipo.
INSERT_EMBEDDING = (
    "INSERT INTO chunk_embeddings (tenant_id, chunk_id, model, embedding) "
    "VALUES (:tenant_id, :chunk_id, :model, CAST(CAST(:embedding AS text) AS vector))"
)

MODEL_A = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MODEL_B = "jinaai/jina-embeddings-v2-base-es"


def chunk_params(
    historical: Historical,
    content: str,
    *,
    line_position: int | None = None,
    chunk_id: UUID | None = None,
) -> dict[str, Any]:
    """Fila de ``chunks`` coherente con su histórico: el documento o una de sus líneas."""
    is_invoice = isinstance(historical, HistoricalInvoice)
    amount = historical.base if line_position is None else historical.lines[line_position].amount
    return {
        "id": chunk_id or uuid4(),
        "tenant_id": historical.tenant_id,
        "historical_invoice_id": historical.id if is_invoice else None,
        "historical_quote_id": None if is_invoice else historical.id,
        "quote_version_id": None,
        "document_kind": "factura" if is_invoice else "presupuesto",
        "chunk_kind": "document" if line_position is None else "line",
        "line_position": line_position,
        "customer_id": historical.customer_id,
        "issue_date": historical.issue_date,
        "amount": money_to_cents(amount),
        "content": content,
    }


def vector_text(components: Sequence[float]) -> str:
    return "[" + ",".join(str(value) for value in components) + "]"


def embedding_params(
    tenant_id: UUID, chunk_id: UUID, model: str, components: Sequence[float]
) -> dict[str, Any]:
    return {
        "tenant_id": tenant_id,
        "chunk_id": chunk_id,
        "model": model,
        "embedding": vector_text(components),
    }


def add_chunk(
    database: TestDatabase,
    historical: Historical,
    content: str,
    *,
    line_position: int | None = None,
    embeddings: Mapping[str, Sequence[float]] | None = None,
) -> UUID:
    """Fragmento y sus vectores (uno por modelo), en una transacción con el rol de la app."""
    params = chunk_params(historical, content, line_position=line_position)
    statements: list[Statement] = [(INSERT_CHUNK, params)]
    statements.extend(
        (INSERT_EMBEDDING, embedding_params(historical.tenant_id, params["id"], model, vector))
        for model, vector in (embeddings or {}).items()
    )
    run_transaction(database, APP_ROLE, statements, tenant_id=historical.tenant_id)
    chunk_id: UUID = params["id"]
    return chunk_id
