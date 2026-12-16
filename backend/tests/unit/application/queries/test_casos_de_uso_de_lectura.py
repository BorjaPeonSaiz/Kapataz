"""Casos de uso de lectura con el puerto guionizado: sumas, agrupación, límites y cuenta (RF-CO-04).

Lo que pasa en PostgreSQL (dos fuentes, rectificativas, RLS) se prueba en
``tests/integration/queries``. Aquí, lo que hace la aplicación con lo que
devuelve el puerto.
"""

import asyncio
from datetime import date, timedelta
from uuid import uuid4

import pytest

from kapataz.application.ports.billing_queries import (
    CustomerMatch,
    DateRange,
    InvoiceSource,
    PriceSample,
    SourceKind,
)
from kapataz.application.use_cases.prices.samples import PRICE_SAMPLE_FETCH_LIMIT, InvalidUnitError
from kapataz.application.use_cases.queries.common import (
    MAX_SUMMED_DOCUMENTS,
    CustomerNotFoundError,
    InvoicedGrouping,
    RelativePeriod,
)
from kapataz.application.use_cases.queries.list_invoices import InvoiceFilters, ListInvoices
from kapataz.application.use_cases.queries.list_quotes import ListQuotes, QuoteFilters
from kapataz.application.use_cases.queries.outstanding_payments import (
    MAX_OUTSTANDING_ITEMS,
    ListOutstandingPayments,
)
from kapataz.application.use_cases.queries.rank_customers import RankCustomers
from kapataz.application.use_cases.queries.search_customers import SearchCustomers
from kapataz.application.use_cases.queries.total_invoiced import MAX_CITED_SOURCES, TotalInvoiced
from kapataz.application.use_cases.queries.usual_price import MAX_CITED_SAMPLES, GetUsualPrice
from kapataz.domain.catalog.price_proposal import sample_window_start
from kapataz.domain.customers.model import CustomerId
from tests.unit.application.queries.support import (
    TODAY,
    add_customer,
    clock,
    invoiced,
    money,
    ref,
    setup,
    unpaid,
)

pytestmark = pytest.mark.req("RF-CO-04")

_DECEMBER = DateRange(date(2026, 12, 1), date(2026, 12, 31))


# ----------------------------------------------------------------- total facturado


@pytest.mark.req("RF-CO-03")
@pytest.mark.req("RF-CO-05")
def test_total_resuelve_el_periodo_con_el_reloj_y_suma_neto_por_origen():
    factory, tenant = setup()
    customer = CustomerId(uuid4())
    factory.billing_queries.invoiced = (
        invoiced(customer, "1000.00"),
        invoiced(customer, "-200.00"),
        invoiced(customer, "800.00", rectified="900.00"),
        invoiced(customer, "500.00", kind=SourceKind.HISTORICAL_INVOICE),
    )

    result = asyncio.run(
        TotalInvoiced(factory, clock()).execute(tenant, period=RelativePeriod.THIS_MONTH)
    )

    [(name, called_tenant, arguments)] = factory.billing_queries.calls
    assert (name, called_tenant) == ("invoiced_documents", tenant)
    assert arguments == {
        "period": _DECEMBER,
        "customer_id": None,
        "limit": MAX_SUMMED_DOCUMENTS + 1,
    }
    assert result.period == _DECEMBER
    # 1000 - 200 + (800 - 900) = 700 emitido; 500 importado.
    assert result.amounts.issued.base == money("700.00")
    assert result.amounts.issued.tax == money("147.00")
    assert result.amounts.imported.base == money("500.00")
    assert result.amounts.total.base == money("1200.00")
    assert result.amounts.total.document_count == 4
    assert [source.base for source in result.sources] == [
        money("1000.00"),
        money("-200.00"),
        money("-100.00"),
        money("500.00"),
    ]
    assert result.groups == ()


def test_total_sin_facturas_es_cero():
    factory, tenant = setup()
    result = asyncio.run(TotalInvoiced(factory, clock()).execute(tenant, period=_DECEMBER))
    assert result.amounts.total.total == money("0")
    assert result.amounts.total.document_count == 0
    assert result.sources == ()


def test_total_por_mes_en_orden_de_fechas():
    factory, tenant = setup()
    customer = CustomerId(uuid4())
    factory.billing_queries.invoiced = (
        invoiced(customer, "300.00", issued=date(2026, 11, 2)),
        invoiced(customer, "100.00", issued=date(2026, 3, 30)),
        invoiced(customer, "50.00", issued=date(2026, 11, 30)),
    )

    result = asyncio.run(
        TotalInvoiced(factory, clock()).execute(
            tenant, period=RelativePeriod.THIS_YEAR, group_by=InvoicedGrouping.MONTH
        )
    )

    assert [(g.period, g.amounts.total.base) for g in result.groups] == [
        (DateRange(date(2026, 3, 1), date(2026, 3, 31)), money("100.00")),
        (DateRange(date(2026, 11, 1), date(2026, 11, 30)), money("350.00")),
    ]
    assert all(g.customer_id is None for g in result.groups)


