"""Las consultas de las herramientas del agente, acotadas en tiempo y en filas (S6-14).

Cada consulta de ``SqlBillingQueries`` fija ``statement_timeout`` en su
transacción (``SET LOCAL``) y lleva ``LIMIT``. Si se agota el tiempo, lanza
``BillingQueryTimeoutError`` sin el texto de PostgreSQL; al terminar la
transacción, la conexión vuelve al pool sin el tiempo máximo.
"""

import asyncio
from datetime import date

import pytest
from sqlalchemy import text

from kapataz.application.ports.billing_queries import BillingQueryTimeoutError, DateRange
from kapataz.infrastructure.persistence import billing_queries as module
from kapataz.infrastructure.persistence.billing_queries import STATEMENT_TIMEOUT, SqlBillingQueries

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.owasp("LLM10")]

_ALL = DateRange(date(2020, 1, 1), date(2026, 12, 31))


def _queries(uow) -> SqlBillingQueries:
    queries = uow.billing_queries
    assert isinstance(queries, SqlBillingQueries)
    return queries


def test_cada_consulta_fija_su_tiempo_maximo_solo_en_su_transaccion(app_factory, scenario):
    tenant_id = scenario.a.tenant_id

    async def run() -> tuple[str, str, str]:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            before = (await uow._session.execute(text("SHOW statement_timeout"))).scalar_one()
            await uow.billing_queries.invoiced_documents(period=_ALL, customer_id=None, limit=10)
            inside = (await uow._session.execute(text("SHOW statement_timeout"))).scalar_one()
        async with app_factory() as uow:
            after = (await uow._session.execute(text("SHOW statement_timeout"))).scalar_one()
        return before, inside, after

    before, inside, after = asyncio.run(run())

    assert inside == STATEMENT_TIMEOUT
    # SET LOCAL: la siguiente transacción vuelve a lo de antes.
    assert after == before
    assert before != STATEMENT_TIMEOUT


def test_lo_facturado_llega_como_mucho_hasta_el_limite(app_factory, scenario):
    tenant_id = scenario.a.tenant_id

    async def run(limit: int) -> int:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            documents = await uow.billing_queries.invoiced_documents(
                period=_ALL, customer_id=None, limit=limit
            )
        return len(documents)

    everything = asyncio.run(run(50))

    assert everything > 2
    assert asyncio.run(run(2)) == 2


def test_una_consulta_que_pasa_de_su_tiempo_lanza_un_error_sin_el_texto_de_postgres(
    app_factory, scenario, monkeypatch
):
    monkeypatch.setattr(module, "STATEMENT_TIMEOUT", "20ms")
    tenant_id = scenario.a.tenant_id

    async def run() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            queries = _queries(uow)
            await queries._bounded()
            await queries._run(text("SELECT pg_sleep(1)"))

    with pytest.raises(BillingQueryTimeoutError) as raised:
        asyncio.run(run())

    assert raised.value.slug == "consulta-sin-tiempo"
    assert raised.value.__cause__ is None
    assert "canceling statement" not in str(raised.value)


@pytest.mark.parametrize(
    "query",
    [
        "search_customers",
        "price_samples",
        "priced_lines",
        "list_invoices",
        "list_quotes",
        "unpaid_invoices",
    ],
)
def test_todas_las_consultas_fijan_el_tiempo_maximo(app_factory, scenario, query):
    tenant_id = scenario.a.tenant_id
    calls = {
        "search_customers": lambda q: q.search_customers("ruiz", limit=5),
        "price_samples": lambda q: q.price_samples("cuadro", limit=5),
        "priced_lines": lambda q: q.priced_lines(since=date(2024, 1, 1), limit=5),
        "list_invoices": lambda q: q.list_invoices(
            period=None, customer_id=None, source=None, limit=5
        ),
        "list_quotes": lambda q: q.list_quotes(
            period=None, customer_id=None, statuses=None, include_historical=True, limit=5
        ),
        "unpaid_invoices": lambda q: q.unpaid_invoices(customer_id=None, limit=5),
    }

    async def run() -> str:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await calls[query](uow.billing_queries)
            return (await uow._session.execute(text("SHOW statement_timeout"))).scalar_one()

    assert asyncio.run(run()) == STATEMENT_TIMEOUT
