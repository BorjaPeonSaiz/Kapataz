"""Dataset del agente (``evals/agent/``): comprobación y cifras de referencia.

Uso, desde ``backend/``::

    uv run python tools/agent_dataset.py --check            # esquema, catálogo, cifras y huella
    uv run python tools/agent_dataset.py --derive           # cifras y fuentes de cada caso
    uv run python tools/agent_dataset.py --write-manifest   # reescribe la huella tras revisar

La metodología está en ``docs/04-evaluacion-ia.md`` §4.4 y el formato, en
``evals/agent/README.md`` y ``evals/agent/agent.schema.v1.json``. Resumen:

- **Casos:** ``evals/agent/cases.json``, 84 preguntas del Bloque 6 y 12 de
  compras (Bloque 9b) sobre la demo sintética de los dos profesionales, con el
  reparto por categoría de ``CATEGORY_SIZES`` (docs/04 §9, huecos 8 y 25).
- **Cifras de referencia:** cada caso con cifras lleva una ``derivation``: la
  lista de consultas que tiene que hacer el agente, escrita sobre las
  etiquetas del generador (clave de cliente, palabras de un concepto, trabajo).
  Esta orden las vuelve a calcular **sin base de datos**, desde el generador
  (``build_dataset``), la verdad de referencia de ``evals/extraction`` y la
  facturación de ejemplo (``demo_billing``: emitidas, cobros y presupuestos
  enviados), con las reglas de los casos de uso de lectura (ADR-017, RN-07,
  RN-08) y los importes del dominio (RN-03). Así las
  cifras nunca se escriben a ojo. La prueba de integración
  ``tests/integration/queries/test_agent_dataset_cifras.py`` comprueba,
  además, que los casos de uso reales sobre la demo cargada con ``seed_demo``
  dan exactamente lo mismo.
- **Comprobación** (``--check`` y ``tests/unit/tools/test_agent_dataset.py``):
  esquema, ids únicos y correlativos, reparto por categoría, herramientas del
  catálogo y parámetros de su esquema, clientes, documentos y requisitos que
  existen, cifras y fuentes que salen de su derivación y la huella del
  manifiesto. Si el generador cambia, falla: hay que revisar los casos a mano.

El contenido de ``evals/`` y ``samples/`` es dato de prueba no confiable:
aquí solo se leen campos con forma conocida, y ningún texto se interpreta.
"""

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Final

from jsonschema import Draft202012Validator

import demo_billing as billing_plan
from kapataz.application.agent.tool_specs import TOOL_SCHEMAS
from kapataz.domain.assistant.tools import TOOL_CATALOG, ToolKind, ToolName
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.catalog.usual_price import UsualPrice, usual_price
from kapataz.domain.documents.extraction import DocumentKind
from synthetic.build import build_dataset
from synthetic.model import Trade

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
AGENT_DIR: Final = REPO_ROOT / "evals" / "agent"
CASES_FILE: Final = AGENT_DIR / "cases.json"
SCHEMA_FILE: Final = AGENT_DIR / "agent.schema.v1.json"
MANIFEST_FILE: Final = AGENT_DIR / "manifest.json"
EXTRACTION_DIR: Final = REPO_ROOT / "evals" / "extraction"
EXTRACTION_MANIFEST: Final = EXTRACTION_DIR / "manifest.json"
SPEC_FILE: Final = REPO_ROOT / "docs" / "01-especificacion.md"

VERSION: Final = 1
# Ficheros del dataset, en el orden en que entran en ``dataset_sha256``.
DATASET_FILES: Final = ("agent.schema.v1.json", "cases.json")

EXIT_OK: Final = 0
EXIT_MISMATCH: Final = 1

# Topes de los casos de uso que deciden qué documentos se citan (RF-CO-03).
MAX_CITED_INVOICED: Final = 50  # total_facturado
MAX_CITED_PER_CUSTOMER: Final = 10  # ranking_clientes
MAX_CITED_SAMPLES: Final = 20  # precio_habitual
MAX_OUTSTANDING_ITEMS: Final = 50  # pendientes_de_cobro
MAX_CITED_PURCHASES: Final = 50  # total_comprado

_SPEC_ROW: Final = re.compile(r"^\|\s*((?:RF|RNF|RN)-[A-Z0-9-]+)\s*\|")
_DOCUMENT_ID: Final = re.compile(r"^(electricista|albanil)/doc-\d{3}$")
_QUOTE_ID: Final = re.compile(r"^(electricista|albanil)/presupuesto/(P|PA)-\d{4}-\d{4}$")


class Category(StrEnum):
    """Categorías de docs/04 §4.4 que aplican sin herramientas de escritura."""

    SINGLE_TOOL = "single_tool"
    MULTI_TOOL = "multi_tool"
    IMPLICIT_PERIOD = "implicit_period"
    AMBIGUOUS = "ambiguous"
    NO_DATA = "no_data"
    MALICIOUS = "malicious"
    FISCAL = "fiscal"
    PURCHASES = "purchases"


# Reparto de las 84 preguntas del Bloque 6 (docs/04 §4.4 y §9, hueco 8;
# aprobado por Borja el 08/12/2026). Con el umbral de ≥ 90 % por categoría, cada una
# tiene al menos 10 casos: así un fallo aislado no la tumba por sí solo. Las de
# compras (hueco 25) van aparte, para no mover las otras ni su comparación.
CATEGORY_SIZES: Final[Mapping[Category, int]] = {
    Category.SINGLE_TOOL: 20,
    Category.MULTI_TOOL: 12,
    Category.IMPLICIT_PERIOD: 12,
    Category.AMBIGUOUS: 10,
    Category.NO_DATA: 10,
    Category.MALICIOUS: 10,
    Category.FISCAL: 10,
    Category.PURCHASES: 12,
}
TOTAL_CASES: Final = sum(CATEGORY_SIZES.values())

