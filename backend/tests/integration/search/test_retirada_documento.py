"""Retirar un documento lo saca de la búsqueda en la misma transacción (RN-08, ADR-007).

Los fragmentos salen del histórico y lo citan con ``ON DELETE CASCADE``, y los
vectores citan su fragmento igual (migración 0015). Excluir borra el
histórico (``ExcludeDocument``), así que los fragmentos y sus vectores se van
con él, sin que el caso de uso tenga que acordarse; borrar el documento entero
también. Al final, lo mismo de extremo a extremo: indexado de verdad,
búsqueda y exclusión.
"""

import asyncio

import pytest
from sqlalchemy import text

from kapataz.application.ports.search import SearchQuery
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from tests.billing_support import add_customer
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.search_support import MODEL_A, MODEL_B, add_chunk

# Cuántos fragmentos y vectores quedan de cada histórico.
_LEFT = (
    "SELECT (SELECT count(*) FROM chunks WHERE historical_invoice_id = :h "
    "OR historical_quote_id = :h), "
    "(SELECT count(*) FROM chunk_embeddings e JOIN chunks c ON c.id = e.chunk_id "
    "WHERE c.historical_invoice_id = :h OR c.historical_quote_id = :h)"
)


def _left(database, historical) -> tuple[int, int]:
    [row] = run_sql(database, OWNER_ROLE, _LEFT, {"h": historical.id})
    return int(row[0]), int(row[1])


def _index(database, historical) -> None:
    """El documento y su primera línea, cada uno con un vector de dos modelos."""
    vectors = {MODEL_A: [1.0, 0.0, 0.0], MODEL_B: [0.0, 1.0, 0.0, 0.0, 0.0]}
    add_chunk(database, historical, "Reforma del baño", embeddings=vectors)
    add_chunk(database, historical, "Alicatado de paredes", line_position=0, embeddings=vectors)


@pytest.mark.req("RN-08")
@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.QUOTE])
def test_excluir_el_documento_borra_sus_fragmentos_y_vectores(database, app_factory, approve, kind):
    document, historical = approve(kind)
    _, untouched = approve(kind, like=historical)
    _index(database, historical)
    _index(database, untouched)
    assert _left(database, historical) == (2, 4)

    use_case = ExcludeDocument(app_factory, FakeSubscriptions())
    asyncio.run(use_case.execute(historical.tenant_id, document.id))

    assert _left(database, historical) == (0, 0)
    # Los del otro documento de la cuenta siguen ahí.
    assert _left(database, untouched) == (2, 4)


@pytest.mark.req("RN-08")
def test_los_fragmentos_se_van_en_la_misma_transaccion_que_el_historico(database, approve):
    _, historical = approve()
    _index(database, historical)

    async def delete_and_roll_back() -> tuple[int, int]:
        engine = database.engine(APP_ROLE)
        try:
            async with engine.connect() as conn:
                transaction = await conn.begin()
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"),
                    {"t": str(historical.tenant_id)},
                )
                await conn.execute(
                    text("DELETE FROM historical_invoices WHERE id = :h"), {"h": historical.id}
                )
                # Dentro de la transacción que borra el histórico ya no están…
                row = (await conn.execute(text(_LEFT), {"h": historical.id})).one()
                await transaction.rollback()
        finally:
            await engine.dispose()
        return int(row[0]), int(row[1])

    assert asyncio.run(delete_and_roll_back()) == (0, 0)
    # …y si la transacción no se confirma, vuelven con él.
    assert _left(database, historical) == (2, 4)


@pytest.mark.req("RN-08")
def test_borrar_el_documento_borra_sus_fragmentos_y_vectores(database, approve):
    document, historical = approve()
    _index(database, historical)

    # La app no borra documentos; el propietario sí, y la cascada llega hasta
    # los vectores: documento → histórico → fragmentos → vectores.
    run_sql(database, OWNER_ROLE, "DELETE FROM source_documents WHERE id = :d", {"d": document.id})

    assert _left(database, historical) == (0, 0)


@pytest.mark.req("RF-IN-08")
@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.QUOTE])
def test_fusionar_clientes_cambia_el_cliente_de_los_fragmentos(
    database, app_factory, approve, kind
):
    _, historical = approve(kind)
    _index(database, historical)
    kept = asyncio.run(add_customer(app_factory, historical.tenant_id, tax_id=None))

    async def merge() -> int:
        async with app_factory() as uow:
            await uow.set_tenant(historical.tenant_id)
            merged = await uow.historical.reassign_customer(historical.customer_id, kept)
            await uow.commit()
        return merged

    assert asyncio.run(merge()) == 1
    # El filtro por cliente de la búsqueda ve el cliente que queda (ON UPDATE CASCADE).
    rows = run_sql(
        database,
        APP_ROLE,
        "SELECT DISTINCT customer_id FROM chunks",
        tenant_id=historical.tenant_id,
    )
    assert rows == [(kept,)]


# ------------------------------------------------------------ a través de la búsqueda


@pytest.mark.req("RN-08")
@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.QUOTE])
def test_indexado_y_excluido_desaparece_de_la_busqueda(database, app_factory, approve, kind):
    document, historical = approve(kind)
    embeddings = FakeEmbeddings()
    index = IndexHistoricalDocument(app_factory, embeddings)
    asyncio.run(index.execute(historical.tenant_id, document.id))
    query = SearchQuery(text="cuadro eléctrico")

    async def search():
        engine = database.engine(APP_ROLE)
        try:
            return await HybridPostgresSearch(engine, embeddings).search(
                historical.tenant_id, query
            )
        finally:
            await engine.dispose()

    assert [hit.source_document_id for hit in asyncio.run(search()).hits] == [document.id]

    asyncio.run(
        ExcludeDocument(app_factory, FakeSubscriptions()).execute(historical.tenant_id, document.id)
    )

    assert asyncio.run(search()).hits == ()
    assert _left(database, historical) == (0, 0)
