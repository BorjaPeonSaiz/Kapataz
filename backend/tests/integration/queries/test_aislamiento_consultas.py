"""Ninguna consulta del agente ve datos de otra cuenta (RN-10, RNF-13, ADR-024).

Dos barreras: el adaptador filtra por la cuenta fijada en la unidad de
trabajo y RLS lo vuelve a hacer en PostgreSQL. La primera parte prueba los
casos de uso; la segunda, que sin el filtro del código RLS sigue bastando.
Un cliente de otra cuenta se comporta como uno que no existe.
"""

import asyncio
from datetime import date
from uuid import uuid4

import pytest

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.use_cases.queries.common import CustomerNotFoundError
from kapataz.application.use_cases.queries.list_invoices import InvoiceFilters, ListInvoices
from kapataz.application.use_cases.queries.list_quotes import ListQuotes, QuoteFilters
from kapataz.application.use_cases.queries.outstanding_payments import ListOutstandingPayments
from kapataz.application.use_cases.queries.rank_customers import RankCustomers
from kapataz.application.use_cases.queries.search_customers import SearchCustomers
from kapataz.application.use_cases.queries.usual_price import GetUsualPrice
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.persistence.billing_queries import SqlBillingQueries
from kapataz.infrastructure.persistence.tenant_scope import TenantScope
from tests.integration.queries.conftest import CUADRO, TODAY

pytestmark = [pytest.mark.req("RN-10"), pytest.mark.req("RNF-13")]

_ALL = DateRange(date(2020, 1, 1), date(2026, 12, 31))


def test_cada_cuenta_ve_solo_lo_suyo(app_factory, scenario):
    clock = FrozenClock(TODAY)
    b = scenario.b.tenant_id
    b_document, _ = scenario.b_historical
    mine = {scenario.b_invoice.id, b_document.id}

    customers = asyncio.run(SearchCustomers(app_factory).execute(b, "Construcciones Ruiz"))
    ranking = asyncio.run(RankCustomers(app_factory, clock).execute(b, period=_ALL))
    price = asyncio.run(GetUsualPrice(app_factory, clock).execute(b, CUADRO))
    invoices = asyncio.run(ListInvoices(app_factory, clock).execute(b))
    quotes = asyncio.run(ListQuotes(app_factory, clock).execute(b))
    unpaid = asyncio.run(ListOutstandingPayments(app_factory, clock).execute(b))

    assert [match.id for match in customers.matches] == [scenario.b.ruiz]
    assert [row.customer_id for row in ranking.ranking] == [scenario.b.ruiz]
    assert {sample.ref.id for sample in price.samples} == mine
    assert {item.ref.id for item in invoices.items} == mine
    assert quotes.items == ()
    assert [item.ref.id for item in unpaid.items] == [scenario.b_invoice.id]


@pytest.mark.parametrize("tool", ["facturas", "presupuestos", "cobros"])
def test_un_cliente_de_otra_cuenta_no_existe(app_factory, scenario, tool):
    clock = FrozenClock(TODAY)
    b, foreign = scenario.b.tenant_id, scenario.a.ruiz
    run = {
        "facturas": lambda: ListInvoices(app_factory, clock).execute(
            b, InvoiceFilters(customer_id=foreign)
        ),
        "presupuestos": lambda: ListQuotes(app_factory, clock).execute(
            b, QuoteFilters(customer_id=foreign)
        ),
        "cobros": lambda: ListOutstandingPayments(app_factory, clock).execute(
            b, customer_id=foreign
        ),
    }[tool]

    with pytest.raises(CustomerNotFoundError):
        asyncio.run(run())


class _OtherTenantScope(TenantScope):
    """Un adaptador que se equivocara de cuenta en sus filtros: RLS es la segunda barrera."""

    def __init__(self, filter_tenant) -> None:
        super().__init__()
        self.set(filter_tenant)


def test_rls_basta_aunque_el_codigo_filtrara_por_otra_cuenta(app_factory, scenario):
    a, b = scenario.a.tenant_id, scenario.b.tenant_id

    async def query_b_filtering_by_a():
        async with app_factory() as uow:
            # La transacción es de B (RLS); el filtro del código pide A.
            await uow.set_tenant(b)
            session = uow._session
            queries = SqlBillingQueries(session, _OtherTenantScope(a))
            return (
                await queries.invoiced_documents(period=_ALL, customer_id=None, limit=50),
                await queries.search_customers("ruiz", limit=5),
                await queries.price_samples(CUADRO, limit=50),
                await queries.list_invoices(period=None, customer_id=None, source=None, limit=50),
                await queries.list_quotes(
                    period=None,
                    customer_id=None,
                    statuses=None,
                    include_historical=True,
                    limit=50,
                ),
                await queries.unpaid_invoices(customer_id=None, limit=50, today=date(2026, 12, 4)),
                await queries.printed_invoice_numbers(2025),
                await queries.printed_invoice_numbers(2026),
            )

    assert asyncio.run(query_b_filtering_by_a()) == ((), (), (), (), (), (), (), ())


def test_sin_cuenta_fijada_no_se_consulta(app_factory):
    from kapataz.application.ports.repositories import TenantNotSetError  # noqa: PLC0415

    async def without_tenant():
        async with app_factory() as uow:
            return await uow.billing_queries.search_customers(str(uuid4()), limit=1)

    with pytest.raises(TenantNotSetError):
        asyncio.run(without_tenant())
