"""Propuesta de precios y sugerencias del catálogo contra PostgreSQL (ADR-023, RN-06 a RN-10, D9).

El escenario de ``conftest.py``: en la cuenta A, «cuadro eléctrico» en F2
(850, emitida el 18/11/2026, sin unidad), H1 (800, 14/03/2026, «ud») y H2
(820, 10/06/2025, «ud»); «cableado» por metros en H1 y H2; un presupuesto del
histórico aprobado (HQ) con las mismas dos líneas. En la cuenta B, el mismo
concepto a 5000 y 9000: nunca puede contar en A, ni lo de A en B (RN-10).
"""

import asyncio
from datetime import UTC, date, datetime

import pytest

from kapataz.application.use_cases.catalog.suggestions import (
    AcceptCatalogSuggestion,
    CatalogSuggestionUnavailableError,
    DismissCatalogSuggestion,
    ListCatalogSuggestions,
)
from kapataz.application.use_cases.prices.propose_quote_lines import (
    LinePriceRequest,
    ProposeQuoteLines,
    SimilarQuoteLine,
    SimilarQuoteNotFoundError,
)
from kapataz.application.use_cases.queries.usual_price import GetUsualPrice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import PriceReferenceKind, PriceSourceKind
from kapataz.domain.catalog.model import CatalogItemOrigin
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.integration.queries.conftest import CUADRO, TODAY

pytestmark = pytest.mark.req("RN-07")

# Dentro de 25 meses, H2 (10/06/2025) ya está fuera de la ventana de 36 meses.
LATER = datetime(2028, 7, 1, 10, tzinfo=UTC)


def _propose(app_factory, tenant_id, *requests, now=TODAY):
    return asyncio.run(
        ProposeQuoteLines(app_factory, FrozenClock(now)).execute(tenant_id, requests)
    )


def test_las_consultas_filtran_por_la_ventana(app_factory, scenario):
    async def run():
        async with app_factory() as uow:
            await uow.set_tenant(scenario.a.tenant_id)
            recent = await uow.billing_queries.price_samples(
                CUADRO, since=date(2026, 1, 1), limit=50
            )
            lines = await uow.billing_queries.priced_lines(since=date(2025, 1, 1), limit=50)
            return recent, lines

    recent, lines = asyncio.run(run())

    assert {sample.ref.id for sample in recent} == {scenario.f2.id, scenario.h1[0].id}
    # Ni rectificativas, ni borradores, ni presupuestos, ni lo que está en revisión.
    assert sorted((line.ref.id, line.description) for line in lines) == sorted(
        [
            (scenario.f1.id, "Mano de obra"),
            (scenario.f1.id, "Material"),
            (scenario.f2.id, CUADRO),
            (scenario.h1[0].id, CUADRO),
            (scenario.h1[0].id, "Cableado"),
            (scenario.h2[0].id, CUADRO),
            (scenario.h2[0].id, "Cableado"),
        ]
    )


@pytest.mark.req("RN-06")
def test_la_propuesta_es_la_mediana_de_la_ventana(app_factory, scenario):
    request = LinePriceRequest(description="Cuadro electrico", unit="ud")

    [now] = _propose(app_factory, scenario.a.tenant_id, request)
    [later] = _propose(app_factory, scenario.a.tenant_id, request, now=LATER)

    assert now.proposal.source.kind is PriceSourceKind.HISTORY_MEDIAN
    assert now.proposal.unit_price == Money.of("820.00")
    assert (now.proposal.source.minimum, now.proposal.source.maximum) == (
        Money.of("800.00"),
        Money.of("850.00"),
    )
    # Sin H2 quedan dos: se avisa y no se propone (RN-07).
    assert later.proposal.unit_price is None
    assert later.proposal.needs_more_samples


def test_el_chat_y_el_editor_dan_la_misma_cifra(app_factory, scenario):
    usual = asyncio.run(
        GetUsualPrice(app_factory, FrozenClock(TODAY)).execute(
            scenario.a.tenant_id, "cableado", unit="m"
        )
    )
    [proposal] = _propose(
        app_factory, scenario.a.tenant_id, LinePriceRequest(description="Cableado", unit="m")
    )

    assert usual.price is not None
    assert proposal.proposal.usual == usual.price
    assert usual.price.sample_count == 2


