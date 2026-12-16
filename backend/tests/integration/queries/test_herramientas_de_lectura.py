"""Casos de uso de las herramientas de lectura contra PostgreSQL real (RF-CO-04, §4.6).

Clientes, ranking, precio habitual, listados y pendientes de cobro con las dos
fuentes del escenario de ``conftest.py``. El total facturado y la exclusión
tienen sus propios ficheros (ADR-017).
"""

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from kapataz.application.ports.billing_queries import DateRange, InvoiceSource, SourceKind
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
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.ids import QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import PriceSource, Quote, QuoteLine, QuoteStatus, QuoteVersion
from kapataz.domain.spain_time import spain_date
from kapataz.infrastructure.clock import FrozenClock
from tests.integration.queries.conftest import CUADRO, TODAY, Scenario

pytestmark = pytest.mark.req("RF-CO-04")


def _money(amount: str) -> Money:
    return Money(Decimal(amount))


def _app_quote(
    scenario: Scenario, number: int, created: datetime, sent: tuple[datetime | None, ...]
) -> Quote:
    """Un presupuesto de López con una versión por cada envío; ``None``, sin enviar."""
    assert scenario.a.lopez is not None
    versions = tuple(
        QuoteVersion(
            id=QuoteVersionId(uuid4()),
            version=position,
            lines=(
                QuoteLine(
                    id=QuoteLineId(uuid4()),
                    description="Pintura",
                    quantity=Quantity.one(),
                    unit_price=_money("500.00"),
                    price_source=PriceSource.manual(),
                ),
            ),
            recipient_type=RecipientType.BUSINESS,
            dwelling_over_two_years=None,
            valid_until=None if at is None else spain_date(at) + timedelta(days=30),
            validity_days=30,
            created_at=created if position == 1 else at or created,
            sent_at=at,
        )
        for position, at in enumerate(sent, start=1)
    )
    return Quote(
        id=QuoteId(uuid4()),
        tenant_id=scenario.a.tenant_id,
        customer_id=scenario.a.lopez,
        number=DocumentNumber(Series.quotes(), 2026, number),
        status=QuoteStatus.DRAFT if sent[-1] is None else QuoteStatus.SENT,
        versions=versions,
        created_at=created,
    )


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


@pytest.mark.req("RF-CO-04")
def test_un_presupuesto_lleva_la_fecha_de_su_ultimo_envio(app_factory, scenario):
    """Creado en agosto, enviado el 30/09 y otra vez el 1/10 (hora de España): es de octubre."""
    created = datetime(2026, 8, 20, 9, tzinfo=UTC)
    first_sent = datetime(2026, 9, 30, 10, tzinfo=UTC)
    # Las 00:30 del 1 de octubre en España.
    last_sent = datetime(2026, 9, 30, 22, 30, tzinfo=UTC)
    sent = _app_quote(scenario, 7, created, (first_sent, last_sent))
    draft = _app_quote(scenario, 8, created, (None,))

    async def add() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(scenario.a.tenant_id)
            await uow.quotes.add(sent)
            await uow.quotes.add(draft)
            await uow.commit()

    asyncio.run(add())
    use_case = ListQuotes(app_factory, FrozenClock(TODAY))

    def listed(start: date, end: date) -> list[tuple[str | None, date]]:
        filters = QuoteFilters(period=DateRange(start, end), customer_id=scenario.a.lopez)
        result = asyncio.run(use_case.execute(scenario.a.tenant_id, filters))
        return [(item.ref.number, item.ref.issue_date) for item in result.items]

    assert listed(date(2026, 10, 1), date(2026, 10, 31)) == [("P-2026-0007", date(2026, 10, 1))]
    assert listed(date(2026, 9, 1), date(2026, 9, 30)) == []
    # El que no se ha enviado nunca va por su alta.
    assert listed(date(2026, 8, 1), date(2026, 8, 31)) == [("P-2026-0008", date(2026, 8, 20))]
    assert [number for number, _ in listed(date(2026, 8, 1), date(2026, 10, 31))] == [
        "P-2026-0007",
        "P-2026-0008",
    ]


@pytest.mark.req("RF-FA-06")
def test_pendientes_de_cobro(app_factory, scenario):
    use_case = ListOutstandingPayments(app_factory, FrozenClock(TODAY))
    result = asyncio.run(use_case.execute(scenario.a.tenant_id))

    # F2 está sustituida por R2; R1 rebaja el saldo que comparte con F1.
    assert [item.ref.id for item in result.items] == [scenario.f1.id, scenario.r2.id]
    f1, r2 = result.items
    assert (f1.collectible, f1.paid, f1.pending) == (
        _money("1210.00"),
        _money("500.00"),
        _money("710.00"),
    )
    assert (f1.days_overdue, f1.corrected_by_difference) == (6, True)
    assert (r2.pending, r2.overdue) == (_money("968.00"), False)
    assert (result.total_pending, result.overdue_pending) == (
        _money("1678.00"),
        _money("710.00"),
    )


@pytest.mark.req("RF-FA-14")
def test_pendientes_de_cobro_solo_vencidas(app_factory, scenario):
    use_case = ListOutstandingPayments(app_factory, FrozenClock(TODAY))
    result = asyncio.run(use_case.execute(scenario.a.tenant_id, only_overdue=True))

    assert [item.ref.id for item in result.items] == [scenario.f1.id]