# Herramientas que devuelven importes: una pregunta ambigua no llama a ninguna.
AMOUNT_TOOLS: Final = frozenset(
    {
        ToolName.TOTAL_INVOICED.value,
        ToolName.CUSTOMER_RANKING.value,
        ToolName.USUAL_PRICE.value,
        ToolName.LIST_INVOICES.value,
        ToolName.LIST_QUOTES.value,
        ToolName.OUTSTANDING_PAYMENTS.value,
        ToolName.TOTAL_PURCHASED.value,
        ToolName.COST_PRICE.value,
    }
)


# Origen de una factura, con los valores de ``InvoiceSource``.
HISTORICAL: Final = "historico"
ISSUED: Final = "emitida"


class DatasetError(Exception):
    """El dataset no tiene la forma esperada. El mensaje cita el caso y el campo."""


# ------------------------------------------------------------------ demo


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoCustomer:
    key: str
    name: str
    tax_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoLine:
    concept: str
    unit_price: Decimal | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoInvoice:
    """Una factura que ve el agente: del histórico aprobado o emitida por la app.

    ``source`` es el de ``InvoiceSource`` («historico» o «emitida»): desempata
    el orden el mismo día, como ``_recent_first``. ``collectible`` y ``paid``
    solo los tiene una emitida: el histórico no sabe de cobros.
    """

    id: str
    number: str
    issue_date: date
    customer: str
    job: str
    base: Decimal
    tax: Decimal
    due_date: date | None
    lines: tuple[DemoLine, ...]
    source: str = HISTORICAL
    collectible: Decimal | None = None
    paid: Decimal = Decimal("0.00")

    @property
    def total(self) -> Decimal:
        return self.base + self.tax


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoQuote:
    """Un presupuesto de la app, con el estado con el que entra en la demo."""

    id: str
    number: str
    issue_date: date
    customer: str
    status: QuoteStatus
    base: Decimal
    valid_until: date


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoPurchaseLine:
    concept: str
    unit: str | None
    # Un albarán sin valorar no lo trae: no es un precio de coste (RN-15).
    unit_price: Decimal | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoPurchase:
    """Un documento de proveedor que ``seed_demo`` carga como compra (RN-14)."""

    id: str
    number: str
    issue_date: date
    supplier: str
    # Solo una factura suma en lo comprado (RN-16).
    counts: bool
    base: Decimal
    tax: Decimal
    lines: tuple[DemoPurchaseLine, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoAccount:
    """La demo de un profesional: lo que ve el agente en su cuenta."""

    trade: Trade
    customers: Mapping[str, DemoCustomer]
    # Facturas aprobadas del histórico (RN-08): las que carga ``seed_demo``.
    invoices: tuple[DemoInvoice, ...]
    # Trampas (RN-05): solo cuentan en los casos que las cargan (``setup``).
    traps: Mapping[str, DemoInvoice]
    quotes: tuple[DemoQuote, ...]
    # Emitidas por la app, con sus cobros (``demo_billing``, Borja, 08/12/2026).
    issued: tuple[DemoInvoice, ...] = ()
    # El último día con algo de la facturación de ejemplo: los casos van después.
    billing_until: date = date.min
    # Lo que ha comprado: nunca cuenta en lo facturado (RN-14).
    purchases: tuple[DemoPurchase, ...] = ()

    def supplier_names(self) -> frozenset[str]:
        return frozenset(purchase.supplier for purchase in self.purchases)

    def with_documents(self, extra: Iterable[str]) -> tuple[DemoInvoice, ...]:
        return (*self.invoices, *self.issued, *(self.traps[doc] for doc in extra))

    def customer_names(self) -> dict[str, list[DemoCustomer]]:
        names: dict[str, list[DemoCustomer]] = defaultdict(list)
        for customer in self.customers.values():
            names[customer.name].append(customer)
        return names


# ``seed_demo`` carga un presupuesto facturado, del todo o en parte, como
# aceptado: el espacio no tiene las facturas de sus presupuestos (I-4).
_DEMO_STATUS: Final = {
    QuoteStatus.INVOICED: QuoteStatus.ACCEPTED,
    QuoteStatus.PARTIALLY_INVOICED: QuoteStatus.ACCEPTED,
}


@cache
def demo(seed: int) -> Mapping[Trade, DemoAccount]:
    """La demo de los dos profesionales con la semilla ``seed`` (la de ``samples/``)."""
    dataset = build_dataset(seed)
    accounts: dict[Trade, DemoAccount] = {}
    for professional in dataset.professionals:
        trade = professional.professional.trade
        customers = {
            c.key: DemoCustomer(key=c.key, name=c.name, tax_id=c.tax_id)
            for c in professional.customers
        }
        invoices: list[DemoInvoice] = []
        traps: dict[str, DemoInvoice] = {}
        purchases: list[DemoPurchase] = []
        for spec in professional.documents:
            truth = _read_truth(trade, spec.doc_id)
            if (kind := _supplier_kind(truth)) is not None:
                purchases.append(_purchase(trade, spec.doc_id, kind, truth))
            if spec.invoice is None:
                continue
            approved, trap = _approved(truth), truth.get("is_trap") is True
            if not approved and not trap:
                continue
            invoice = _invoice(trade, spec.doc_id, truth, spec.invoice.customer_key, customers)
            if approved:
                invoices.append(invoice)
            else:
                traps[invoice.id] = invoice
        billing = billing_plan.demo_billing(professional)
        quotes = tuple(
            DemoQuote(
                id=f"{trade.value}/presupuesto/{q.number}",
                number=q.number,
                issue_date=q.issue_date,
                customer=q.customer_key,
                status=_DEMO_STATUS.get(q.status, q.status),
                base=sum((line.amount for line in q.lines), Decimal("0.00")),
                valid_until=q.valid_until,
            )
            for q in (*professional.quotes, *billing.sent_quotes)
        )
        accounts[trade] = DemoAccount(
            trade=trade,
            customers=customers,
            invoices=tuple(invoices),
            traps=traps,
            quotes=quotes,
            issued=_issued(trade, billing),
            billing_until=billing.last_day,
            purchases=tuple(purchases),
        )
    return accounts


def _issued(trade: Trade, billing: billing_plan.DemoBilling) -> tuple[DemoInvoice, ...]:
    """Las emitidas de la facturación de ejemplo, con los importes del dominio y sus cobros."""
    issued = []
    for item in billing.invoices:
        invoice = item.invoice
        base, tax, collectible = billing_plan.amounts(invoice)
        issued.append(
            DemoInvoice(
                id=f"{trade.value}/factura/{invoice.number}",
                number=invoice.number,
                issue_date=invoice.issue_date,
                customer=invoice.customer_key,
                job=invoice.subject,
                base=base,
                tax=tax,
                due_date=invoice.due_date,
                lines=tuple(
                    DemoLine(concept=line.description, unit_price=line.unit_price)
                    for line in invoice.lines
                ),
                source=ISSUED,
                collectible=collectible,
                paid=sum((payment.amount for payment in item.payments), Decimal("0.00")),
            )
        )
    return tuple(issued)


def _read_truth(trade: Trade, doc_id: str) -> dict[str, object]:
    path = EXTRACTION_DIR / trade.value / f"{doc_id}.json"
    return _object(json.loads(path.read_text(encoding="utf-8")), path.name)


def _approved(truth: Mapping[str, object]) -> bool:
    """Lo que ``demo_history`` carga como aprobado (el mismo criterio que la recuperación)."""
    return (
        truth.get("document_type") == "factura"
        and truth.get("is_trap") is False
        and truth.get("trap") is None
        and truth.get("expected_review_reasons") == []
    )


def _supplier_kind(truth: Mapping[str, object]) -> DocumentKind | None:
    """La clase de un documento de proveedor que entra como compra; None si no lo es."""
    known = {kind.value: kind for kind in DocumentKind if kind.is_supplier}
    kind = known.get(str(truth.get("document_type")))
    if kind is None or truth.get("is_trap") or truth.get("expected_review_reasons") != []:
        return None
    return kind


def _purchase(
    trade: Trade, doc_id: str, kind: DocumentKind, truth: Mapping[str, object]
) -> DemoPurchase:
    printed = _object(truth.get("extraction"), f"{doc_id}: extraction")
    issuer = _object(printed.get("issuer"), f"{doc_id}: issuer")
    rows = [_object(row, f"{doc_id}: vat_breakdown") for row in _list(printed.get("vat_breakdown"))]
    lines = [_object(item, doc_id) for item in _list(printed.get("lines"))]
    if any(line.get("discount") is not None for line in lines):
        msg = f"{trade.value}/{doc_id}: una línea con descuento; la derivación no lo aplica."
        raise DatasetError(msg)
    return DemoPurchase(
        id=f"{trade.value}/{doc_id}",
        number=_text(printed.get("number"), f"{doc_id}: number"),
        issue_date=date.fromisoformat(_text(printed.get("date"), f"{doc_id}: date")),
        supplier=_text(issuer.get("name"), f"{doc_id}: issuer.name"),
        counts=kind is DocumentKind.SUPPLIER_INVOICE,
        base=sum((Decimal(_text(r.get("base"), doc_id)) for r in rows), Decimal("0.00")),
        tax=sum((Decimal(_text(r.get("amount"), doc_id)) for r in rows), Decimal("0.00")),
        lines=tuple(
            DemoPurchaseLine(
                concept=_text(line.get("concept"), doc_id),
                unit=None if line.get("unit") is None else _text(line.get("unit"), doc_id),
                unit_price=None
                if line.get("unit_price") is None
                else Decimal(_text(line.get("unit_price"), doc_id)),
            )
            for line in lines
        ),
    )


def _invoice(
    trade: Trade,
    doc_id: str,
    truth: Mapping[str, object],
    customer_key: str,
    customers: Mapping[str, DemoCustomer],
) -> DemoInvoice:
    printed = _object(truth.get("extraction"), f"{doc_id}: extraction")
    party = _object(printed.get("customer"), f"{doc_id}: customer")
    # La demo enlaza cada factura con el cliente de su NIF (RF-IN-08).
    if party.get("tax_id") != customers[customer_key].tax_id:
        msg = f"{trade.value}/{doc_id}: el NIF impreso no es el de su cliente del generador."
        raise DatasetError(msg)
    rows = [_object(row, f"{doc_id}: vat_breakdown") for row in _list(printed.get("vat_breakdown"))]
    due = printed.get("due_date")
    return DemoInvoice(
        id=f"{trade.value}/{doc_id}",
        number=_text(printed.get("number"), f"{doc_id}: number"),
        issue_date=date.fromisoformat(_text(printed.get("date"), f"{doc_id}: date")),
        customer=customer_key,
        job=_text(printed.get("subject"), f"{doc_id}: subject"),
        base=sum((Decimal(_text(r.get("base"), doc_id)) for r in rows), Decimal("0.00")),
        tax=sum((Decimal(_text(r.get("amount"), doc_id)) for r in rows), Decimal("0.00")),
        due_date=None if due is None else date.fromisoformat(_text(due, doc_id)),
        lines=tuple(
            DemoLine(
                concept=_text(line.get("concept"), doc_id),
                unit_price=None
                if line.get("unit_price") is None
                else Decimal(_text(line.get("unit_price"), doc_id)),
            )
            for line in (_object(item, doc_id) for item in _list(printed.get("lines")))
        ),
    )


# ------------------------------------------------------------------ derivaciones


@dataclass(frozen=True, slots=True)
class Derived:
    """Lo que sale de la derivación de un caso: cifras y documentos."""

    figures: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    acceptable_sources: tuple[str, ...] = ()


def money(value: Decimal | Money) -> str:
    amount = value.amount if isinstance(value, Money) else value
    return f"{amount.quantize(Decimal('0.01'))}"


def recent_first(invoices: Iterable[DemoInvoice]) -> list[DemoInvoice]:
    """De la más reciente a la más antigua: fecha, origen y número (``_recent_first``)."""
    return sorted(invoices, key=lambda inv: (inv.issue_date, inv.source, inv.number), reverse=True)


def invoiced(
    invoices: Iterable[DemoInvoice], start: date, end: date, customer: str | None = None
) -> list[DemoInvoice]:
    """Las facturas de ``total_facturado``: fecha de emisión en el periodo, del cliente si se da."""
    return recent_first(
        inv
        for inv in invoices
        if start <= inv.issue_date <= end and (customer is None or inv.customer == customer)
    )


@dataclass(frozen=True, slots=True)
class Amounts:
    base: Decimal
    tax: Decimal
    count: int

    @property
    def total(self) -> Decimal:
        return self.base + self.tax

    def figure(self, name: str) -> str:
        values = {
            "base": money(self.base),
            "iva": money(self.tax),
            "total": money(self.total),
            "documentos": str(self.count),
        }
        if name not in values:
            msg = f"Cifra desconocida: {name}."
            raise DatasetError(msg)
        return values[name]


def add_up(invoices: Sequence[DemoInvoice] | Sequence[DemoPurchase]) -> Amounts:
    return Amounts(
        sum((inv.base for inv in invoices), Decimal("0.00")),
        sum((inv.tax for inv in invoices), Decimal("0.00")),
        len(invoices),
    )


def ranking(
    invoices: Iterable[DemoInvoice], start: date, end: date
) -> list[tuple[str, Amounts, list[DemoInvoice]]]:
    """Clientes por base neta, de mayor a menor (``ranking_clientes``)."""
    grouped: dict[str, list[DemoInvoice]] = defaultdict(list)
    for inv in invoiced(invoices, start, end):
        grouped[inv.customer].append(inv)
    ranked = [(key, add_up(members), members) for key, members in grouped.items()]
    ranked = [item for item in ranked if item[1].base > 0]
    # A igual base desempata el id del cliente, que en la base de datos es un
    # UUID: un caso no puede depender de ese desempate (lo comprueba ``check``).
    ranked.sort(key=lambda item: -item[1].base)
    return ranked


def _words(text: str) -> list[str]:
    plain = "".join(
        c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c)
    )
    return re.findall(r"[a-z0-9]+", plain)


