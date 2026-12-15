"""ProposeQuoteLines: candidatos de cada línea en la cuenta y la prioridad de P1 (ADR-023, RN-06).

Con el doble en memoria. Las muestras están guionizadas (el doble devuelve las
mismas para cualquier concepto); la búsqueda de texto y su aislamiento se
prueban contra PostgreSQL.
"""

import asyncio
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from kapataz.application.use_cases.prices.propose_quote_lines import (
    MAX_PROPOSED_LINES,
    LineCatalogItemNotFoundError,
    LinePriceRequest,
    ProposeQuoteLines,
    SimilarQuoteLine,
    SimilarQuoteNotFoundError,
    TooManyProposedLinesError,
)
from kapataz.application.use_cases.prices.samples import PRICE_SAMPLE_FETCH_LIMIT
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import PriceReferenceKind, PriceSourceKind, Quote
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId, CatalogItemOrigin
from kapataz.domain.catalog.price_proposal import sample_window_start
from kapataz.infrastructure.clock import FrozenClock
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.price_support import price_sample
from tests.quote_support import add_named_customer, add_quote, draft_version, quote_line

pytestmark = pytest.mark.req("RN-06")

NOW = datetime(2026, 12, 10, 9, tzinfo=UTC)
TODAY = date(2026, 12, 10)
SENT_AT = datetime(2026, 11, 20, 9, tzinfo=UTC)


def _factory(*amounts: str, unit: str | None = "ud") -> MemoryUnitOfWorkFactory:
    factory = MemoryUnitOfWorkFactory()
    factory.billing_queries.samples = tuple(
        price_sample("Punto de luz", amount, issued=TODAY - timedelta(days=day), unit=unit)
        for day, amount in enumerate(amounts)
    )
    return factory


def _use_case(factory: MemoryUnitOfWorkFactory) -> ProposeQuoteLines:
    return ProposeQuoteLines(factory, FrozenClock(NOW))


def _add_item(
    factory: MemoryUnitOfWorkFactory, tenant: TenantId, concept: str = "Punto de luz"
) -> CatalogItem:
    item = CatalogItem(
        id=CatalogItemId(uuid4()),
        tenant_id=tenant,
        concept=concept,
        unit="ud",
        reference_price=Money.of("50.00"),
        origin=CatalogItemOrigin.MANUAL,
        is_material=False,
        created_at=NOW,
    )

    async def add() -> None:
        async with factory() as uow:
            await uow.set_tenant(tenant)
            await uow.catalog.add(item)
            await uow.commit()

    asyncio.run(add())
    return item


@pytest.mark.req("RN-07")
def test_pide_las_muestras_de_la_ventana_y_propone_la_mediana():
    factory, tenant = _factory("44.00", "45.00", "46.00"), TenantId(uuid4())

    [result] = asyncio.run(
        _use_case(factory).execute(tenant, [LinePriceRequest(description="Punto  de luz")])
    )

    [(name, called_tenant, arguments)] = factory.billing_queries.calls
    assert (name, called_tenant) == ("price_samples", tenant)
    assert arguments == {
        "concept": "Punto de luz",
        "since": sample_window_start(TODAY),
        "limit": PRICE_SAMPLE_FETCH_LIMIT,
    }
    assert result.proposal.source.kind is PriceSourceKind.HISTORY_MEDIAN
    assert result.proposal.unit_price == Money.of("45.00")
    assert result.catalog_item is None


def test_el_concepto_del_catalogo_que_se_llama_igual_gana_y_se_devuelve():
    factory, tenant = _factory("44.00", "45.00", "46.00"), TenantId(uuid4())
    item = _add_item(factory, tenant, concept="Punto de Luz.")

    [result] = asyncio.run(
        _use_case(factory).execute(
            tenant, [LinePriceRequest(description="punto de luz", unit="ud")]
        )
    )

    assert result.proposal.source.kind is PriceSourceKind.CATALOG
    assert result.proposal.source.reference_id == item.id
    assert result.catalog_item == item