def test_total_por_cliente_de_mayor_a_menor():
    factory, tenant = setup()
    small, big = CustomerId(uuid4()), CustomerId(uuid4())
    factory.billing_queries.invoiced = (
        invoiced(small, "100.00", name="Pequeño"),
        invoiced(big, "900.00", name="Grande"),
        invoiced(small, "50.00", name="Pequeño", kind=SourceKind.HISTORICAL_INVOICE),
    )

    result = asyncio.run(
        TotalInvoiced(factory, clock()).execute(
            tenant, period=_DECEMBER, group_by=InvoicedGrouping.CUSTOMER
        )
    )

    assert [(g.customer_id, g.customer_name, g.amounts.total.base) for g in result.groups] == [
        (big, "Grande", money("900.00")),
        (small, "Pequeño", money("150.00")),
    ]
    assert result.groups[1].amounts.imported.base == money("50.00")


def test_total_cita_como_mucho_un_tope_de_fuentes_pero_suma_todas():
    factory, tenant = setup()
    customer = CustomerId(uuid4())
    factory.billing_queries.invoiced = tuple(
        invoiced(customer, "1.00") for _ in range(MAX_CITED_SOURCES + 1)
    )

    result = asyncio.run(TotalInvoiced(factory, clock()).execute(tenant, period=_DECEMBER))

    assert len(result.sources) == MAX_CITED_SOURCES
    assert result.sources_truncated
    assert result.amounts.total.base == money(f"{MAX_CITED_SOURCES + 1}.00")


@pytest.mark.req("RN-10")
def test_un_cliente_que_no_es_de_la_cuenta_no_existe():
    factory, tenant = setup()
    other_tenant_customer = add_customer(factory, setup()[1])

    with pytest.raises(CustomerNotFoundError):
        asyncio.run(
            TotalInvoiced(factory, clock()).execute(
                tenant, period=_DECEMBER, customer_id=other_tenant_customer
            )
        )
    # No llega a preguntar al puerto.
    assert factory.billing_queries.calls == []


def test_total_de_un_cliente_de_la_cuenta():
    factory, tenant = setup()
    customer = add_customer(factory, tenant)

    asyncio.run(
        TotalInvoiced(factory, clock()).execute(tenant, period=_DECEMBER, customer_id=customer)
    )

    [(_, _, arguments)] = factory.billing_queries.calls
    assert arguments["customer_id"] == customer


# ----------------------------------------------------------------- ranking


def test_ranking_solo_con_base_positiva_y_hasta_el_limite():
    factory, tenant = setup()
    first, second, third, refunded = (CustomerId(uuid4()) for _ in range(4))
    factory.billing_queries.invoiced = (
        invoiced(second, "500.00"),
        invoiced(first, "700.00"),
        invoiced(third, "100.00"),
        invoiced(refunded, "300.00"),
        invoiced(refunded, "-300.00"),
    )

    result = asyncio.run(RankCustomers(factory, clock()).execute(tenant, period=_DECEMBER, limit=2))

    assert [(r.position, r.customer_id) for r in result.ranking] == [(1, first), (2, second)]
    # Cuenta los que tienen algo facturado, aunque no quepan en el ranking.
    assert result.customer_count == 3


@pytest.mark.parametrize("limit", [0, 21])
def test_ranking_con_un_limite_fuera_de_rango(limit):
    factory, tenant = setup()
    with pytest.raises(ValueError, match="resultados"):
        asyncio.run(RankCustomers(factory, clock()).execute(tenant, period=_DECEMBER, limit=limit))


# ----------------------------------------------------------------- clientes


@pytest.mark.req("RF-CO-05")
def test_buscar_clientes_normaliza_los_espacios():
    factory, tenant = setup()
    match = CustomerMatch(id=CustomerId(uuid4()), name="Construcciones Ruiz")
    factory.billing_queries.customers = (match,)

    result = asyncio.run(SearchCustomers(factory).execute(tenant, "  construcciones   ruiz "))

    assert result.matches == (match,)
    [(_, _, arguments)] = factory.billing_queries.calls
    assert arguments == {"text": "construcciones ruiz", "limit": 5}


