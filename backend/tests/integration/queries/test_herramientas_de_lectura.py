"""Casos de uso de las herramientas de lectura contra PostgreSQL real (RF-CO-04, §4.6).

Clientes, ranking, precio habitual, listados y pendientes de cobro con las dos
fuentes del escenario de ``conftest.py``. El total facturado y la exclusión
tienen sus propios ficheros (ADR-017).
"""

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from kapataz.application.ports.billing_queries import InvoiceSource, SourceKind
from kapataz.application.use_cases.queries.common import RelativePeriod
from kapataz.application.use_cases.queries.list_invoices import InvoiceFilters, ListInvoices
from kapataz.application.use_cases.queries.list_quotes import (
    PENDING_RESPONSE,
    ListQuotes,
    QuoteFilters,
)
from kapataz.application.use_cases.queries.outstanding_payments import ListOutstandingPayments
from kapataz.application.use_cases.queries.rank_customers import RankCustomers
from kapataz.application.use_cases.queries.search_customers import SearchCustomers
from kapataz.application.use_cases.queries.usual_price import GetUsualPrice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.infrastructure.clock import FrozenClock
from tests.integration.queries.conftest import CUADRO, TODAY

pytestmark = pytest.mark.req("RF-CO-04")


def _money(amount: str) -> Money:
    return Money(Decimal(amount))


@pytest.mark.req("RF-CO-05")
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ruiz", ["Construcciones Ruiz"]),
        # Sin acentos ni mayúsculas, y con una parte del nombre.
        ("MARIA LOPEZ", ["María López Pérez"]),
        # Parecido, con una errata.
        ("Reformas Garzia", ["Reformas García"]),
        # Los comodines de LIKE se buscan como texto.
        ("%", []),
    ],
)
def test_buscar_clientes(app_factory, scenario, text, expected):
    result = asyncio.run(SearchCustomers(app_factory).execute(scenario.a.tenant_id, text))

    assert [match.name for match in result.matches] == expected


def test_ranking_de_clientes_por_base_neta(app_factory, scenario):
    use_case = RankCustomers(app_factory, FrozenClock(TODAY))
    result = asyncio.run(
        use_case.execute(scenario.a.tenant_id, period=RelativePeriod.THIS_YEAR, limit=1)
    )

    assert result.customer_count == 2
    [first] = result.ranking
    assert (first.position, first.customer_id) == (1, scenario.a.ruiz)
    assert first.amounts.total.base == _money("2000.00")
    assert {source.ref.id for source in first.sources} == {
        scenario.f1.id,
        scenario.r1.id,
        scenario.h1[0].id,
    }


@pytest.mark.req("RN-07")
def test_precio_habitual_con_muestras_rango_y_fuentes(app_factory, scenario):
    result = asyncio.run(
        GetUsualPrice(app_factory, FrozenClock(TODAY)).execute(
            scenario.a.tenant_id, "cuadro electrico"
        )
    )

    assert result.price is not None
    assert (result.price.median, result.price.minimum, result.price.maximum) == (
        _money("820.00"),
        _money("800.00"),
        _money("850.00"),
    )
    assert result.price.sample_count == 3
    assert result.price.is_reliable
    # F2 sí (ordinaria); R2 no (rectificativa); H1 y H2 del histórico.
    assert {(sample.ref.kind, sample.ref.id) for sample in result.samples} == {
        (SourceKind.ISSUED_INVOICE, scenario.f2.id),
        (SourceKind.HISTORICAL_INVOICE, scenario.h1[0].id),
        (SourceKind.HISTORICAL_INVOICE, scenario.h2[0].id),
    }
    assert {sample.description for sample in result.samples} == {CUADRO}


@pytest.mark.req("RF-CO-06")
@pytest.mark.parametrize("concept", ["fontanería de cobre", "de la"])
def test_precio_habitual_sin_muestras(app_factory, scenario, concept):
    result = asyncio.run(
        GetUsualPrice(app_factory, FrozenClock(TODAY)).execute(scenario.a.tenant_id, concept)
    )

    assert result.price is None
    assert result.samples == ()


