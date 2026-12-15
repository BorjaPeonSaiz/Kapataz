"""Excluir un documento lo retira de totales, precios y búsqueda en la misma transacción (RN-08).

ADR-017, verificación del Bloque 6 (Borja, 29/11/2026). Excluir borra el
histórico del documento (``ExcludeDocument``) y, en cascada, sus fragmentos
de búsqueda. Las consultas no guardan nada calculado: lo que se suma o se
promedia sale del histórico en cada consulta, así que «recalcular» es que la
siguiente lectura, incluso dentro de la misma transacción, ya no lo vea.
Escenario en ``conftest.py``: H2 es la única factura de 2025 y una de las tres
muestras del precio de «cuadro eléctrico».
"""

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.search import SearchQuery
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.queries.common import RelativePeriod
from kapataz.application.use_cases.queries.total_invoiced import TotalInvoiced
from kapataz.application.use_cases.queries.usual_price import GetUsualPrice
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.domain.billing.money import Money
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from tests.integration.conftest import APP_ROLE
from tests.integration.queries.conftest import CUADRO, TODAY

pytestmark = pytest.mark.req("RN-08")

_LAST_YEAR = DateRange(date(2025, 1, 1), date(2025, 12, 31))


def _money(amount: str) -> Money:
    return Money(Decimal(amount))


def _total_last_year(app_factory, tenant_id) -> Money:
    use_case = TotalInvoiced(app_factory, FrozenClock(TODAY))
    result = asyncio.run(use_case.execute(tenant_id, period=RelativePeriod.LAST_YEAR))
    return result.amounts.total.base


def _search(database, embeddings, tenant_id):
    async def search():
        engine = database.engine(APP_ROLE)
        try:
            return await HybridPostgresSearch(engine, embeddings).search(
                tenant_id, SearchQuery(text="cableado")
            )
        finally:
            await engine.dispose()

    return {hit.source_document_id for hit in asyncio.run(search()).hits}


def test_excluir_retira_el_documento_de_totales_precios_y_busqueda(database, app_factory, scenario):
    tenant_id = scenario.a.tenant_id
    h2_document, _ = scenario.h2
    embeddings = FakeEmbeddings()
    index = IndexHistoricalDocument(app_factory, embeddings)
    for document, _ in (scenario.h1, scenario.h2):
        asyncio.run(index.execute(tenant_id, document.id))
    usual_price = GetUsualPrice(app_factory, FrozenClock(TODAY))

    before = asyncio.run(usual_price.execute(tenant_id, CUADRO))
    assert _total_last_year(app_factory, tenant_id) == _money("1020.00")
    assert before.price is not None
    assert (before.price.median, before.price.sample_count) == (_money("820.00"), 3)
    assert before.price.is_reliable
    assert h2_document.id in {sample.ref.id for sample in before.samples}
    assert h2_document.id in _search(database, embeddings, tenant_id)

    asyncio.run(
        ExcludeDocument(app_factory, FakeSubscriptions()).execute(tenant_id, h2_document.id)
    )

    after = asyncio.run(usual_price.execute(tenant_id, CUADRO))
    assert _total_last_year(app_factory, tenant_id) == Money.zero()
    assert after.price is not None
    # Quedan F2 (850) y H1 (800): la mediana se recalcula y, con dos, se avisa (RN-07).
    assert (after.price.median, after.price.sample_count) == (_money("825.00"), 2)
    assert not after.price.is_reliable
    assert h2_document.id not in {sample.ref.id for sample in after.samples}
    assert h2_document.id not in _search(database, embeddings, tenant_id)
    # El otro documento de la cuenta sigue en la búsqueda.
    assert scenario.h1[0].id in _search(database, embeddings, tenant_id)


def test_en_la_transaccion_que_excluye_ya_no_cuenta_y_si_se_deshace_vuelve(app_factory, scenario):
    tenant_id = scenario.a.tenant_id
    h2_document, _ = scenario.h2

    async def exclude_and_roll_back() -> tuple[int, int]:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            document = await uow.documents.get_for_update(h2_document.id)
            assert document is not None
            await uow.historical.delete_for_document(h2_document.id)
            await uow.documents.save(document.exclude())
            invoiced = await uow.billing_queries.invoiced_documents(
                period=_LAST_YEAR, customer_id=None, limit=50
            )
            samples = await uow.billing_queries.price_samples(CUADRO, limit=50)
            # Sin commit: la unidad de trabajo deshace al salir.
        return len(invoiced), len(samples)

    # Dentro de la transacción que excluye, ni el total ni el precio lo ven…
    assert asyncio.run(exclude_and_roll_back()) == (0, 2)
    # …y si no se confirma, vuelve a contar.
    assert _total_last_year(app_factory, tenant_id) == _money("1020.00")
