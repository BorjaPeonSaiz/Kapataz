"""El PDF de un presupuesto y lo que hay que saber antes de enviarlo (RF-PR-06, RF-PR-08).

- ``quote_document`` decide qué se imprime: función pura. Los importes salen
  de ``quote_totals`` (RN-02) y nada interno llega al documento: ni el origen
  del precio, ni si una línea es material, ni si va fuera de la obra.
- ``RenderQuotePdf`` genera el PDF de una versión. No cambia nada: un borrador
  sale con la marca «BORRADOR» y con las fechas que tendría si se enviara hoy
  (D1 de ``docs/07``). Enviarlo es ``SendQuote``, aparte.
- ``GetQuoteSendSummary`` da lo que enseña la hoja de confirmación.

El nombre del fichero es el número del presupuesto, sin datos del cliente.
"""

from dataclasses import dataclass, field
from datetime import date

from kapataz.application.ports.pdf_render import (
    CommercialDocument,
    CommercialDocumentKind,
    DocumentLine,
    DocumentParty,
    DocumentTaxRow,
    PdfRenderPort,
)
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.use_cases.prices.samples import today_in_spain
from kapataz.application.use_cases.quotes.common import (
    QuoteVersionNotFoundError,
    own_quote,
)
from kapataz.domain.accounts.model import TenantId, TenantKind
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.errors import MissingQuoteData, QuoteNotFoundError
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.quantity import Percentage
from kapataz.domain.billing.quote import Quote, QuoteTotals, QuoteVersion, quote_totals
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import Customer
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.settings.professional import Professional
from kapataz.domain.spain_time import spain_date

TWO_RATES_NOTE = "Las líneas al 21 % no forman parte de la obra y se facturarán por separado."
# ADR-034: a una empresa la factura puede ir con inversión del sujeto pasivo, que
# se decide al facturar (RF-FA-05).
BUSINESS_VAT_NOTE = (
    "El IVA es el que se repercutiría. Si corresponde aplicar la inversión del sujeto pasivo, "
    "la factura irá sin IVA."
)
_SPANISH_PREFIX = "+34"


