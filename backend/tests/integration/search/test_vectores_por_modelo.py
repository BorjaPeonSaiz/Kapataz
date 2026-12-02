"""Un vector por modelo y fragmento, sin dimensión fija (ADR-007, decisiones 5 y 6; LLM08).

``chunk_embeddings.embedding`` es ``vector`` sin dimensión y cada fila lleva el
modelo que la calculó: dos modelos de dimensión distinta conviven para el
mismo fragmento mientras se miden, y la búsqueda compara solo vectores del
modelo en uso. Sin índice aproximado: la búsqueda es exacta.
"""

import asyncio
from datetime import date
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.domain.billing.money import Money
from kapataz.infrastructure.persistence.tables import ChunkEmbeddingRow, ChunkRow
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt
from tests.search_support import (
    INSERT_EMBEDDING,
    MODEL_A,
    MODEL_B,
    add_chunk,
    embedding_params,
    vector_text,
)

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.owasp("LLM08")]

VECTOR_A = [1.0, 0.0, 0.0]
VECTOR_B = [0.0, 0.0, 0.0, 0.0, 1.0]


def test_conviven_dos_modelos_de_dimension_distinta_para_el_mismo_fragmento(database, approve):
    _, historical = approve()
    near = add_chunk(
        database, historical, "Reforma del baño", embeddings={MODEL_A: VECTOR_A, MODEL_B: VECTOR_B}
    )
    far = add_chunk(
        database,
        historical,
        "Alicatado",
        line_position=0,
        embeddings={MODEL_A: [0.0, 1.0, 0.0], MODEL_B: [1.0, 0.0, 0.0, 0.0, 0.0]},
    )

    def as_account(statement: str, params: dict[str, object] | None = None) -> list[object]:
        return run_sql(database, APP_ROLE, statement, params, tenant_id=historical.tenant_id)

    dimensions = as_account(
        "SELECT model, vector_dims(embedding) FROM chunk_embeddings WHERE chunk_id = :c "
        "ORDER BY model",
        {"c": near},
    )
    assert dimensions == sorted([(MODEL_A, 3), (MODEL_B, 5)])

    # Filtrado por modelo, la distancia nunca mezcla dimensiones distintas.
    nearest = (
        "SELECT chunk_id FROM chunk_embeddings WHERE model = :model "
        "ORDER BY embedding <=> CAST(CAST(:query AS text) AS vector)"
    )
    assert as_account(nearest, {"model": MODEL_A, "query": vector_text(VECTOR_A)}) == [
        (near,),
        (far,),
    ]
    assert as_account(nearest, {"model": MODEL_B, "query": vector_text(VECTOR_B)}) == [
        (near,),
        (far,),
    ]


def test_un_fragmento_tiene_un_solo_vector_por_modelo(database, approve):
    _, historical = approve()
    chunk_id = add_chunk(database, historical, "Reforma del baño", embeddings={MODEL_A: VECTOR_A})

    rejected = attempt(
        database,
        APP_ROLE,
        [(INSERT_EMBEDDING, embedding_params(historical.tenant_id, chunk_id, MODEL_A, VECTOR_A))],
        tenant_id=historical.tenant_id,
    )

    assert rejected is not None
    assert rejected.sqlstate == "23505"
    assert "pk_chunk_embeddings" in rejected.message


def test_la_columna_no_fija_dimension_ni_tiene_indice_aproximado(database):
    [(typmod, approximate_indexes)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT (SELECT atttypmod FROM pg_attribute "
        "        WHERE attrelid = 'public.chunk_embeddings'::regclass AND attname = 'embedding'), "
        "(SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
        "   JOIN pg_am am ON am.oid = c.relam "
        "  WHERE i.indrelid = 'public.chunk_embeddings'::regclass "
        "    AND am.amname IN ('hnsw', 'ivfflat'))",
    )
    # -1: sin dimensión declarada (``vector`` y no ``vector(384)``).
    assert typmod == -1
    assert approximate_indexes == 0


async def _set_tenant(session: AsyncSession, tenant_id: UUID) -> None:
    await session.execute(
        text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
    )


def test_las_tablas_de_sqlalchemy_guardan_y_leen_fragmento_y_vector(database, approve):
    """``ChunkRow`` y ``ChunkEmbeddingRow`` coinciden con la migración en uso real."""
    _, historical = approve()
    chunk = ChunkRow(
        id=uuid4(),
        tenant_id=historical.tenant_id,
        historical_invoice_id=historical.id,
        historical_quote_id=None,
        document_kind="factura",
        chunk_kind="document",
        line_position=None,
        customer_id=historical.customer_id,
        issue_date=historical.issue_date,
        amount=historical.base,
        content="Reforma del baño",
    )
    embedding = ChunkEmbeddingRow(
        tenant_id=historical.tenant_id, chunk_id=chunk.id, model=MODEL_A, embedding=[0.5, 0.25]
    )

    async def save_and_load() -> tuple[ChunkRow, ChunkEmbeddingRow]:
        # Aún no hay repositorio (fase 2.2): sesión directa con el rol de la app.
        engine = database.engine(APP_ROLE)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                async with session.begin():
                    await _set_tenant(session, historical.tenant_id)
                    session.add(chunk)
                    await session.flush()
                    session.add(embedding)
                async with session.begin():
                    await _set_tenant(session, historical.tenant_id)
                    session.expunge_all()
                    stored_chunk = (await session.scalars(select(ChunkRow))).one()
                    stored_embedding = (await session.scalars(select(ChunkEmbeddingRow))).one()
        finally:
            await engine.dispose()
        return stored_chunk, stored_embedding

    stored_chunk, stored_embedding = asyncio.run(save_and_load())

    assert stored_chunk.amount == historical.base
    assert isinstance(stored_chunk.amount, Money)
    assert stored_chunk.issue_date == historical.issue_date
    assert isinstance(stored_chunk.issue_date, date)
    assert "'ban'" in stored_chunk.search_vector
    assert stored_embedding.embedding == [0.5, 0.25]
