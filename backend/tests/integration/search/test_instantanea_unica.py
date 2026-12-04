"""La búsqueda lee con una sola instantánea (S5-03, ADR-007).

Las dos listas (vectores y texto) y el detalle de los fragmentos son tres
consultas. En ``READ COMMITTED``, un reindexado que se confirmara entre medias
(borra los fragmentos del documento e inserta otros, con ids nuevos) dejaba
en las listas ids que el detalle ya no encontraba, y la búsqueda acababa en
``KeyError``. La prueba confirma ese reindexado justo después de la primera
lista, desde otra conexión.
"""

import asyncio
from uuid import uuid4

import pytest

from kapataz.application.ports.search import SearchQuery, SearchResult
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.search import hybrid_postgres_search
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from tests.integration.conftest import APP_ROLE
from tests.integration.persistence.sql_support import run_transaction
from tests.search_support import INSERT_CHUNK, INSERT_EMBEDDING, add_chunk, chunk_params
from tests.search_support import embedding_params as vector_params

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.req("RNF-08")]

QUERY = "cuadro"
OLD = "Cuadro eléctrico de la comunidad"
NEW = "Cuadro eléctrico renovado"


def _embeddings() -> FakeEmbeddings:
    return FakeEmbeddings(dimension=3, fixed={QUERY: (1.0, 0.0, 0.0)})


def _reindex(database, historical) -> None:
    """Lo que hace un reindexado: borra los fragmentos del documento e inserta otros."""
    params = chunk_params(historical, NEW, chunk_id=uuid4())
    model = _embeddings().model.id
    run_transaction(
        database,
        APP_ROLE,
        [
            (
                "DELETE FROM chunks WHERE tenant_id = :t AND historical_invoice_id = :h",
                {"t": historical.tenant_id, "h": historical.id},
            ),
            (INSERT_CHUNK, params),
            (
                INSERT_EMBEDDING,
                vector_params(historical.tenant_id, params["id"], model, [1.0, 0.0, 0.0]),
            ),
        ],
        tenant_id=historical.tenant_id,
    )


def test_un_reindexado_a_mitad_no_rompe_la_busqueda(database, approve, monkeypatch):
    document, historical = approve()
    add_chunk(database, historical, OLD, embeddings={_embeddings().model.id: [1.0, 0.0, 0.0]})
    original = hybrid_postgres_search._ranking
    seen: list[tuple[str, str]] = []

    async def ranking_then_reindex(conn, statement, params):
        result = await original(conn, statement, params)
        if not seen:
            row = await conn.exec_driver_sql(
                "SELECT current_setting('transaction_isolation'), "
                "current_setting('transaction_read_only')"
            )
            seen.append(tuple(row.one()))
            # Otra conexión, confirmada antes de la segunda lista y del detalle.
            await asyncio.to_thread(_reindex, database, historical)
        return result

    monkeypatch.setattr(hybrid_postgres_search, "_ranking", ranking_then_reindex)

    async def run() -> SearchResult:
        engine = database.engine(APP_ROLE)
        try:
            return await HybridPostgresSearch(engine, _embeddings()).search(
                historical.tenant_id, SearchQuery(text=QUERY)
            )
        finally:
            await engine.dispose()

    result = asyncio.run(run())

    assert seen == [("repeatable read", "on")]
    # Todo sale de la instantánea del principio: el fragmento de antes.
    [hit] = result.hits
    assert hit.source_document_id == document.id
    assert [chunk.text for chunk in hit.chunks] == [OLD]