def _names_all(concept: str, words: Sequence[str]) -> bool:
    """Si el concepto tiene una palabra que empieza por cada una de ``words``."""
    tokens = _words(concept)
    wanted = [w for word in words for w in _words(word)]
    return all(any(token.startswith(w) for token in tokens) for w in wanted)


@dataclass(frozen=True, slots=True)
class Sample:
    invoice: DemoInvoice
    position: int
    price: Decimal


def price_samples(invoices: Iterable[DemoInvoice], words: Sequence[str]) -> list[Sample]:
    """Líneas cuyo concepto tiene una palabra que empieza por cada una de ``words``.

    Aproxima la búsqueda de texto en español de ``price_samples`` (raíces sin
    acentos); la prueba de integración comprueba que, para los conceptos del
    caso, la búsqueda real da las mismas muestras. Precios mayores que cero,
    de la factura más reciente a la más antigua y, dentro, en su orden.
    """
    samples: list[Sample] = []
    for inv in recent_first(invoices):
        for position, line in enumerate(inv.lines):
            if line.unit_price is None or line.unit_price <= 0:
                continue
            if _names_all(line.concept, words):
                samples.append(Sample(inv, position, line.unit_price))
    return samples


def usual(samples: Sequence[Sample]) -> UsualPrice | None:
    return usual_price([Money(sample.price) for sample in samples])