@pytest.mark.parametrize(("text", "limit"), [("   ", 5), ("x" * 121, 5), ("ruiz", 11)])
def test_buscar_clientes_rechaza_texto_vacio_largo_o_limite(text, limit):
    factory, tenant = setup()
    with pytest.raises(ValueError):  # noqa: PT011 - dos mensajes distintos
        asyncio.run(SearchCustomers(factory).execute(tenant, text, limit=limit))


# ----------------------------------------------------------------- precio habitual


def _sample(amount: str, issued: date = TODAY, unit: str | None = None) -> PriceSample:
    return PriceSample(
        ref=ref(issued=issued),
        description="Punto de luz",
        unit_price=money(amount),
        quantity=None,
        unit=unit,
    )


@pytest.mark.req("RN-07")
def test_precio_habitual_marca_los_atipicos_y_cita_un_tope():
    factory, tenant = setup()
    # Del más reciente al más antiguo, como los devuelve el puerto.
    amounts = ["5000.00", "52.00"] + ["50.00"] * (MAX_CITED_SAMPLES - 1)
    factory.billing_queries.samples = tuple(
        _sample(amount, TODAY - timedelta(days=day)) for day, amount in enumerate(amounts)
    )

    result = asyncio.run(GetUsualPrice(factory, clock()).execute(tenant, "  punto de   luz "))

    [(_, _, arguments)] = factory.billing_queries.calls
    assert arguments == {
        "concept": "punto de luz",
        "since": sample_window_start(TODAY),
        "limit": PRICE_SAMPLE_FETCH_LIMIT,
    }
    assert result.price is not None
    assert result.price.median == money("50.00")
    # 52,00 se aleja un 4 %: no es atípico aunque la MAD sea cero (ADR-023).
    assert result.price.excluded_count == 1
    assert result.price.maximum == money("52.00")
    assert len(result.samples) == MAX_CITED_SAMPLES
    assert result.samples_truncated
    assert not result.capped
    assert result.samples[0].outlier
    assert not any(sample.outlier for sample in result.samples[1:])


@pytest.mark.req("RN-07")
def test_precio_habitual_con_la_ventana_de_36_meses_y_la_unidad_de_la_linea():
    factory, tenant = setup()
    old = TODAY - timedelta(days=3 * 366)
    factory.billing_queries.samples = (
        _sample("45.00", unit="ud"),
        _sample("46.00", unit="Uds."),
        _sample("44.00"),
        _sample("12.00", unit="m"),
        _sample("10.00", old, unit="ud"),
    )
    use_case = GetUsualPrice(factory, clock())

    by_unit = asyncio.run(use_case.execute(tenant, "punto de luz", unit="ud"))
    any_unit = asyncio.run(use_case.execute(tenant, "punto de luz"))

    assert by_unit.price is not None
    # La de metros no cuenta; la que no trae unidad sí; la de hace más de 36 meses, no.
    assert (by_unit.price.median, by_unit.price.sample_count) == (money("45.00"), 3)
    assert any_unit.price is not None
    assert any_unit.price.sample_count + any_unit.price.excluded_count == 4


@pytest.mark.req("RN-07")
def test_precio_habitual_rechaza_una_unidad_no_valida():
    factory, tenant = setup()
    with pytest.raises(InvalidUnitError):
        asyncio.run(GetUsualPrice(factory, clock()).execute(tenant, "punto de luz", unit=" ud"))


@pytest.mark.req("RF-CO-06")
def test_precio_habitual_sin_muestras():
    factory, tenant = setup()
    result = asyncio.run(GetUsualPrice(factory, clock()).execute(tenant, "tejado"))
    assert (result.price, result.samples, result.samples_truncated) == (None, (), False)


@pytest.mark.parametrize("concept", ["", "  ", "x" * 121])
def test_precio_habitual_rechaza_un_concepto_vacio_o_largo(concept):
    factory, tenant = setup()
    with pytest.raises(ValueError, match="concepto"):
        asyncio.run(GetUsualPrice(factory, clock()).execute(tenant, concept))


# ----------------------------------------------------------------- listados


def test_listar_facturas_pide_uno_mas_para_saber_si_hay_mas():
    factory, tenant = setup()
    factory.billing_queries.invoices = ()

    result = asyncio.run(
        ListInvoices(factory, clock()).execute(
            tenant,
            InvoiceFilters(period=RelativePeriod.LAST_MONTH, source=InvoiceSource.ISSUED),
            limit=3,
        )
    )

    [(_, _, arguments)] = factory.billing_queries.calls
    assert arguments == {
        "period": DateRange(date(2026, 11, 1), date(2026, 11, 30)),
        "customer_id": None,
        "source": InvoiceSource.ISSUED,
        "limit": 4,
    }
    assert (result.items, result.truncated) == ((), False)


