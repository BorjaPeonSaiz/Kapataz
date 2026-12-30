"""Facturación de ejemplo del espacio de demostración: emitidas, cobros y presupuestos enviados.

Lo usan ``demo_export.py``, que la escribe en los datos de ejemplo de la app
(la emiten sus casos de uso, ``demo_space_billing``), y ``agent_dataset.py``,
que calcula con ella las cifras del dataset del agente
(docs/04-evaluacion-ia.md §4.4). Decisión de Borja del 08/12/2026:
ampliar la demo con facturas emitidas, cobros y presupuestos enviados, emitidos
como los emitiría la app, nunca con SQL ni con filas montadas a mano.

**Qué lleva cada profesional** (sin azar: sale del dataset del generador):

- cuatro facturas emitidas por la app, en la serie ``APP_INVOICE_SERIES``: una
  vencida sin cobrar, una cobrada, una cobrada en parte y una sin vencer;
- dos cobros (el de la cobrada y el parcial);
- dos presupuestos enviados y sin respuesta, con los números siguientes a los
  del dataset (``P-2026-0005``…), que es la serie que ya ocupan los
  presupuestos del dataset (``docs/pendientes.md``, Bloques 7 y 8).

**Fechas.** Empiezan el primer día laborable después del último documento del
profesional en el dataset (factura o presupuesto) y ocupan días laborables
seguidos: la app emite después de lo importado. Así todo queda antes del
06/07/2026, la fecha de los casos del dataset del agente, y la factura vencida
lo está ese día. ``agent_dataset --check`` lo comprueba.

**Serie propia.** Las facturas del histórico importado se numeran ``F-2026-…``
(electricista) y ``FA-2026-…`` (albañil). La app no puede seguir esas series
(su contador empezaría en 1 y repetiría números del histórico, S3-12 en
``docs/pendientes.md``), así que emite en ``FK``, la misma en las dos demos.

**Reglas fiscales.** Las del generador (``synthetic.fiscal``): el tipo de la
obra lo decide el dominio (RN-F-13), inversión del sujeto pasivo solo en obras
del albañil para constructoras y 1 % de IRPF del albañil a empresas.

Los conceptos salen del catálogo de cada profesional, a su precio de
referencia. Las líneas de las facturas emitidas cuentan como muestras del
precio habitual (``price_samples``).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Final
from uuid import UUID

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.calculation import InvoiceTotals
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.payment import PaymentMethod
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.billing.tax import VatTreatment
from kapataz.domain.customers.model import CustomerId
from kapataz.infrastructure.demo.content import RATES_BY_PERCENT, draft_invoice
from kapataz.infrastructure.demo.json_fields import Json
from synthetic.build import QUOTE_VALIDITY_DAYS
from synthetic.fiscal import applies_reverse_charge, line_rate, withholding_rate, works_rate
from synthetic.model import (
    CatalogEntryData,
    CustomerData,
    InvoiceData,
    LineData,
    ProfessionalDataset,
    QuoteData,
    Trade,
)

APP_INVOICE_SERIES: Final = "FK"

# Plazos de pago, en días naturales desde la expedición.
OVERDUE_TERM_DAYS: Final = 7
PAYMENT_TERM_DAYS: Final = 30

_SATURDAY: Final = 5
_WHOLE_EURO: Final = Decimal(1)
_CENT: Final = Decimal("0.01")
# Id de un borrador que solo sirve para calcular importes (``amounts``).
_NIL: Final = UUID(int=0)


@dataclass(frozen=True, slots=True, kw_only=True)
class PaymentData:
    """Un cobro registrado en la app (RF-FA-06)."""

    paid_at: date
    amount: Decimal
    method: PaymentMethod


@dataclass(frozen=True, slots=True, kw_only=True)
class IssuedInvoiceData:
    """Una factura que emite la app, con su número esperado y sus cobros.

    ``invoice.number`` es el que le dará el contador al emitirla, en orden de
    fecha: ``seed_demo`` comprueba que coincide.
    """

    invoice: InvoiceData
    payments: tuple[PaymentData, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class BillingPlan:
    """La facturación de ejemplo de un profesional."""

    invoices: tuple[IssuedInvoiceData, ...]
    sent_quotes: tuple[QuoteData, ...]

    @property
    def last_day(self) -> date:
        """El último día en que pasa algo: una emisión, un cobro o un envío."""
        days = [
            *(item.invoice.issue_date for item in self.invoices),
            *(payment.paid_at for item in self.invoices for payment in item.payments),
            *(quote.issue_date for quote in self.sent_quotes),
        ]
        return max(days)

    @property
    def payment_count(self) -> int:
        return sum(len(item.payments) for item in self.invoices)


# ------------------------------------------------------------------ trabajos


@dataclass(frozen=True, slots=True)
class _Job:
    """Un trabajo de ejemplo: asunto, tipo de cliente y líneas del catálogo."""

    subject: str
    recipient: RecipientType
    contractor: bool
    lines: tuple[tuple[str, str], ...]  # (clave del catálogo, cantidad)


@dataclass(frozen=True, slots=True)
class _Plan:
    """Los trabajos de un profesional, en el orden en que se emiten o se envían."""

    overdue: _Job
    paid: _Job
    partially_paid: _Job
    not_due: _Job
    quotes: tuple[_Job, _Job]


# Los conceptos de las facturas se eligen fuera de los que pregunta el dataset
# del agente por su precio habitual, para que esas cifras no dependan de esto.
_PLANS: Final = {
    Trade.ELECTRICIAN: _Plan(
        overdue=_Job(
            "Revisión de la instalación eléctrica de la comunidad",
            RecipientType.COMMUNITY,
            contractor=False,
            lines=(("revision_comunidad", "1"), ("oficial", "2"), ("detector", "2")),
        ),
        paid=_Job(
            "Instalación de tomas de cocina",
            RecipientType.PRIVATE,
            contractor=False,
            lines=(("toma_25a", "2"), ("tubo", "10"), ("oficial", "1.5"), ("desplazamiento", "1")),
        ),
        partially_paid=_Job(
            "Sustitución del cuadro general de un local",
            RecipientType.BUSINESS,
            contractor=False,
            lines=(("cuadro", "1"), ("oficial", "5"), ("ayudante", "5"), ("tubo", "15")),
        ),
        not_due=_Job(
            "Instalación de portero automático",
            RecipientType.PRIVATE,
            contractor=False,
            lines=(("portero", "1"), ("oficial", "3"), ("desplazamiento", "1")),
        ),
        quotes=(
            _Job(
                "Iluminación del salón",
                RecipientType.PRIVATE,
                contractor=False,
                lines=(("punto_conmutado", "2"), ("foco_led", "6"), ("oficial", "3")),
            ),
            _Job(
                "Ampliación de tomas en una oficina",
                RecipientType.BUSINESS,
                contractor=False,
                lines=(("base_16a", "12"), ("cable_2_5", "80"), ("tubo", "60"), ("oficial", "10")),
            ),
        ),
    ),
    Trade.BRICKLAYER: _Plan(
        overdue=_Job(
            "Reparación de tabique y enfoscado",
            RecipientType.PRIVATE,
            contractor=False,
            lines=(("tabique", "8"), ("enfoscado", "16"), ("peon", "3")),
        ),
        paid=_Job(
            "Ayudas de albañilería a instalaciones",
            RecipientType.BUSINESS,
            contractor=True,
            lines=(("ayudas", "1"), ("oficial", "12")),
        ),
        partially_paid=_Job(
            "Impermeabilización de terraza",
            RecipientType.BUSINESS,
            contractor=False,
            lines=(("impermeabilizacion", "20"), ("andamio", "1")),
        ),
        not_due=_Job(
            "Enfoscado del patio de la comunidad",
            RecipientType.COMMUNITY,
            contractor=False,
            lines=(("enfoscado", "35"), ("peon", "6"), ("escombros", "1")),
        ),
        quotes=(
            _Job(
                "Reforma de baño",
                RecipientType.PRIVATE,
                contractor=False,
                lines=(
                    ("demolicion", "10"),
                    ("alicatado", "18"),
                    ("solado", "5"),
                    ("escombros", "1"),
                    ("oficial", "16"),
                ),
            ),
            _Job(
                "Tabiquería de planta baja",
                RecipientType.BUSINESS,
                contractor=True,
                lines=(("tabique", "90"), ("enfoscado", "60"), ("oficial", "40")),
            ),
        ),
    ),
}


# ------------------------------------------------------------------ construcción


def demo_billing(data: ProfessionalDataset) -> BillingPlan:
    """La facturación de ejemplo del profesional de ``data`` (sin azar)."""
    plan = _PLANS[data.professional.trade]
    start = _next_business_day(_last_document_day(data))
    days = _business_days(start, 5)
    customers = _CustomerPicker(data.customers)
    jobs = (plan.overdue, plan.paid, plan.partially_paid, plan.not_due)
    issue_days = (days[0], days[1], days[2], days[3])
    due_days = (
        days[0] + timedelta(days=OVERDUE_TERM_DAYS),
        *(day + timedelta(days=PAYMENT_TERM_DAYS) for day in issue_days[1:]),
    )
    numbers = _numbers(issue_days)
    invoices = [
        _invoice(data, job, customers.pick(job), number, issued, due)
        for job, number, issued, due in zip(jobs, numbers, issue_days, due_days, strict=True)
    ]
    overdue, paid, partial, not_due = invoices
    issued = (
        IssuedInvoiceData(invoice=overdue, payments=()),
        IssuedInvoiceData(
            invoice=paid,
            payments=(
                PaymentData(paid_at=days[3], amount=collectible(paid), method=_method(paid)),
            ),
        ),
        IssuedInvoiceData(
            invoice=partial,
            payments=(
                PaymentData(
                    paid_at=days[4],
                    amount=_half_in_euros(collectible(partial)),
                    method=_method(partial),
                ),
            ),
        ),
        IssuedInvoiceData(invoice=not_due, payments=()),
    )
    first_quote = _next_quote_number(data)
    quotes = tuple(
        _quote(data, job, customers.pick(job), _quote_number(first_quote, offset), day)
        for offset, (job, day) in enumerate(zip(plan.quotes, (days[1], days[4]), strict=True))
    )
    return BillingPlan(invoices=issued, sent_quotes=quotes)


def _last_document_day(data: ProfessionalDataset) -> date:
    return max(
        *(invoice.issue_date for invoice in data.invoices),
        *(quote.issue_date for quote in data.quotes),
    )


def _next_business_day(after: date) -> date:
    day = after + timedelta(days=1)
    while day.weekday() >= _SATURDAY:
        day += timedelta(days=1)
    return day


def _business_days(start: date, count: int) -> list[date]:
    days = [start]
    while len(days) < count:
        days.append(_next_business_day(days[-1]))
    return days


def _numbers(issue_days: Sequence[date]) -> list[str]:
    """Los números que dará el contador de la serie, en orden de fecha (RN-F-01)."""
    numbers: list[str] = []
    last: DocumentNumber | None = None
    for day in issue_days:
        sequence = 1 if last is None or last.year != day.year else last.sequence + 1
        last = DocumentNumber(Series(APP_INVOICE_SERIES), day.year, sequence)
        numbers.append(str(last))
    return numbers


class _CustomerPicker:
    """El cliente de cada trabajo: del tipo que pide y sin repetir, de los más nuevos.

    Se eligen por orden de alta, del más reciente al más antiguo: son los que
    tienen trabajos nuevos en la app.
    """

    def __init__(self, customers: Sequence[CustomerData]) -> None:
        self._customers = sorted(customers, key=lambda c: (c.since, c.key), reverse=True)
        self._used: set[str] = set()

    def pick(self, job: _Job) -> CustomerData:
        for customer in self._customers:
            if (
                customer.key not in self._used
                and customer.recipient_type is job.recipient
                and customer.is_contractor is job.contractor
            ):
                self._used.add(customer.key)
                return customer
        msg = f"El dataset no tiene un cliente libre para «{job.subject}»."
        raise ValueError(msg)


def _lines(
    data: ProfessionalDataset, job: _Job, customer: CustomerData
) -> tuple[tuple[LineData, ...], bool, bool | None]:
    """Líneas con su tipo de IVA, si va con inversión y la vivienda (RN-F-13)."""
    catalog = {entry.key: entry for entry in data.catalog}
    trade = data.professional.trade
    reverse_charge = applies_reverse_charge(trade, is_contractor=customer.is_contractor)
    # A un particular o a una comunidad se le pregunta por la vivienda: en la demo, de más
    # de dos años, como la mayoría de las del generador.
    dwelling = None if customer.recipient_type is RecipientType.BUSINESS else True
    raw = [_line(catalog[key], Decimal(quantity)) for key, quantity in job.lines]
    works = works_rate(raw, customer.recipient_type, dwelling_over_two_years=dwelling)
    rate = line_rate(outside_works=False, works=works, reverse_charge=reverse_charge)
    lines = tuple(
        LineData(
            description=line.description,
            quantity=line.quantity,
            unit=line.unit,
            unit_price=line.unit_price,
            discount=None,
            is_material=line.is_material,
            outside_works=False,
            catalog_key=line.catalog_key,
            vat_rate=rate,
        )
        for line in raw
    )
    return lines, reverse_charge, dwelling


def _line(entry: CatalogEntryData, quantity: Decimal) -> LineData:
    return LineData(
        description=entry.concept,
        quantity=quantity,
        unit=entry.unit,
        unit_price=entry.reference_price,
        discount=None,
        is_material=entry.is_material,
        outside_works=False,
        catalog_key=entry.key,
        vat_rate=None,
    )


def _invoice(
    data: ProfessionalDataset,
    job: _Job,
    customer: CustomerData,
    number: str,
    issue_date: date,
    due_date: date,
) -> InvoiceData:
    lines, reverse_charge, dwelling = _lines(data, job, customer)
    return InvoiceData(
        number=number,
        customer_key=customer.key,
        issue_date=issue_date,
        due_date=due_date,
        subject=job.subject,
        lines=lines,
        reverse_charge=reverse_charge,
        withholding_rate=withholding_rate(data.professional.trade, customer.recipient_type),
        guarantee_rate=None,
        quote_number=None,
        recipient_type=customer.recipient_type,
        dwelling_over_two_years=dwelling,
        detailed=True,
    )


def _next_quote_number(data: ProfessionalDataset) -> DocumentNumber:
    """El siguiente a los presupuestos del dataset en su serie (no hay contador todavía)."""
    last = max(DocumentNumber.parse(quote.number) for quote in data.quotes)
    return DocumentNumber(last.series, last.year, last.sequence + 1)


def _quote_number(first: DocumentNumber, offset: int) -> str:
    return str(DocumentNumber(first.series, first.year, first.sequence + offset))


def _quote(
    data: ProfessionalDataset, job: _Job, customer: CustomerData, number: str, day: date
) -> QuoteData:
    lines, reverse_charge, dwelling = _lines(data, job, customer)
    return QuoteData(
        number=number,
        customer_key=customer.key,
        issue_date=day,
        valid_until=day + timedelta(days=QUOTE_VALIDITY_DAYS),
        status=QuoteStatus.SENT,
        recipient_type=customer.recipient_type,
        dwelling_over_two_years=dwelling,
        subject=job.subject,
        lines=lines,
        reverse_charge=reverse_charge,
        detailed=True,
    )


def _half_in_euros(amount: Decimal) -> Decimal:
    """La mitad, en euros enteros hacia abajo: el cobro a cuenta de la cobrada en parte."""
    return (amount / 2).quantize(_WHOLE_EURO, ROUND_DOWN).quantize(_CENT)


def _method(invoice: InvoiceData) -> PaymentMethod:
    """Transferencia a una empresa; Bizum a un particular o una comunidad (nunca efectivo)."""
    if invoice.recipient_type is RecipientType.BUSINESS:
        return PaymentMethod.TRANSFER
    return PaymentMethod.BIZUM


# ------------------------------------------------------------------ dominio


def treatment(invoice: InvoiceData) -> VatTreatment:
    """Tratamiento de IVA de la factura: un solo tipo, el de la obra, o inversión."""
    if invoice.reverse_charge:
        return VatTreatment.reverse_charge()
    rates = {line.vat_rate for line in invoice.lines}
    if len(rates) != 1:
        msg = f"{invoice.number}: la app emite un solo tipo de IVA por factura (RN-F-13)."
        raise ValueError(msg)
    (rate,) = rates
    return VatTreatment.taxed(RATES_BY_PERCENT[Decimal(str(rate))])


def invoice_json(item: IssuedInvoiceData) -> Json:
    """La factura como la llevan los datos de ejemplo de la app (``infrastructure/demo``)."""
    invoice = item.invoice
    rate = treatment(invoice).rate
    return {
        "number": invoice.number,
        "customer": invoice.customer_key,
        "issue_date": invoice.issue_date.isoformat(),
        "due_date": invoice.due_date.isoformat(),
        "subject": invoice.subject,
        "recipient_type": invoice.recipient_type.value,
        "dwelling_over_two_years": invoice.dwelling_over_two_years,
        # Sin tipo, inversión del sujeto pasivo.
        "vat_rate": None if rate is None else str(rate.percent),
        "withholding_rate": optional_decimal(invoice.withholding_rate),
        "lines": [{**line_json(line), "unit": line.unit} for line in invoice.lines],
        "payments": [
            {
                "paid_at": payment.paid_at.isoformat(),
                "amount": str(payment.amount),
                "method": payment.method.value,
            }
            for payment in item.payments
        ],
    }


def line_json(line: LineData) -> Json:
    return {
        "description": line.description,
        "quantity": str(line.quantity),
        "unit_price": str(line.unit_price),
        "discount": optional_decimal(line.discount),
        "is_material": line.is_material,
        "outside_works": line.outside_works,
    }


def optional_decimal(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def collectible(invoice: InvoiceData) -> Decimal:
    """Lo que paga el cliente: total menos la retención de IRPF (``InvoiceTotals``)."""
    return _totals(invoice).collectible.amount


def amounts(invoice: InvoiceData) -> tuple[Decimal, Decimal, Decimal]:
    """Base, cuota y lo cobrable de la factura, con las reglas del dominio (RN-03)."""
    totals = _totals(invoice)
    return totals.base.amount, totals.tax.amount, totals.collectible.amount


def _totals(invoice: InvoiceData) -> InvoiceTotals:
    draft = draft_invoice(
        invoice_json(IssuedInvoiceData(invoice=invoice, payments=())),
        invoice_id=InvoiceId(_NIL),
        tenant_id=TenantId(_NIL),
        customer_id=CustomerId(_NIL),
    )
    return draft.totals