@pytest.mark.req("RN-06")
def test_el_presupuesto_parecido_puede_ser_del_historico(app_factory, scenario):
    hq_document, _ = scenario.hq
    cited = SimilarQuoteLine(
        reference_kind=PriceReferenceKind.HISTORICAL_QUOTE,
        reference_id=hq_document.id,
        position=2,
    )

    [result] = _propose(
        app_factory,
        scenario.a.tenant_id,
        LinePriceRequest(description="Cableado", unit="m", similar_quote=cited),
    )

    assert result.proposal.source.kind is PriceSourceKind.SIMILAR_QUOTE
    assert result.proposal.source.reference_id == hq_document.id
    assert result.proposal.unit_price == Money.of("10.00")


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_un_presupuesto_parecido_de_otra_cuenta_no_existe(app_factory, scenario):
    hq_document, _ = scenario.hq
    h1_document, _ = scenario.h1
    from_b = SimilarQuoteLine(
        reference_kind=PriceReferenceKind.HISTORICAL_QUOTE,
        reference_id=hq_document.id,
        position=1,
    )
    an_invoice = SimilarQuoteLine(
        reference_kind=PriceReferenceKind.HISTORICAL_QUOTE,
        reference_id=h1_document.id,
        position=1,
    )
    app_quote = SimilarQuoteLine(
        reference_kind=PriceReferenceKind.QUOTE, reference_id=scenario.p1.id, position=1
    )

    for tenant_id, cited in (
        (scenario.b.tenant_id, from_b),
        (scenario.b.tenant_id, app_quote),
        # Una factura del histórico no es un presupuesto parecido.
        (scenario.a.tenant_id, an_invoice),
    ):
        with pytest.raises(SimilarQuoteNotFoundError):
            _propose(
                app_factory, tenant_id, LinePriceRequest(description=CUADRO, similar_quote=cited)
            )


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_las_muestras_de_otra_cuenta_no_cuentan(app_factory, scenario):
    request = LinePriceRequest(description=CUADRO)

    [in_b] = _propose(app_factory, scenario.b.tenant_id, request)

    # B solo tiene sus dos: 5000 y 9000. Con las tres de A propondría precio.
    assert in_b.proposal.unit_price is None
    assert in_b.proposal.usual is not None
    assert in_b.proposal.usual.sample_count == 2
    assert in_b.proposal.usual.minimum == Money.of("5000.00")


@pytest.mark.req("RF-CF-02")
@pytest.mark.req("RN-10")
def test_sugerencias_y_aceptacion_en_cada_cuenta(app_factory, scenario):
    clock = FrozenClock(TODAY)
    suggestions = ListCatalogSuggestions(app_factory, clock)
    accept = AcceptCatalogSuggestion(app_factory, clock, FakeSubscriptions())

    in_a = asyncio.run(suggestions.execute(scenario.a.tenant_id))
    in_b = asyncio.run(suggestions.execute(scenario.b.tenant_id))
    with pytest.raises(CatalogSuggestionUnavailableError):
        asyncio.run(accept.execute(scenario.b.tenant_id, concept=CUADRO, unit="ud"))
    item = asyncio.run(accept.execute(scenario.a.tenant_id, concept=CUADRO, unit="ud"))
    after = asyncio.run(suggestions.execute(scenario.a.tenant_id))

    # «Cableado» solo está dos veces; en B, el cuadro también (RN-07).
    assert [(s.concept, s.unit, s.usual.median, s.usual.sample_count) for s in in_a] == [
        (CUADRO, "ud", Money.of("820.00"), 3)
    ]
    assert in_b == ()
    assert (item.origin, item.reference_price, item.tenant_id) == (
        CatalogItemOrigin.HISTORY,
        Money.of("820.00"),
        scenario.a.tenant_id,
    )
    assert after == ()
    [proposal] = _propose(app_factory, scenario.a.tenant_id, LinePriceRequest(description=CUADRO))
    assert proposal.proposal.source.kind is PriceSourceKind.CATALOG
    [in_b_after] = _propose(app_factory, scenario.b.tenant_id, LinePriceRequest(description=CUADRO))
    assert in_b_after.catalog_item is None


@pytest.mark.req("RF-CF-02")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_descartar_una_sugerencia_solo_vale_en_su_cuenta(app_factory, scenario):
    clock = FrozenClock(TODAY)
    suggestions = ListCatalogSuggestions(app_factory, clock)
    dismiss = DismissCatalogSuggestion(app_factory, clock, FakeSubscriptions())

    asyncio.run(dismiss.execute(scenario.b.tenant_id, concept=CUADRO, unit=None))
    still = asyncio.run(suggestions.execute(scenario.a.tenant_id))
    asyncio.run(dismiss.execute(scenario.a.tenant_id, concept=CUADRO.upper(), unit="ud"))
    after = asyncio.run(suggestions.execute(scenario.a.tenant_id))

    assert [s.concept for s in still] == [CUADRO]
    assert after == ()
