"""Desempate estable de ``HybridPostgresSearch`` (fase 3 del Bloque 5, docs/04 §4.3).

A igual puntuación, el trabajo más reciente primero (fecha y, el mismo día,
número), nunca el UUID del fragmento, que cambia en cada carga. Sin esto, la
misma búsqueda daba otro orden tras reindexar y la medida de recuperación no
se podía repetir.
"""

import asyncio

import pytest

from kapataz.application.ports.search import SearchQuery, SearchResult
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from tests.billing_support import add_customer, create_account
from tests.documents_support import approve_numbered
from tests.integration.conftest import APP_ROLE
from tests.search_support import add_chunk

pytestmark = pytest.mark.req("RF-CO-04")

QUERY = "cuadro"


def _embeddings() -> FakeEmbeddings:
    return FakeEmbeddings(dimension=3, fixed={QUERY: (1.0, 0.0, 0.0)})


def _search(database, tenant_id, embeddings) -> SearchResult:
    async def run() -> SearchResult:
        engine = database.engine(APP_ROLE)
        try:
            return await HybridPostgresSearch(engine, embeddings).search(
                tenant_id, SearchQuery(text=QUERY)
            )
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_a_igual_puntuacion_va_primero_el_numero_mas_reciente(database, app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    model = _embeddings().model.id
    numbers = ["F-2025-0002", "F-2025-0010", "F-2025-0005"]
    documents = {}
    for number in numbers:
        document, historical = asyncio.run(
            approve_numbered(app_factory, tenant_id, customer_id, number)
        )
        # Mismo texto y mismo vector: empatan en las dos listas.
        add_chunk(database, historical, "Cuadro eléctrico", embeddings={model: [1.0, 0.0, 0.0]})
        documents[number] = document.id
    expected = [documents[n] for n in sorted(numbers, reverse=True)]

    for embeddings in (None, _embeddings()):
        for _ in range(2):
            result = _search(database, tenant_id, embeddings)
            assert [hit.source_document_id for hit in result.hits] == expected