def test_listar_facturas_de_las_dos_fuentes(app_factory, scenario):
    use_case = ListInvoices(app_factory, FrozenClock(TODAY))
    result = asyncio.run(use_case.execute(scenario.a.tenant_id))

    assert [item.ref.id for item in result.items] == [
        # Emitidas el 18/11, de la última a la primera; después, el histórico.
        scenario.r2.id,
        scenario.r1.id,
        scenario.f2.id,
        scenario.f1.id,
        scenario.h1[0].id,
        scenario.h2[0].id,
    ]
    assert not result.truncated
    f1 = result.items[3]
    assert (f1.base, f1.total, f1.due_date) == (
        _money("1250.00"),
        _money("1512.50"),
        date(2026, 11, 28),
    )


def test_listar_facturas_filtra_y_corta(app_factory, scenario):
    use_case = ListInvoices(app_factory, FrozenClock(TODAY))
    historical = asyncio.run(
        use_case.execute(
            scenario.a.tenant_id,
            InvoiceFilters(source=InvoiceSource.HISTORICAL, period=RelativePeriod.LAST_YEAR),
        )
    )
    first = asyncio.run(
        use_case.execute(scenario.a.tenant_id, InvoiceFilters(customer_id=scenario.a.ruiz), limit=1)
    )

    assert [item.ref.id for item in historical.items] == [scenario.h2[0].id]
    assert [item.ref.id for item in first.items] == [scenario.r1.id]
    assert first.truncated


def test_listar_presupuestos(app_factory, scenario):
    use_case = ListQuotes(app_factory, FrozenClock(TODAY))
    every = asyncio.run(use_case.execute(scenario.a.tenant_id))
    pending = asyncio.run(
        use_case.execute(scenario.a.tenant_id, QuoteFilters(statuses=PENDING_RESPONSE))
    )

    assert [(item.ref.kind, item.ref.id) for item in every.items] == [
        (SourceKind.QUOTE, scenario.p1.id),
        (SourceKind.HISTORICAL_QUOTE, scenario.hq[0].id),
    ]
    app_quote, historical_quote = every.items
    # La base del de la app la calcula el dominio con su versión vigente (RN-02).
    assert (app_quote.base, app_quote.status, app_quote.ref.number) == (
        _money("1000.00"),
        QuoteStatus.SENT,
        "P-2026-0001",
    )
    assert (historical_quote.base, historical_quote.status) == (_money("1000.00"), None)
    # Con filtro de estado, el histórico no sale: no tiene estado.
    assert [item.ref.id for item in pending.items] == [scenario.p1.id]


@pytest.mark.req("RF-FA-06")
def test_pendientes_de_cobro(app_factory, scenario):
    use_case = ListOutstandingPayments(app_factory, FrozenClock(TODAY))
    result = asyncio.run(use_case.execute(scenario.a.tenant_id))

    # F2 está sustituida por R2; R1 es negativa: no se cobra.
    assert [item.ref.id for item in result.items] == [scenario.f1.id, scenario.r2.id]
    f1, r2 = result.items
    assert (f1.collectible, f1.paid, f1.pending) == (
        _money("1512.50"),
        _money("500.00"),
        _money("1012.50"),
    )
    assert (f1.days_overdue, f1.corrected_by_difference) == (6, True)
    assert (r2.pending, r2.overdue) == (_money("968.00"), False)
    assert (result.total_pending, result.overdue_pending) == (
        _money("1980.50"),
        _money("1012.50"),
    )


@pytest.mark.req("RF-FA-14")
def test_pendientes_de_cobro_solo_vencidas(app_factory, scenario):
    use_case = ListOutstandingPayments(app_factory, FrozenClock(TODAY))
    result = asyncio.run(use_case.execute(scenario.a.tenant_id, only_overdue=True))

    assert [item.ref.id for item in result.items] == [scenario.f1.id]
