"""La búsqueda no cruza cuentas, ya desde las tablas (RN-10, RNF-13, ADR-007).

Fase 2.1 del Bloque 5: ``chunks`` y ``chunk_embeddings`` llevan ``tenant_id``,
la política ``tenant_isolation`` y claves foráneas compuestas. Se prueba con
las mismas consultas que hará la búsqueda (texto con ``kapataz_es`` y
distancia entre vectores del mismo modelo), con el rol de la app. La fase 2.2
lo comprueba también a través de ``HybridPostgresSearch``, al final.
"""

import asyncio

import pytest
from sqlalchemy import text

from kapataz.application.ports.search import SearchMode, SearchQuery
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from tests.integration.conftest import APP_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt
from tests.search_support import (
    INSERT_CHUNK,
    INSERT_EMBEDDING,
    MODEL_A,
    add_chunk,
    chunk_params,
    embedding_params,
    vector_text,
)

pytestmark = [pytest.mark.req("RN-10"), pytest.mark.req("RNF-13"), pytest.mark.owasp("A01")]

QUERY_VECTOR = [1.0, 0.0, 0.0]
# Mismo texto y mismo vector en las dos cuentas: si algo cruzara, saldría.
CONTENT = "Reforma del baño completo"

TEXT_SEARCH = (
    "SELECT id FROM chunks "
    "WHERE search_vector @@ plainto_tsquery('public.kapataz_es', :query) ORDER BY id"
)
VECTOR_SEARCH = (
    "SELECT e.chunk_id FROM chunk_embeddings e "
    "WHERE e.model = :model "
    "ORDER BY e.embedding <=> CAST(CAST(:query AS text) AS vector) LIMIT 5"
)


@pytest.fixture
def two_accounts(database, approve):
    _, mine = approve()
    _, other = approve()
    my_chunk = add_chunk(database, mine, CONTENT, embeddings={MODEL_A: QUERY_VECTOR})
    other_chunk = add_chunk(database, other, CONTENT, embeddings={MODEL_A: QUERY_VECTOR})
    return mine, my_chunk, other, other_chunk


def test_la_cuenta_a_no_ve_los_fragmentos_ni_los_vectores_de_la_b(database, two_accounts):
    mine, my_chunk, other, other_chunk = two_accounts

    def as_mine(statement: str, params: dict[str, object] | None = None) -> list[object]:
        return run_sql(database, APP_ROLE, statement, params, tenant_id=mine.tenant_id)

    assert as_mine("SELECT id FROM chunks") == [(my_chunk,)]
    assert as_mine("SELECT chunk_id FROM chunk_embeddings") == [(my_chunk,)]
    assert as_mine(TEXT_SEARCH, {"query": "reforma bano"}) == [(my_chunk,)]
    assert as_mine(VECTOR_SEARCH, {"model": MODEL_A, "query": vector_text(QUERY_VECTOR)}) == [
        (my_chunk,)
    ]
    # Ni pidiéndolos por su cuenta o por su id.
    assert as_mine(
        "SELECT (SELECT count(*) FROM chunks WHERE tenant_id = :t OR id = :c) "
        "+ (SELECT count(*) FROM chunk_embeddings WHERE tenant_id = :t OR chunk_id = :c)",
        {"t": other.tenant_id, "c": other_chunk},
    ) == [(0,)]


async def _visible_counts(database, setting: str | None) -> tuple[int, int]:
    engine = database.engine(APP_ROLE)
    try:
        async with engine.begin() as conn:
            if setting is not None:
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :s, true)"), {"s": setting}
                )
            row = (
                await conn.execute(
                    text(
                        "SELECT (SELECT count(*) FROM chunks), "
                        "(SELECT count(*) FROM chunk_embeddings)"
                    )
                )
            ).one()
    finally:
        await engine.dispose()
    return int(row[0]), int(row[1])


@pytest.mark.parametrize("setting", [None, ""], ids=["sin-fijar", "vacia"])
def test_sin_cuenta_fijada_no_hay_fragmentos_ni_vectores(database, two_accounts, setting):
    assert asyncio.run(_visible_counts(database, setting)) == (0, 0)


def test_no_se_escribe_un_fragmento_ni_un_vector_en_otra_cuenta(database, two_accounts):
    mine, _, other, other_chunk = two_accounts
    foreign_chunk = chunk_params(other, CONTENT, line_position=0)
    # El histórico es de la otra cuenta, pero la fila se pone en la propia.
    borrowed_historical = {**foreign_chunk, "tenant_id": mine.tenant_id}
    cases = {
        "fila de la otra cuenta": (
            INSERT_CHUNK,
            foreign_chunk,
            "row-level security",
        ),
        "histórico de la otra cuenta": (
            INSERT_CHUNK,
            borrowed_historical,
            'foreign key constraint "fk_chunks_historical_invoice"',
        ),
        "vector en la otra cuenta": (
            INSERT_EMBEDDING,
            embedding_params(other.tenant_id, other_chunk, "otro/modelo", QUERY_VECTOR),
            "row-level security",
        ),
        "vector de un fragmento ajeno": (
            INSERT_EMBEDDING,
            embedding_params(mine.tenant_id, other_chunk, "otro/modelo", QUERY_VECTOR),
            'foreign key constraint "fk_chunk_embeddings_chunk"',
        ),
    }

    for case, (statement, params, expected) in cases.items():
        rejected = attempt(database, APP_ROLE, [(statement, params)], tenant_id=mine.tenant_id)
        assert rejected is not None, case
        assert expected in rejected.message, (case, rejected)


# ------------------------------------------------------------ a través de HybridPostgresSearch


def _search(database, tenant_id, embeddings):
    async def run():
        engine = database.engine(APP_ROLE)
        try:
            query = SearchQuery(text=CONTENT)
            return await HybridPostgresSearch(engine, embeddings).search(tenant_id, query)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_la_busqueda_de_una_cuenta_no_devuelve_documentos_de_otra(database, approve):
    mine_document, mine = approve()
    other_document, other = approve()
    embeddings = FakeEmbeddings(dimension=3, fixed={CONTENT: QUERY_VECTOR}, model_id=MODEL_A)
    add_chunk(database, mine, CONTENT, embeddings={MODEL_A: QUERY_VECTOR})
    add_chunk(database, other, CONTENT, embeddings={MODEL_A: QUERY_VECTOR})

    for tenant_id, expected in (
        (mine.tenant_id, mine_document.id),
        (other.tenant_id, other_document.id),
    ):
        result = _search(database, tenant_id, embeddings)
        assert result.mode is SearchMode.HYBRID
        [hit] = result.hits
        # Lo encuentran el texto y el vector, y solo el de su cuenta.
        assert hit.source_document_id == expected
        assert (hit.text_rank, hit.vector_rank) == (1, 1)