def test_un_concepto_del_catalogo_de_otra_cuenta_no_existe():
    factory, tenant = _factory(), TenantId(uuid4())
    foreign = _add_item(factory, TenantId(uuid4()))

    with pytest.raises(LineCatalogItemNotFoundError):
        asyncio.run(
            _use_case(factory).execute(
                tenant, [LinePriceRequest(description="Punto de luz", catalog_item_id=foreign.id)]
            )
        )
    # Por su nombre tampoco aparece.
    [result] = asyncio.run(
        _use_case(factory).execute(tenant, [LinePriceRequest(description="Punto de luz")])
    )
    assert result.catalog_item is None


def _sent_quote(factory: MemoryUnitOfWorkFactory, tenant: TenantId, price: str | None) -> Quote:
    customer = asyncio.run(add_named_customer(factory, tenant, "Ana Gil"))
    version = draft_version(
        1,
        quote_line("30.00", description="Alicatado", unit="m2"),
        quote_line(price, description="Punto de luz", unit="ud"),
    )
    return asyncio.run(add_quote(factory, tenant, customer, sent_at=SENT_AT, version=version))


def test_el_presupuesto_parecido_pedido_gana_al_catalogo():
    factory, tenant = _factory("44.00", "45.00", "46.00"), TenantId(uuid4())
    _add_item(factory, tenant)
    quote = _sent_quote(factory, tenant, "48.00")
    cited = SimilarQuoteLine(
        reference_kind=PriceReferenceKind.QUOTE,
        reference_id=quote.id,
        position=2,
    )

    [result] = asyncio.run(
        _use_case(factory).execute(
            tenant,
            [LinePriceRequest(description="Punto de luz", unit="ud", similar_quote=cited)],
        )
    )

    assert result.proposal.unit_price == Money.of("48.00")
    assert result.proposal.source.kind is PriceSourceKind.SIMILAR_QUOTE
    assert result.proposal.source.reference_kind is PriceReferenceKind.QUOTE
    assert result.proposal.source.reference_id == quote.id
    assert not result.similar_quote_unpriced


@pytest.mark.req("RN-07")
def test_una_linea_citada_a_cero_no_se_usa_y_se_dice():
    factory, tenant = _factory("44.00", "45.00", "46.00"), TenantId(uuid4())
    # Un precio 0 puesto a propósito se envía, pero no es un precio que repetir.
    quote = _sent_quote(factory, tenant, "0.00")
    cited = SimilarQuoteLine(
        reference_kind=PriceReferenceKind.QUOTE,
        reference_id=quote.id,
        position=2,
    )

    [result] = asyncio.run(
        _use_case(factory).execute(
            tenant, [LinePriceRequest(description="Punto de luz", similar_quote=cited)]
        )
    )

    assert result.similar_quote_unpriced
    assert result.proposal.source.kind is PriceSourceKind.HISTORY_MEDIAN


@pytest.mark.req("RN-10")
@pytest.mark.parametrize("case", ["otra cuenta", "linea que no existe", "historico que no existe"])
def test_un_presupuesto_parecido_que_no_esta_en_la_cuenta_no_existe(case):
    factory, tenant = _factory(), TenantId(uuid4())
    owner = TenantId(uuid4()) if case == "otra cuenta" else tenant
    quote = _sent_quote(factory, owner, "48.00")
    cited = SimilarQuoteLine(
        reference_kind=PriceReferenceKind.HISTORICAL_QUOTE
        if case == "historico que no existe"
        else PriceReferenceKind.QUOTE,
        reference_id=quote.id,
        position=3 if case == "linea que no existe" else 1,
    )

    with pytest.raises(SimilarQuoteNotFoundError):
        asyncio.run(
            _use_case(factory).execute(
                tenant, [LinePriceRequest(description="Punto de luz", similar_quote=cited)]
            )
        )


def test_las_peticiones_se_validan():
    with pytest.raises(ValueError, match="concepto"):
        LinePriceRequest(description="   ")
    with pytest.raises(ValueError, match="1"):
        SimilarQuoteLine(reference_kind=PriceReferenceKind.QUOTE, reference_id=uuid4(), position=0)
    with pytest.raises(ValueError, match="app o del histórico"):
        SimilarQuoteLine(
            reference_kind=PriceReferenceKind.CATALOG_ITEM, reference_id=uuid4(), position=1
        )
    factory = _factory()
    requests = [LinePriceRequest(description="Punto de luz")] * (MAX_PROPOSED_LINES + 1)
    with pytest.raises(TooManyProposedLinesError):
        asyncio.run(_use_case(factory).execute(TenantId(uuid4()), requests))
