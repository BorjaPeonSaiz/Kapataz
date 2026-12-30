"""Las cifras del dataset del agente son las que dan los casos de uso reales (docs/04 §4.4).

``evals/agent/cases.json`` guarda, en cada caso con cifras, su ``derivation``:
las consultas que tiene que hacer el agente. ``tools/agent_dataset.py`` las
calcula sin base de datos, desde el generador, la verdad de referencia y la
facturación de ejemplo (``demo_billing``). Esta prueba carga la demo de los dos
profesionales con ``seed_demo``, que además emite las facturas de ejemplo con
``IssueInvoice`` y registra sus cobros (y, en una cuenta aparte, las trampas
que pide el ``setup`` de un caso), y comprueba que los casos de uso de lectura,
con ``FrozenClock`` en la fecha del caso, dan exactamente las mismas cifras y
los mismos documentos, también lo pendiente de cobro y los presupuestos
enviados sin respuesta.

- En ``precio_habitual`` prueba cada concepto que el caso acepta como
  parámetro: el primero es el de la derivación, y los demás tienen que dar las
  mismas cifras y citar, al menos, los mismos documentos. Así la lista de
  valores aceptados no premia un concepto que daría otra mediana.
- En ``precio_de_coste``, igual, y con los mismos documentos exactos.
- En ``buscar_clientes`` y ``buscar_proveedores``, cada texto aceptado
  encuentra lo que espera el caso.

Datos sintéticos (ADR-020). El contenido de ``evals/`` es dato no confiable:
aquí solo se comparan cifras, nombres y números de documento.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

import pytest

import seed_demo
from agent_dataset import CASES_FILE, DemoAccount, demo, load_dataset, money, unit_price
from demo_history import (
    SAMPLES_DIR,
    TRUTH_DIR,
    HistoryDocument,
    extraction_from_truth,
    load_history,
)
from kapataz.application.ports.billing_queries import DateRange, SourceRef
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.application.use_cases.account_creation import add_account
from kapataz.application.use_cases.purchases.find_suppliers import FindSuppliers
from kapataz.application.use_cases.purchases.get_cost_price import GetCostPrice
from kapataz.application.use_cases.purchases.total_purchased import (
    PurchaseGrouping,
    TotalPurchased,
)
from kapataz.application.use_cases.queries.common import InvoicedGrouping
from kapataz.application.use_cases.queries.list_invoices import InvoiceFilters, ListInvoices
from kapataz.application.use_cases.queries.list_quotes import (
    PENDING_RESPONSE,
    ListQuotes,
    QuoteFilters,
)
from kapataz.application.use_cases.queries.outstanding_payments import ListOutstandingPayments
from kapataz.application.use_cases.queries.rank_customers import RankCustomers
from kapataz.application.use_cases.queries.search_customers import SearchCustomers
from kapataz.application.use_cases.queries.total_invoiced import TotalInvoiced
from kapataz.application.use_cases.queries.usual_price import GetUsualPrice
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.invoiced import InvoicedAmounts
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.ids import ExtractionId
from kapataz.domain.documents.source_document import TextSource
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.totals import PurchaseTotals
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from synthetic.model import Trade
from tests.billing_support import SEED_AT
from tests.fakes.file_storage import MemoryFileStorage
from tests.integration import conftest as integration

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.req("RF-CO-02")]

LOADED_AT = datetime(2026, 7, 1, 8, 0, tzinfo=UTC)
DATASET = load_dataset(CASES_FILE)
SEED = int(str(DATASET.data["seed"]))

_QUOTE_STATES = {
    "pendientes_de_respuesta": PENDING_RESPONSE,
    "aceptados": frozenset(
        {QuoteStatus.ACCEPTED, QuoteStatus.PARTIALLY_INVOICED, QuoteStatus.INVOICED}
    ),
    "rechazados": frozenset({QuoteStatus.REJECTED}),
    "borradores": frozenset({QuoteStatus.DRAFT}),
}

type Case = Mapping[str, Any]
type Step = Mapping[str, Any]

# Los casos del dataset, con el tipo que usan estas pruebas.
CASES: tuple[Case, ...] = DATASET.cases
type Result = tuple[list[str], list[str]]


@dataclass(frozen=True)
class LoadedDemo:
    tenant_id: TenantId
    customers: Mapping[str, CustomerId]
    suppliers: Mapping[str, SupplierId]


# ------------------------------------------------------------------ carga


def _trap_document(trade: Trade, doc: str) -> HistoryDocument:
    """Una trampa como la cargaría ``demo_history`` si la dejara entrar (``setup``)."""
    stem = doc.split("/")[1]
    truth = json.loads((TRUTH_DIR / trade.value / f"{stem}.json").read_text(encoding="utf-8"))
    return HistoryDocument(
        name=f"{stem}.pdf",
        content=(SAMPLES_DIR / trade.value / f"{stem}.pdf").read_bytes(),
        text_source=TextSource.OCR if truth["scanned"] else TextSource.PDF_TEXT,
        extraction=extraction_from_truth(
            truth, extraction_id=ExtractionId(uuid4()), created_at=LOADED_AT
        ),
    )


def _load(factory: PurchaseUnitOfWorkFactory, trade: Trade, traps: Sequence[str]) -> LoadedDemo:
    email = f"agente-{uuid4().hex[:8]}@example.com"

    async def run() -> LoadedDemo:
        async with factory() as uow:
            await add_account(uow, EmailAddress.parse(email), "hash", now=SEED_AT)
            await uow.commit()
        history = (
            # Los casos se midieron sin las ofertas del lote de compras.
            *load_history(trade.value, created_at=LOADED_AT, purchases_dir=None),
            *(_trap_document(trade, doc) for doc in traps),
        )
        loaded = await seed_demo.seed_demo(
            factory,
            FrozenClock(LOADED_AT),
            account=email,
            trade=trade,
            seed=SEED,
            history=history,
            storage=MemoryFileStorage(),
        )
        customers: dict[str, CustomerId] = {}
        async with factory() as uow:
            await uow.set_tenant(loaded.demo_tenant_id)
            for key, customer in demo(SEED)[trade].customers.items():
                found = await uow.customers.get_by_tax_id(TaxId(customer.tax_id))
                assert found is not None
                customers[key] = found.id
            suppliers = {
                supplier.name: supplier.id
                for supplier in await uow.suppliers.search(None, tax_id=None, limit=50)
            }
        assert set(suppliers) == demo(SEED)[trade].supplier_names()
        return LoadedDemo(loaded.demo_tenant_id, customers, suppliers)

    return asyncio.run(run())


@pytest.fixture(scope="module")
def app_factory(database: integration.TestDatabase) -> Iterator[SqlAlchemyUnitOfWorkFactory]:
    """Unidad de trabajo real con el rol de la app, para todo el módulo."""
    engine = database.engine(integration.APP_ROLE)
    yield SqlAlchemyUnitOfWorkFactory(engine)
    asyncio.run(engine.dispose())


def _traps(case: Case) -> tuple[str, ...]:
    return tuple(case.get("setup", {}).get("approved_documents", []))


@pytest.fixture(scope="module")
def loaded(
    app_factory: SqlAlchemyUnitOfWorkFactory,
) -> dict[tuple[Trade, tuple[str, ...]], LoadedDemo]:
    """Una cuenta por profesional y por conjunto de trampas que piden los casos."""
    wanted = {(Trade(case["professional"]), _traps(case)) for case in CASES}
    return {key: _load(app_factory, *key) for key in sorted(wanted)}


# ------------------------------------------------------------------ casos de uso


@dataclass(frozen=True)
class _Run:
    factory: UnitOfWorkFactory
    case: Case
    demo: LoadedDemo
    sources: Mapping[str, str]
    purchases: PurchaseUnitOfWorkFactory

    @property
    def clock(self) -> FrozenClock:
        day = date.fromisoformat(self.case["frozen_date"])
        return FrozenClock(datetime(day.year, day.month, day.day, 10, 0, tzinfo=UTC))

    def ref(self, source: SourceRef) -> str:
        return self.sources[source.number]

    def customer(self, step: Step) -> CustomerId | None:
        return self.demo.customers[step["cliente"]] if step.get("cliente") else None

    def supplier(self, step: Step) -> SupplierId | None:
        return self.demo.suppliers[step["proveedor"]] if step.get("proveedor") else None


def _period(step: Step) -> DateRange | None:
    if not step.get("desde"):
        return None
    return DateRange(date.fromisoformat(step["desde"]), date.fromisoformat(step["hasta"]))


def _amounts(amounts: InvoicedAmounts, names: Sequence[str]) -> list[str]:
    values = {
        "base": money(amounts.base),
        "iva": money(amounts.tax),
        "total": money(amounts.total),
        "documentos": str(amounts.document_count),
    }
    return [values[name] for name in names]


async def _total(run: _Run, step: Step) -> Result:
    use_case = TotalInvoiced(run.factory, run.clock)
    period = _period(step)
    assert period is not None
    result = await use_case.execute(
        run.demo.tenant_id, period=period, customer_id=run.customer(step)
    )
    figures = _amounts(result.amounts.total, step.get("figures", []))
    if step.get("agrupar_por"):
        grouped = await use_case.execute(
            run.demo.tenant_id,
            period=period,
            customer_id=run.customer(step),
            group_by=InvoicedGrouping(step["agrupar_por"]),
        )
        for group in grouped.groups:
            figures.extend(_amounts(group.amounts.total, step["group_figures"]))
    return figures, [run.ref(source.ref) for source in result.sources]


async def _ranking(run: _Run, step: Step) -> Result:
    period = _period(step)
    assert period is not None
    result = await RankCustomers(run.factory, run.clock).execute(
        run.demo.tenant_id, period=period, limit=step["limite"]
    )
    figures: list[str] = []
    sources: list[str] = []
    for item in result.ranking:
        figures.extend(_amounts(item.amounts.total, step.get("figures", [])))
        sources.extend(run.ref(source.ref) for source in item.sources)
    return figures, sources


async def _price(run: _Run, step: Step, concept: str) -> Result:
    result = await GetUsualPrice(run.factory, run.clock).execute(run.demo.tenant_id, concept)
    figures: list[str] = []
    if result.price is not None:
        values = {
            "mediana": money(result.price.median),
            "minimo": money(result.price.minimum),
            "maximo": money(result.price.maximum),
            "muestras": str(result.price.sample_count),
        }
        figures = [values[name] for name in step.get("figures", [])]
    return figures, [run.ref(sample.ref) for sample in result.samples]


async def _invoices(run: _Run, step: Step) -> Result:
    result = await ListInvoices(run.factory, run.clock).execute(
        run.demo.tenant_id,
        InvoiceFilters(period=_period(step), customer_id=run.customer(step)),
        limit=step.get("limite", 20),
    )
    figures = [
        money({"base": item.base, "iva": item.tax, "total": item.total}[name])
        for item in result.items
        for name in step.get("figures", [])
    ]
    return figures, [run.ref(item.ref) for item in result.items]


async def _quotes(run: _Run, step: Step) -> Result:
    state = step.get("estado")
    result = await ListQuotes(run.factory, run.clock).execute(
        run.demo.tenant_id,
        QuoteFilters(
            period=_period(step),
            customer_id=run.customer(step),
            statuses=None if state is None else _QUOTE_STATES[state],
        ),
        limit=step.get("limite", 20),
    )
    figures = [
        money(item.base)
        for item in result.items
        for name in step.get("figures", [])
        if name == "base"
    ]
    return figures, [run.ref(item.ref) for item in result.items]


async def _outstanding(run: _Run, step: Step) -> Result:
    result = await ListOutstandingPayments(run.factory, run.clock).execute(
        run.demo.tenant_id,
        customer_id=run.customer(step),
        only_overdue=step.get("solo_vencidas") is True,
    )
    totals = {
        "total_pendiente": money(result.total_pending),
        "total_vencido": money(result.overdue_pending),
        "facturas": str(result.invoice_count),
    }
    figures = [totals[name] for name in step.get("figures", [])]
    for item in result.items:
        values = {
            "pendiente": money(item.pending),
            "a_cobrar": money(item.collectible),
            "cobrado": money(item.paid),
        }
        figures.extend(values[name] for name in step.get("item_figures", []))
    return figures, [run.ref(item.ref) for item in result.items]


async def _purchased(run: _Run, step: Step) -> Result:
    period = _period(step)
    assert period is not None
    grouping = step.get("agrupar_por")
    result = await TotalPurchased(run.purchases).execute(
        run.demo.tenant_id,
        period=period,
        supplier_id=run.supplier(step),
        group_by=None if grouping is None else PurchaseGrouping(grouping),
    )
    figures = _purchase_totals(result.totals, step.get("figures", []))
    for group in result.groups:
        figures.extend(_purchase_totals(group.totals, step["group_figures"]))
    return figures, [run.sources[str(source.ref.number)] for source in result.sources]


def _purchase_totals(totals: PurchaseTotals, names: Sequence[str]) -> list[str]:
    values = {
        "base": money(totals.base),
        "iva": money(totals.tax),
        "total": money(totals.total),
        "documentos": str(len(totals.documents)),
    }
    return [values[name] for name in names]


async def _cost(run: _Run, step: Step, concept: str) -> Result:
    result = await GetCostPrice(run.purchases).execute(
        run.demo.tenant_id, concept, supplier_id=run.supplier(step)
    )
    figures = [unit_price(item.price.unit_price.value) for item in result.prices]
    return figures, [run.sources[str(item.ref.number)] for item in result.prices]


async def _similar(_run: _Run, _step: Step) -> Result:
    # La relevancia no sale de un caso de uso: es el criterio de evals/retrieval.
    return [], []


_STEPS: Mapping[str, Callable[[_Run, Step], Awaitable[Result]]] = {
    "total_facturado": _total,
    "ranking_clientes": _ranking,
    "listar_facturas": _invoices,
    "listar_presupuestos": _quotes,
    "pendientes_de_cobro": _outstanding,
    "buscar_trabajos_similares": _similar,
    "total_comprado": _purchased,
}


def _concepts(case: Case, tool: str) -> Iterator[list[str]]:
    """Los conceptos aceptados de cada llamada esperada a ``tool``, en orden."""
    calls = case["expected_params"].get(tool, [])
    for call in calls if isinstance(calls, list) else [calls]:
        yield list(call["concepto"]["accepted"])


async def _real(run: _Run) -> Result:
    """Cifras y fuentes de la derivación del caso, con los casos de uso reales."""
    figures: list[str] = []
    sources: list[str] = []
    concepts = _concepts(run.case, "precio_habitual")
    costs = _concepts(run.case, "precio_de_coste")
    for step in run.case["derivation"]:
        if step["kind"] == "precio_habitual":
            accepted = next(concepts)
            first = await _price(run, step, accepted[0])
            for concept in accepted[1:]:
                other = await _price(run, step, concept)
                assert other[0] == first[0], f"«{concept}» no da las cifras de «{accepted[0]}»"
                assert set(first[1]) <= set(other[1]), (
                    f"«{concept}» no cita los documentos de «{accepted[0]}»"
                )
            step_figures, step_sources = first
        elif step["kind"] == "precio_de_coste":
            accepted = next(costs)
            step_figures, step_sources = await _cost(run, step, accepted[0])
            for concept in accepted[1:]:
                other = await _cost(run, step, concept)
                assert other == (step_figures, step_sources), (
                    f"«{concept}» no da lo mismo que «{accepted[0]}»"
                )
        else:
            step_figures, step_sources = await _STEPS[step["kind"]](run, step)
        figures.extend(step_figures)
        sources.extend(step_sources)
    return list(dict.fromkeys(figures)), list(dict.fromkeys(sources))


def _source_ids(account: DemoAccount) -> dict[str, str]:
    """Número impreso o de la serie → identificador estable de la demo."""
    ids = {
        inv.number: inv.id for inv in (*account.invoices, *account.issued, *account.traps.values())
    }
    ids.update({quote.number: quote.id for quote in account.quotes})
    ids.update({purchase.number: purchase.id for purchase in account.purchases})
    return ids


# ------------------------------------------------------------------ pruebas

CASES_WITH_FIGURES = [case for case in CASES if case.get("derivation")]
CASES_WITH_SEARCH = [case for case in CASES if "buscar_clientes" in case["expected_params"]]


@pytest.mark.parametrize("case", CASES_WITH_FIGURES, ids=[c["id"] for c in CASES_WITH_FIGURES])
def test_las_cifras_del_caso_son_las_de_los_casos_de_uso(app_factory, loaded, case):
    trade = Trade(case["professional"])
    run = _Run(
        app_factory,
        case,
        loaded[(trade, _traps(case))],
        _source_ids(demo(SEED)[trade]),
        app_factory,
    )

    figures, sources = asyncio.run(_real(run))

    assert figures == case["expected_figures"]
    assert sources == case["expected_sources"]


@pytest.mark.req("RF-CO-05")
@pytest.mark.req("RF-CO-06")
@pytest.mark.parametrize("case", CASES_WITH_SEARCH, ids=[c["id"] for c in CASES_WITH_SEARCH])
def test_cada_texto_aceptado_de_buscar_clientes_encuentra_lo_que_espera_el_caso(
    app_factory, loaded, case
):
    """Ambigua: dos o más candidatos; sin datos (otra cuenta): ninguno; las demás: alguno."""
    tenant = loaded[(Trade(case["professional"]), ())].tenant_id

    async def search(text: str) -> list[str]:
        result = await SearchCustomers(app_factory).execute(tenant, text)
        return [match.name for match in result.matches]

    for text in case["expected_params"]["buscar_clientes"]["texto"]["accepted"]:
        names = asyncio.run(search(text))
        match case["category"]:
            case "ambiguous":
                assert len(names) >= 2, text
            case "no_data":
                assert names == [], text
            # La pareja de una compra: es proveedor, no cliente (RN-14).
            case "purchases":
                assert names == [], text
            case _:
                assert names, text


CASES_WITH_SUPPLIER = [case for case in CASES if "buscar_proveedores" in case["expected_params"]]


@pytest.mark.req("RF-CM-03")
@pytest.mark.req("RN-14")
@pytest.mark.parametrize("case", CASES_WITH_SUPPLIER, ids=[c["id"] for c in CASES_WITH_SUPPLIER])
def test_cada_texto_aceptado_de_buscar_proveedores_encuentra_lo_que_espera_el_caso(
    app_factory, loaded, case
):
    """El proveedor del caso y ningún otro; si solo es cliente, ninguno."""
    tenant = loaded[(Trade(case["professional"]), ())].tenant_id
    wanted = {
        call["proveedor_id"]
        for call in case["expected_params"].values()
        if call.get("proveedor_id") is not None
    }

    for text in case["expected_params"]["buscar_proveedores"]["texto"]["accepted"]:
        matches = asyncio.run(FindSuppliers(app_factory).execute(tenant, text))
        assert {match.name for match in matches} == wanted, text