@dataclass(frozen=True, slots=True)
class QuotePdf:
    filename: str = field(repr=False)
    content: bytes = field(repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteSendSummary:
    """Lo que enseña la hoja «Pasar a «Enviado»» (``docs/07`` §6.2), calculado aquí.

    ``valid_until`` es hasta cuándo vale si se envía hoy (en España).
    """

    quote: Quote
    version: QuoteVersion
    customer_name: str = field(repr=False)
    totals: QuoteTotals
    valid_until: date
    is_demo: bool
    missing: tuple[MissingQuoteData, ...]


def quote_filename(quote: Quote, version: QuoteVersion) -> str:
    suffix = "" if version.version == 1 else f"-v{version.version}"
    return f"{quote.number}{suffix}.pdf"


def quote_document(
    quote: Quote,
    version: QuoteVersion,
    *,
    customer: Customer,
    professional: Professional | None,
    is_demo: bool,
    today: date,
) -> CommercialDocument:
    totals = quote_totals(version)
    issued = today if version.sent_at is None else spain_date(version.sent_at)
    return CommercialDocument(
        kind=CommercialDocumentKind.QUOTE,
        number=str(quote.number),
        version=version.version,
        issue_date=issued,
        valid_until=_valid_until(version, today),
        issuer=None if professional is None else _issuer(professional),
        recipient=DocumentParty(
            name=customer.name,
            tax_id=None if customer.tax_id is None else customer.tax_id.value,
            address=customer.address,
        ),
        subject=version.subject,
        lines=tuple(
            DocumentLine(
                description=line.description,
                quantity=line.quantity,
                unit=line.unit,
                unit_price=line.unit_price,
                discount=_discount(line.discount),
                amount=line.priced_base,
            )
            for line in version.lines
        ),
        base=totals.base,
        tax_rows=tuple(
            DocumentTaxRow(rate=row.treatment.rate, base=row.base, tax=row.tax)
            for row in totals.breakdown
        ),
        total=totals.total,
        vat_pending=totals.vat_pending,
        totals_notes=_totals_notes(version, totals),
        conditions=version.conditions,
        is_draft=not version.is_sent,
        is_demo=is_demo,
    )


def _discount(discount: Percentage | None) -> Percentage | None:
    """Un descuento del 0 % no se imprime."""
    return None if discount is None or discount.is_zero() else discount


def _valid_until(version: QuoteVersion, today: date) -> date:
    return version.valid_until or version.valid_until_if_sent_on(today)


def _totals_notes(version: QuoteVersion, totals: QuoteTotals) -> tuple[str, ...]:
    notes = []
    if len(totals.breakdown) > 1:
        notes.append(TWO_RATES_NOTE)
    if version.recipient_type is RecipientType.BUSINESS:
        notes.append(BUSINESS_VAT_NOTE)
    return tuple(notes)


def _issuer(professional: Professional) -> DocumentParty:
    return DocumentParty(
        name=professional.name,
        trade_name=professional.trade_name,
        tax_id=None if professional.tax_id is None else professional.tax_id.value,
        address=professional.address,
        phone=None if professional.phone is None else _phone(professional.phone),
        email=None if professional.email is None else professional.email.value,
    )


def _phone(phone: PhoneNumber) -> str:
    """«600 000 000» si es español; si no, tal como se guarda."""
    if not phone.value.startswith(_SPANISH_PREFIX):
        return phone.value
    digits = phone.value.removeprefix(_SPANISH_PREFIX)
    return f"{digits[:3]} {digits[3:6]} {digits[6:]}"


class RenderQuotePdf:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock, render: PdfRenderPort) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._render = render

    async def execute(
        self, tenant_id: TenantId, quote_id: QuoteId, number: int | None = None
    ) -> QuotePdf:
        """El PDF de la versión ``number``, o de la actual. Uno de otra cuenta no existe (RN-10)."""
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            quote = await own_quote(uow, quote_id)
            version = _version(quote, number)
            document = quote_document(
                quote,
                version,
                customer=await _customer(uow, quote),
                professional=await uow.professional.get(),
                is_demo=await _is_demo(uow, tenant_id),
                today=today_in_spain(self._clock),
            )
        # Fuera de la transacción: maquetar no necesita la base de datos.
        content = await self._render.render(document)
        return QuotePdf(filename=quote_filename(quote, version), content=content)


class GetQuoteSendSummary:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, tenant_id: TenantId, quote_id: QuoteId) -> QuoteSendSummary:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            quote = await own_quote(uow, quote_id)
            version = quote.current_version
            return QuoteSendSummary(
                quote=quote,
                version=version,
                customer_name=(await _customer(uow, quote)).name,
                totals=quote_totals(version),
                valid_until=_valid_until(version, today_in_spain(self._clock)),
                is_demo=await _is_demo(uow, tenant_id),
                missing=() if version.is_sent else version.missing_send_data(),
            )


def _version(quote: Quote, number: int | None) -> QuoteVersion:
    if number is None:
        return quote.current_version
    found = next((version for version in quote.versions if version.version == number), None)
    if found is None:
        raise QuoteVersionNotFoundError("Esa versión del presupuesto no existe.")
    return found


async def _customer(uow: UnitOfWork, quote: Quote) -> Customer:
    customer = await uow.customers.get(quote.customer_id)
    if customer is None:  # pragma: no cover - la clave foránea compuesta lo impide
        raise QuoteNotFoundError("El presupuesto no existe.")
    return customer


async def _is_demo(uow: UnitOfWork, tenant_id: TenantId) -> bool:
    tenant = await uow.accounts.get_tenant(tenant_id)
    return tenant is not None and tenant.kind is TenantKind.DEMO