def test_listar_facturas_sin_periodo_no_lo_resuelve():
    factory, tenant = setup()
    result = asyncio.run(ListInvoices(factory, clock()).execute(tenant))
    assert result.period is None
    assert factory.billing_queries.calls[0][2]["period"] is None


@pytest.mark.parametrize("limit", [0, 51])
def test_listar_facturas_con_un_limite_fuera_de_rango(limit):
    factory, tenant = setup()
    with pytest.raises(ValueError, match="resultados"):
        asyncio.run(ListInvoices(factory, clock()).execute(tenant, limit=limit))


def test_listar_presupuestos_con_estados_deja_fuera_el_historico():
    from kapataz.domain.billing.quote import QuoteStatus  # noqa: PLC0415

    factory, tenant = setup()
    asyncio.run(
        ListQuotes(factory, clock()).execute(
            tenant, QuoteFilters(statuses=frozenset({QuoteStatus.SENT}))
        )
    )
    asyncio.run(ListQuotes(factory, clock()).execute(tenant))

    with_statuses, without = (call[2] for call in factory.billing_queries.calls)
    assert with_statuses["include_historical"] is False
    assert without["include_historical"] is True


def test_listar_presupuestos_sin_ningun_estado_es_un_error():
    factory, tenant = setup()
    no_status = QuoteFilters(statuses=frozenset())
    with pytest.raises(ValueError, match="estado"):
        asyncio.run(ListQuotes(factory, clock()).execute(tenant, no_status))


# ----------------------------------------------------------------- pendientes de cobro


@pytest.mark.req("RF-FA-06")
@pytest.mark.req("RF-FA-14")
def test_pendientes_de_cobro_con_hoy_en_espana():
    factory, tenant = setup()
    factory.billing_queries.unpaid = (
        # Con garantía: de los 600,00 € que faltan han vencido 550,00 €.
        unpaid("1000.00", "400.00", overdue="550.00", due=date(2026, 11, 30), corrected=True),
        unpaid("500.00", due=TODAY),
        unpaid("300.00"),
    )

    result = asyncio.run(ListOutstandingPayments(factory, clock()).execute(tenant))

    assert result.today == TODAY
    assert [(item.pending, item.days_overdue) for item in result.items] == [
        (money("600.00"), 4),
        # Vence hoy: aún no está vencida.
        (money("500.00"), None),
        (money("300.00"), None),
    ]
    assert result.items[0].corrected_by_difference
    assert result.invoice_count == 3
    assert (result.total_pending, result.overdue_pending) == (money("1400.00"), money("550.00"))
    assert result.items[0].overdue_amount == money("550.00")
    assert not result.truncated
    assert factory.billing_queries.calls[-1][2]["today"] == TODAY


@pytest.mark.req("RF-FA-14")
def test_solo_las_vencidas():
    factory, tenant = setup()
    factory.billing_queries.unpaid = (
        unpaid("100.00", overdue="100.00", due=date(2026, 12, 3)),
        unpaid("100.00", due=TODAY),
        unpaid("100.00"),
    )

    result = asyncio.run(
        ListOutstandingPayments(factory, clock()).execute(tenant, only_overdue=True)
    )

    assert [item.days_overdue for item in result.items] == [1]


@pytest.mark.req("RF-FA-06")
def test_pendientes_de_cobro_corta_la_lista_pero_suma_todo():
    factory, tenant = setup()
    factory.billing_queries.unpaid = tuple(
        unpaid("10.00") for _ in range(MAX_OUTSTANDING_ITEMS + 2)
    )

    result = asyncio.run(ListOutstandingPayments(factory, clock()).execute(tenant))

    assert len(result.items) == MAX_OUTSTANDING_ITEMS
    assert result.invoice_count == MAX_OUTSTANDING_ITEMS + 2
    assert result.total_pending == money(f"{10 * (MAX_OUTSTANDING_ITEMS + 2)}.00")
    assert result.truncated


@pytest.mark.req("RN-10")
def test_sin_cuenta_fijada_el_puerto_no_responde():
    from kapataz.application.ports.repositories import TenantNotSetError  # noqa: PLC0415

    factory, _ = setup()

    async def without_tenant():
        async with factory() as uow:
            return await uow.billing_queries.unpaid_invoices(customer_id=None, limit=1, today=TODAY)

    with pytest.raises(TenantNotSetError):
        asyncio.run(without_tenant())