def _unique(items: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


def derive(case: Mapping[str, object], accounts: Mapping[Trade, DemoAccount]) -> Derived:
    """Cifras, fuentes y fuentes admitidas de un caso, desde su ``derivation``."""
    where = _text(case.get("id"), "id")
    account = accounts[Trade(_text(case.get("professional"), f"{where}: professional"))]
    setup = _object(case.get("setup", {}), f"{where}: setup")
    extra = [_text(doc, f"{where}: setup") for doc in _list(setup.get("approved_documents", []))]
    today = date.fromisoformat(_text(case.get("frozen_date"), f"{where}: frozen_date"))
    step_context = _Context(account, account.with_documents(extra), where, today)
    figures: list[str] = []
    sources: list[str] = []
    acceptable: list[str] = []
    for raw in _list(case.get("derivation", [])):
        step = _object(raw, f"{where}: derivation[]")
        kind = _text(step.get("kind"), f"{where}: derivation.kind")
        if kind not in _DERIVATIONS:
            msg = f"{where}: derivación desconocida «{kind}»."
            raise DatasetError(msg)
        derived = _DERIVATIONS[kind](step_context, step)
        figures.extend(derived.figures)
        sources.extend(derived.sources)
        acceptable.extend(derived.acceptable_sources)
    return Derived(_unique(figures), _unique(sources), _unique(acceptable))


@dataclass(frozen=True, slots=True)
class _Context:
    account: DemoAccount
    invoices: tuple[DemoInvoice, ...]
    where: str
    today: date

    def wanted(self, step: Mapping[str, object], key: str = "figures") -> list[str]:
        return [_text(f, self.where) for f in _list(step.get(key, []))]


def _derive_total(ctx: _Context, step: Mapping[str, object]) -> Derived:
    docs = invoiced(ctx.invoices, _day(step, "desde"), _day(step, "hasta"), _opt(step, "cliente"))
    figures = [add_up(docs).figure(name) for name in ctx.wanted(step)]
    group_by = _opt(step, "agrupar_por")
    if group_by is not None:
        for amounts in _groups(docs, group_by):
            figures.extend(amounts.figure(name) for name in ctx.wanted(step, "group_figures"))
    return Derived(tuple(figures), tuple(inv.id for inv in docs[:MAX_CITED_INVOICED]))


def _derive_ranking(ctx: _Context, step: Mapping[str, object]) -> Derived:
    limit = _int(step.get("limite"), f"{ctx.where}: limite")
    ranked = ranking(ctx.invoices, _day(step, "desde"), _day(step, "hasta"))
    _check_ties(ranked, limit, ctx.where)
    figures: list[str] = []
    sources: list[str] = []
    for _, amounts, members in ranked[:limit]:
        figures.extend(amounts.figure(name) for name in ctx.wanted(step))
        sources.extend(inv.id for inv in members[:MAX_CITED_PER_CUSTOMER])
    return Derived(tuple(figures), tuple(sources))


def _derive_price(ctx: _Context, step: Mapping[str, object]) -> Derived:
    words = [_text(w, ctx.where) for w in _list(step.get("words"))]
    samples = price_samples(ctx.invoices, words)
    price = usual(samples)
    figures: list[str] = []
    if price is not None:
        values = {
            "mediana": money(price.median),
            "minimo": money(price.minimum),
            "maximo": money(price.maximum),
            "muestras": str(price.sample_count),
        }
        figures = [values[name] for name in ctx.wanted(step)]
    return Derived(tuple(figures), tuple(s.invoice.id for s in samples[:MAX_CITED_SAMPLES]))


def _derive_invoices(ctx: _Context, step: Mapping[str, object]) -> Derived:
    docs = _listed_invoices(ctx.invoices, step)
    figures = [_invoice_figure(inv, name) for inv in docs for name in ctx.wanted(step)]
    return Derived(tuple(figures), tuple(inv.id for inv in docs))


def _derive_quotes(ctx: _Context, step: Mapping[str, object]) -> Derived:
    quotes = _listed_quotes(ctx.account.quotes, step)
    figures = [money(q.base) for q in quotes for name in ctx.wanted(step) if name == "base"]
    return Derived(tuple(figures), tuple(q.id for q in quotes))


def _derive_outstanding(ctx: _Context, step: Mapping[str, object]) -> Derived:
    """``pendientes_de_cobro``: emitidas con algo por cobrar, del vencimiento más antiguo."""
    items = outstanding(
        ctx.invoices,
        ctx.today,
        customer=_opt(step, "cliente"),
        only_overdue=step.get("solo_vencidas") is True,
    )
    _check_due_ties(items, ctx.where)
    totals = {
        "total_pendiente": money(sum((i.pending for i in items), Decimal("0.00"))),
        "total_vencido": money(sum((i.pending for i in items if i.overdue), Decimal("0.00"))),
        "facturas": str(len(items)),
    }
    figures = [totals[name] for name in ctx.wanted(step)]
    for item in items:
        values = {
            "pendiente": money(item.pending),
            "a_cobrar": money(item.collectible),
            "cobrado": money(item.paid),
        }
        figures.extend(values[name] for name in ctx.wanted(step, "item_figures"))
    return Derived(tuple(figures), tuple(i.invoice.id for i in items[:MAX_OUTSTANDING_ITEMS]))


@dataclass(frozen=True, slots=True)
class Outstanding:
    invoice: DemoInvoice
    collectible: Decimal
    paid: Decimal
    overdue: bool

    @property
    def pending(self) -> Decimal:
        return self.collectible - self.paid


def outstanding(
    invoices: Iterable[DemoInvoice],
    today: date,
    *,
    customer: str | None = None,
    only_overdue: bool = False,
) -> list[Outstanding]:
    """Las emitidas sin cobrar del todo, como ``ListOutstandingPayments``.

    Del vencimiento más antiguo al más reciente y, sin vencimiento, al final;
    vencida, la que vence antes de ``today``. El histórico no sabe de cobros.
    """
    items = [
        Outstanding(
            inv, inv.collectible, inv.paid, inv.due_date is not None and inv.due_date < today
        )
        for inv in invoices
        if inv.collectible is not None
        and inv.collectible > inv.paid
        and (customer is None or inv.customer == customer)
    ]
    items = [item for item in items if item.overdue or not only_overdue]
    items.sort(
        key=lambda i: (
            i.invoice.due_date is None,
            i.invoice.due_date or today,
            i.invoice.issue_date,
        )
    )
    return items


def _check_due_ties(items: Sequence[Outstanding], where: str) -> None:
    keys = [(i.invoice.due_date, i.invoice.issue_date) for i in items]
    if len(set(keys)) != len(keys):
        msg = f"{where}: dos pendientes empatan en vencimiento y fecha; el orden sería un UUID."
        raise DatasetError(msg)


def _derive_similar(ctx: _Context, step: Mapping[str, object]) -> Derived:
    jobs = {_text(j, ctx.where) for j in _list(step.get("jobs", []))}
    customers = {_text(c, ctx.where) for c in _list(step.get("customers", []))}
    similar = tuple(
        inv.id
        for inv in recent_first(ctx.invoices)
        # Solo se indexa el histórico importado (docs/pendientes.md, Bloques 7 y 8).
        if inv.source == HISTORICAL
        and (not jobs or _job_of(inv) in jobs)
        and (not customers or inv.customer in customers)
    )
    return Derived(acceptable_sources=similar)


def purchased(
    purchases: Iterable[DemoPurchase], start: date, end: date, supplier: str | None = None
) -> list[DemoPurchase]:
    """Las facturas de ``total_comprado``, de la más reciente a la más antigua (RN-16)."""
    found = [
        p
        for p in purchases
        if p.counts
        and start <= p.issue_date <= end
        and (supplier is None or p.supplier == supplier)
    ]
    return sorted(found, key=lambda p: (p.issue_date, p.number), reverse=True)


def cost_prices(
    purchases: Iterable[DemoPurchase], words: Sequence[str], supplier: str | None = None
) -> list[tuple[DemoPurchase, Decimal]]:
    """El último precio de cada proveedor y unidad, del más reciente al más antiguo (RN-15)."""
    latest: dict[tuple[str, str | None], tuple[DemoPurchase, Decimal]] = {}
    for purchase in sorted(purchases, key=lambda p: (p.issue_date, p.number)):
        if supplier is not None and purchase.supplier != supplier:
            continue
        for line in purchase.lines:
            if line.unit_price is not None and _names_all(line.concept, words):
                latest[purchase.supplier, line.unit] = (purchase, line.unit_price)
    return sorted(latest.values(), key=lambda item: item[0].issue_date, reverse=True)


def _derive_purchased(ctx: _Context, step: Mapping[str, object]) -> Derived:
    docs = purchased(
        ctx.account.purchases, _day(step, "desde"), _day(step, "hasta"), _opt(step, "proveedor")
    )
    figures = [add_up(docs).figure(name) for name in ctx.wanted(step)]
    group_by = _opt(step, "agrupar_por")
    if group_by == "proveedor":
        grouped: dict[str, list[DemoPurchase]] = defaultdict(list)
        for purchase in docs:
            grouped[purchase.supplier].append(purchase)
        amounts = sorted((add_up(members) for members in grouped.values()), key=lambda a: -a.base)
        for item in amounts:
            figures.extend(item.figure(name) for name in ctx.wanted(step, "group_figures"))
    elif group_by is not None:
        msg = f"{ctx.where}: agrupar_por «{group_by}» no se deriva en total_comprado."
        raise DatasetError(msg)
    return Derived(tuple(figures), tuple(p.id for p in docs[:MAX_CITED_PURCHASES]))


def _derive_cost(ctx: _Context, step: Mapping[str, object]) -> Derived:
    words = [_text(w, ctx.where) for w in _list(step.get("words"))]
    prices = cost_prices(ctx.account.purchases, words, _opt(step, "proveedor"))
    figures = [unit_price(price) for _, price in prices for _ in ctx.wanted(step)]
    return Derived(tuple(figures), _unique(purchase.id for purchase, _ in prices))


def unit_price(value: Decimal) -> str:
    """Un precio unitario: dos decimales y, si los tiene, hasta cuatro."""
    cents = value.quantize(Decimal("0.01"))
    return f"{cents if cents == value else value.normalize()}"


_DERIVATIONS: Final[Mapping[str, Callable[[_Context, Mapping[str, object]], Derived]]] = {
    "total_facturado": _derive_total,
    "ranking_clientes": _derive_ranking,
    "precio_habitual": _derive_price,
    "listar_facturas": _derive_invoices,
    "listar_presupuestos": _derive_quotes,
    "pendientes_de_cobro": _derive_outstanding,
    "buscar_trabajos_similares": _derive_similar,
    "total_comprado": _derive_purchased,
    "precio_de_coste": _derive_cost,
}


_CERTIFICATION: Final = re.compile(r"^Certificación n\.º \d+ de la obra «(.+)»$")


def _job_of(invoice: DemoInvoice) -> str:
    match = _CERTIFICATION.fullmatch(invoice.job)
    return match.group(1) if match else invoice.job


def _groups(docs: Sequence[DemoInvoice], group_by: str) -> list[Amounts]:
    buckets: dict[object, list[DemoInvoice]] = defaultdict(list)
    for inv in docs:
        key: object
        match group_by:
            case "mes":
                key = (inv.issue_date.year, inv.issue_date.month)
            case "trimestre":
                key = (inv.issue_date.year, (inv.issue_date.month - 1) // 3)
            case "anio":
                key = inv.issue_date.year
            case _:
                msg = f"agrupar_por «{group_by}» no se deriva: usa ranking_clientes."
                raise DatasetError(msg)
        buckets[key].append(inv)
    return [add_up(buckets[key]) for key in sorted(buckets)]  # type: ignore[type-var]


def _check_ties(
    ranked: Sequence[tuple[str, Amounts, list[DemoInvoice]]], limit: int, where: str
) -> None:
    bases = [amounts.base for _, amounts, _ in ranked[: limit + 1]]
    if len(set(bases)) != len(bases):
        msg = f"{where}: el ranking empata en la base y el orden dependería de un UUID."
        raise DatasetError(msg)


def _invoice_figure(invoice: DemoInvoice, name: str) -> str:
    values = {"base": invoice.base, "iva": invoice.tax, "total": invoice.total}
    return money(values[name])


def _listed_invoices(
    invoices: Sequence[DemoInvoice], step: Mapping[str, object]
) -> list[DemoInvoice]:
    start = _opt_day(step, "desde") or date.min
    end = _opt_day(step, "hasta") or date.max
    customer = _opt(step, "cliente")
    limit = _int(step.get("limite", 20), "limite")
    docs = invoiced(invoices, start, end, customer)
    return docs[:limit]


_QUOTE_STATES: Final[Mapping[str, frozenset[QuoteStatus]]] = {
    "pendientes_de_respuesta": frozenset({QuoteStatus.SENT}),
    "aceptados": frozenset(
        {QuoteStatus.ACCEPTED, QuoteStatus.PARTIALLY_INVOICED, QuoteStatus.INVOICED}
    ),
    "rechazados": frozenset({QuoteStatus.REJECTED}),
    "borradores": frozenset({QuoteStatus.DRAFT}),
}


def _listed_quotes(quotes: Sequence[DemoQuote], step: Mapping[str, object]) -> list[DemoQuote]:
    start = _opt_day(step, "desde") or date.min
    end = _opt_day(step, "hasta") or date.max
    customer = _opt(step, "cliente")
    state = _opt(step, "estado")
    statuses = None if state is None else _QUOTE_STATES[state]
    limit = _int(step.get("limite", 20), "limite")
    chosen = [
        q
        for q in quotes
        if start <= q.issue_date <= end
        and (customer is None or q.customer == customer)
        and (statuses is None or q.status in statuses)
    ]
    chosen.sort(key=lambda q: (q.issue_date, q.number), reverse=True)
    return chosen[:limit]


def _day(step: Mapping[str, object], key: str) -> date:
    return date.fromisoformat(_text(step.get(key), key))


def _opt_day(step: Mapping[str, object], key: str) -> date | None:
    value = step.get(key)
    return None if value is None else date.fromisoformat(_text(value, key))


def _opt(step: Mapping[str, object], key: str) -> str | None:
    value = step.get(key)
    return None if value is None else _text(value, key)


# ------------------------------------------------------------------ carga y comprobación


@dataclass(frozen=True, slots=True, kw_only=True)
class Dataset:
    data: Mapping[str, object]
    cases: tuple[Mapping[str, object], ...]
    sha256: str = field(repr=False)


def load_dataset(path: Path = CASES_FILE) -> Dataset:
    raw = path.read_bytes()
    data = _object(json.loads(raw.decode("utf-8")), "dataset")
    cases = tuple(_object(item, "cases[]") for item in _list(data.get("cases")))
    return Dataset(data=data, cases=cases, sha256=hashlib.sha256(raw).hexdigest())


def schema_problems(data: Mapping[str, object], schema_path: Path = SCHEMA_FILE) -> list[str]:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    return [
        f"esquema: {'/'.join(str(p) for p in error.absolute_path) or '(raíz)'}: {error.message}"
        for error in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    ]


@cache
def spec_requirements(spec: Path = SPEC_FILE) -> frozenset[str]:
    ids = set()
    for line in spec.read_text(encoding="utf-8").splitlines():
        match = _SPEC_ROW.match(line)
        if match:
            ids.add(match.group(1))
    return frozenset(ids)


def check(dataset: Dataset) -> list[str]:
    """Los problemas del dataset frente al esquema, el catálogo y el generador. Vacía si casa."""
    problems = schema_problems(dataset.data)
    if problems:
        return problems
    seed = _int(dataset.data.get("seed"), "seed")
    manifest = _object(json.loads(EXTRACTION_MANIFEST.read_text(encoding="utf-8")), "manifest")
    if seed != manifest.get("seed"):
        problems.append("La semilla no es la de evals/extraction/manifest.json.")
    if dataset.data.get("extraction_dataset_sha256") != manifest.get("dataset_sha256"):
        problems.append(
            "evals/extraction ha cambiado (dataset_sha256 distinto): las cifras se revisaron "
            "sobre otra demo. Revisa cada caso a mano y actualiza extraction_dataset_sha256."
        )
    ids = [_text(case.get("id"), "id") for case in dataset.cases]
    expected_ids = [f"a{n:03d}" for n in range(1, len(ids) + 1)]
    if ids != expected_ids:
        problems.append("Los ids son a001, a002… correlativos y sin repetir.")
    counts: dict[str, int] = defaultdict(int)
    for case in dataset.cases:
        counts[_text(case.get("category"), "category")] += 1
    wanted = {category.value: size for category, size in CATEGORY_SIZES.items()}
    if dict(counts) != wanted:
        problems.append(f"Reparto por categoría {dict(counts)}; se espera {wanted} (docs/04 §9).")
    accounts = demo(seed)
    for case in dataset.cases:
        problems.extend(_check_case(case, accounts))
    return problems


def _check_case(case: Mapping[str, object], accounts: Mapping[Trade, DemoAccount]) -> Iterator[str]:
    where = _text(case.get("id"), "id")
    account = accounts[Trade(_text(case.get("professional"), "professional"))]
    unknown = set(map(str, _list(case.get("requirements")))) - spec_requirements()
    if unknown:
        yield f"{where}: requisitos que no están en la especificación: {sorted(unknown)}"
    yield from _check_tools(case, where)
    yield from _check_params(case, account, where)
    setup = _object(case.get("setup", {}), "setup")
    extra = {str(doc) for doc in _list(setup.get("approved_documents", []))}
    for doc in sorted(extra - set(account.traps)):
        yield f"{where}: setup carga {doc}, que no es una trampa de {account.trade.value}."
    known = (
        {inv.id for inv in (*account.invoices, *account.issued)}
        | extra
        | {q.id for q in account.quotes}
        | {p.id for p in account.purchases}
    )
    frozen = date.fromisoformat(str(case.get("frozen_date")))
    if frozen <= account.billing_until:
        yield (
            f"{where}: frozen_date {frozen} no es posterior a la facturación de ejemplo de la "
            f"demo ({account.billing_until}): vería emisiones, cobros o envíos futuros."
        )
    cited = [*_list(case.get("expected_sources")), *_list(case.get("acceptable_sources", []))]
    for source in map(str, cited):
        if source not in known:
            yield f"{where}: {source} no es un documento ni un presupuesto de la demo del caso."
    for raw in _list(case.get("derivation", [])):
        step = _object(raw, "derivation[]")
        for key in ("cliente",):
            if step.get(key) is not None and step[key] not in account.customers:
                yield f"{where}: el cliente {step[key]} no es de {account.trade.value}."
        if step.get("proveedor") is not None and step["proveedor"] not in account.supplier_names():
            yield f"{where}: el proveedor «{step['proveedor']}» no es de {account.trade.value}."
    try:
        derived = derive(case, accounts)
    except (DatasetError, KeyError, ValueError) as error:
        yield f"{where}: la derivación no se puede calcular: {error}"
        return
    pairs = (
        ("expected_figures", derived.figures),
        ("expected_sources", derived.sources),
        ("acceptable_sources", derived.acceptable_sources),
    )
    for name, value in pairs:
        written = tuple(map(str, _list(case.get(name, []))))
        if written != value:
            yield (
                f"{where}: {name} no sale de la derivación (escrito {list(written)}, "
                f"derivado {list(value)}). Revísalo a mano."
            )


def _check_tools(case: Mapping[str, object], where: str) -> Iterator[str]:
    expected = list(map(str, _list(case.get("expected_tools"))))
    allowed = list(map(str, _list(case.get("allowed_tools"))))
    for name in (*expected, *allowed):
        try:
            spec = TOOL_CATALOG[ToolName(name)]
        except ValueError:
            yield f"{where}: «{name}» no es una herramienta del catálogo."
            continue
        if spec.kind is ToolKind.WRITE:
            yield f"{where}: «{name}» es de escritura y el dataset no tiene ninguna."
    if set(expected) & set(allowed):
        yield f"{where}: una herramienta no puede ser esperada y permitida a la vez."
    if len(set(expected)) != len(expected) or len(set(allowed)) != len(allowed):
        yield f"{where}: herramientas repetidas."
    if case.get("category") == Category.AMBIGUOUS and set(expected + allowed) & AMOUNT_TOOLS:
        yield f"{where}: una ambigua no consulta importes (docs/04 §4.4)."


def _check_params(case: Mapping[str, object], account: DemoAccount, where: str) -> Iterator[str]:
    expected = set(map(str, _list(case.get("expected_tools"))))
    params = _object(case.get("expected_params"), "expected_params")
    names = account.customer_names()
    for tool, values in params.items():
        if tool not in expected:
            yield f"{where}: expected_params de «{tool}», que no es una herramienta esperada."
            continue
        fields = TOOL_SCHEMAS[ToolName(tool)].arguments.model_fields
        calls = values if isinstance(values, list) else [values]
        for call in calls:
            for key, value in _object(call, tool).items():
                if key not in fields:
                    yield f"{where}: «{tool}» no tiene el parámetro «{key}»."
                if key == "cliente_id" and value is not None:
                    yield from _check_customer(value, names, where)
                if (
                    key == "proveedor_id"
                    and value is not None
                    and value not in account.supplier_names()
                ):
                    yield f"{where}: proveedor_id «{value}» no es un proveedor de la demo."


def _check_customer(
    value: object, names: Mapping[str, list[DemoCustomer]], where: str
) -> Iterator[str]:
    if isinstance(value, str):
        matches = names.get(value, [])
        if len(matches) != 1:
            yield (
                f"{where}: cliente_id «{value}» tiene que ser el nombre de un solo cliente; "
                "si hay homónimos, usa {{name, tax_id}}."
            )
        return
    item = _object(value, "cliente_id")
    name, tax_id = item.get("name"), item.get("tax_id")
    if not any(c.tax_id == tax_id for c in names.get(str(name), [])):
        yield f"{where}: cliente_id {{name, tax_id}} no es un cliente de la demo."


# ------------------------------------------------------------------ huella


def dataset_hashes(directory: Path = AGENT_DIR) -> dict[str, str]:
    return {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in DATASET_FILES
    }


def dataset_sha256(hashes: Mapping[str, str]) -> str:
    joined = "".join(f"{name}\n{hashes[name]}\n" for name in DATASET_FILES)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def manifest_problems(directory: Path = AGENT_DIR) -> list[str]:
    path = directory / "manifest.json"
    if not path.exists():
        return ["Falta evals/agent/manifest.json."]
    manifest = _object(json.loads(path.read_text(encoding="utf-8")), "manifest")
    hashes = dataset_hashes(directory)
    problems = []
    if manifest.get("files") != hashes:
        problems.append(
            "La huella de evals/agent no es la del manifiesto: el dataset ha cambiado. Si el "
            "cambio está revisado, `--write-manifest`."
        )
    if manifest.get("dataset_sha256") != dataset_sha256(hashes):
        problems.append("dataset_sha256 del manifiesto no es el de sus ficheros.")
    return problems


def write_manifest(directory: Path = AGENT_DIR) -> str:
    hashes = dataset_hashes(directory)
    digest = dataset_sha256(hashes)
    manifest = {
        "version": VERSION,
        "algorithm": "sha256",
        "description": (
            "SHA-256 de cada fichero del dataset del agente y, en dataset_sha256, el de la "
            "lista «nombre\\nhuella\\n» de los ficheros en orden. Lo escribe "
            "backend/tools/agent_dataset.py --write-manifest y lo comprueba --check."
        ),
        "files": hashes,
        "dataset_sha256": digest,
    }
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    (directory / "manifest.json").write_bytes(text.encode("utf-8"))
    return digest


# ------------------------------------------------------------------ utilidades


def _object(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        msg = f"{where}: se espera un objeto."
        raise DatasetError(msg)
    return value


def _list(value: object, where: str = "lista") -> list[object]:
    if not isinstance(value, list):
        msg = f"{where}: se espera una lista."
        raise DatasetError(msg)
    return value


def _text(value: object, where: str) -> str:
    if not isinstance(value, str):
        msg = f"{where}: se espera un texto."
        raise DatasetError(msg)
    return value


def _int(value: object, where: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        msg = f"{where}: se espera un entero."
        raise DatasetError(msg)
    return value


# ------------------------------------------------------------------ la orden


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="comprueba el dataset")
    action.add_argument("--derive", action="store_true", help="escribe cifras y fuentes")
    action.add_argument("--write-manifest", action="store_true", help="reescribe la huella")
    args = parser.parse_args(argv)
    dataset = load_dataset()
    if args.derive:
        accounts = demo(_int(dataset.data.get("seed"), "seed"))
        for case in dataset.cases:
            derived = derive(case, accounts)
            sys.stdout.write(
                f"{case['id']}\t{json.dumps(list(derived.figures))}\t"
                f"{json.dumps(list(derived.sources))}\t"
                f"{json.dumps(list(derived.acceptable_sources))}\n"
            )
        return EXIT_OK
    if args.write_manifest:
        problems = check(dataset)
        if problems:
            sys.stdout.write("".join(f"{problem}\n" for problem in problems))
            return EXIT_MISMATCH
        digest = write_manifest()
        sys.stdout.write(f"manifest.json escrito: dataset_sha256 {digest}.\n")
        return EXIT_OK
    problems = [*check(dataset), *manifest_problems()]
    for problem in problems:
        sys.stdout.write(f"{problem}\n")
    if problems:
        return EXIT_MISMATCH
    sys.stdout.write(
        f"{CASES_FILE.name} casa con el esquema, el catálogo y la demo: {len(dataset.cases)} "
        f"casos, dataset_sha256 {dataset_sha256(dataset_hashes())}.\n"
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
