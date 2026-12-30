"""Los datos de ejemplo de un profesional, del JSON al dominio (RF-CF-04, ADR-020).

El JSON lo escribe ``tools/demo_export.py`` con lo que da el generador. Lo usan
la app, con el fichero que lleva dentro (``packaged.py``), y ``seed_demo``, con
el que arma en memoria: los dos cargan lo mismo.

Todo pasa por la validación del dominio. Las fechas son días; la hora de todo
es la que pone ``start_of_day``.
"""

from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Final
from uuid import uuid4

from kapataz.application.use_cases.demo_space import (
    DemoApproved,
    DemoBilling,
    DemoContent,
    DemoDiscarded,
    DemoDocumentOutcome,
    DemoImportedDocument,
    DemoInvoice,
    DemoPayment,
    DemoPendingReview,
    DemoPurchase,
    start_of_day,
)
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.ids import InvoiceId, QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.payment import PaymentMethod
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import (
    PriceSource,
    PriceSourceKind,
    Quote,
    QuoteLine,
    QuoteStatus,
    QuoteVersion,
)
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId, CatalogItemOrigin
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.settings.professional import Professional
from kapataz.infrastructure.demo.documents import HistoryDocument
from kapataz.infrastructure.demo.json_fields import (
    DemoDataError,
    Json,
    day,
    decimal,
    flag,
    items,
    mapping,
    money,
    percentage,
    shape,
    text,
)

RATES_BY_PERCENT: Final = {rate.percent: rate for rate in (TaxRate.general(), TaxRate.reduced())}


def demo_content(
    data: Json, tenant_id: TenantId, documents: Sequence[HistoryDocument] = ()
) -> DemoContent:
    """El contenido en la cuenta ``tenant_id``, con ids nuevos.

    Cada factura del histórico que entra aprobada se enlaza con el cliente de su
    NIF (RF-IN-08); las que entran en revisión se enlazan al aprobarlas.
    """
    since = _day(data, "since")
    customers = {
        text(item.get("key"), "customers.key"): _customer(item, tenant_id)
        for item in _objects(data, "customers")
    }
    catalog = {
        text(item.get("key"), "catalog.key"): _catalog_item(item, tenant_id, since)
        for item in _objects(data, "catalog")
    }
    quotes = [
        (_quote(item, tenant_id, customers, catalog), _flag(item, "send"))
        for item in _objects(data, "quotes")
    ]
    return DemoContent(
        professional=_professional(
            mapping(data.get("professional"), "professional"), tenant_id, since
        ),
        customers=tuple(customers.values()),
        catalog=tuple(catalog.values()),
        quotes=tuple(quote for quote, _ in quotes),
        history=_imported(documents, customers.values()),
        billing=DemoBilling(
            quotes_to_send=tuple(quote for quote, send in quotes if send),
            invoices=tuple(
                _invoice(item, tenant_id, customers) for item in _objects(data, "invoices")
            ),
        ),
    )


def _professional(item: Json, tenant_id: TenantId, since: date) -> Professional:
    return Professional(
        tenant_id=tenant_id,
        name=_text(item, "name"),
        tax_id=TaxId(_text(item, "tax_id")),
        address=_text(item, "address"),
        updated_at=start_of_day(since),
        trade_name=_text(item, "trade_name"),
        phone=PhoneNumber.parse(_text(item, "phone")),
        email=EmailAddress.parse(_text(item, "email")),
        iban=Iban.parse(_text(item, "iban")),
        # El histórico ya ocupa las otras series (docs/08 §4).
        invoice_series=Series(_text(item, "invoice_series")),
    )


def _customer(item: Json, tenant_id: TenantId) -> Customer:
    return Customer(
        id=CustomerId(uuid4()),
        tenant_id=tenant_id,
        name=_text(item, "name"),
        tax_id=TaxId(_text(item, "tax_id")),
        address=_text(item, "address"),
        created_at=start_of_day(_day(item, "since")),
    )


def _catalog_item(item: Json, tenant_id: TenantId, since: date) -> CatalogItem:
    return CatalogItem(
        id=CatalogItemId(uuid4()),
        tenant_id=tenant_id,
        concept=_text(item, "concept"),
        unit=_text(item, "unit"),
        reference_price=_money(item, "reference_price"),
        origin=CatalogItemOrigin.MANUAL,
        is_material=_flag(item, "is_material"),
        created_at=start_of_day(since),
    )


# ------------------------------------------------------------ presupuestos y facturas


def _quote(
    item: Json,
    tenant_id: TenantId,
    customers: Mapping[str, Customer],
    catalog: Mapping[str, CatalogItem],
) -> Quote:
    issue_date, valid_until = _day(item, "issue_date"), _day(item, "valid_until")
    created_at = start_of_day(issue_date)
    status = QuoteStatus(_text(item, "status"))
    sent = status is not QuoteStatus.DRAFT
    version = QuoteVersion(
        id=QuoteVersionId(uuid4()),
        version=1,
        lines=tuple(_quote_line(line, catalog) for line in _objects(item, "lines")),
        recipient_type=RecipientType(_text(item, "recipient_type")),
        dwelling_over_two_years=_optional_flag(item, "dwelling_over_two_years"),
        # La validez cuenta desde el envío (ADR-034): el borrador guarda los
        # días, y lo que no es borrador se envió el día de su fecha.
        validity_days=(valid_until - issue_date).days,
        valid_until=valid_until if sent else None,
        created_at=created_at,
        sent_at=created_at if sent else None,
    )
    return Quote(
        id=QuoteId(uuid4()),
        tenant_id=tenant_id,
        customer_id=_of(customers, item, "customer").id,
        number=DocumentNumber.parse(_text(item, "number")),
        status=status,
        versions=(version,),
        created_at=created_at,
    )


def _quote_line(line: Json, catalog: Mapping[str, CatalogItem]) -> QuoteLine:
    return QuoteLine(
        id=QuoteLineId(uuid4()),
        description=_text(line, "description"),
        quantity=Quantity(_decimal(line, "quantity")),
        unit_price=_money(line, "unit_price"),
        price_source=_price_source(line, catalog),
        discount=percentage(line.get("discount"), "discount"),
        is_material=_flag(line, "is_material"),
        outside_works=_flag(line, "outside_works"),
    )


def _price_source(line: Json, catalog: Mapping[str, CatalogItem]) -> PriceSource:
    """Una línea que sale de un concepto del catálogo lo cita (RN-06); las demás, a mano."""
    if line.get("catalog") is None:
        return PriceSource.manual()
    return PriceSource(kind=PriceSourceKind.CATALOG, reference_id=_of(catalog, line, "catalog").id)


def _invoice(item: Json, tenant_id: TenantId, customers: Mapping[str, Customer]) -> DemoInvoice:
    return DemoInvoice(
        draft=draft_invoice(
            item,
            invoice_id=InvoiceId(uuid4()),
            tenant_id=tenant_id,
            customer_id=_of(customers, item, "customer").id,
        ),
        number=DocumentNumber.parse(_text(item, "number")),
        payments=tuple(
            DemoPayment(
                paid_at=_day(payment, "paid_at"),
                amount=_money(payment, "amount"),
                method=PaymentMethod(_text(payment, "method")),
            )
            for payment in _objects(item, "payments")
        ),
    )


def draft_invoice(
    item: Json, *, invoice_id: InvoiceId, tenant_id: TenantId, customer_id: CustomerId
) -> Invoice:
    """El borrador de la app para una factura de ejemplo: lo que se emite (RF-FA-02)."""
    return Invoice(
        id=invoice_id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        series=DocumentNumber.parse(_text(item, "number")).series,
        treatment=_treatment(item),
        lines=tuple(
            LineItem(
                description=_text(line, "description"),
                quantity=Quantity(_decimal(line, "quantity")),
                unit=_text(line, "unit"),
                unit_price=_money(line, "unit_price"),
                discount=percentage(line.get("discount"), "discount"),
                is_material=_flag(line, "is_material"),
                outside_works=_flag(line, "outside_works"),
            )
            for line in _objects(item, "lines")
        ),
        created_at=start_of_day(_day(item, "issue_date")),
        description=_text(item, "subject"),
        recipient_type=RecipientType(_text(item, "recipient_type")),
        dwelling_over_two_years=_optional_flag(item, "dwelling_over_two_years"),
        withholding_rate=percentage(item.get("withholding_rate"), "withholding_rate"),
        due_date=_day(item, "due_date"),
    )


def _treatment(item: Json) -> VatTreatment:
    """Un solo tipo por factura (RN-F-13); sin tipo, inversión del sujeto pasivo."""
    percent = decimal(item.get("vat_rate"), "vat_rate")
    if percent is None:
        return VatTreatment.reverse_charge()
    rate = RATES_BY_PERCENT.get(percent)
    if rate is None:
        raise shape("vat_rate")
    return VatTreatment.taxed(rate)


# ------------------------------------------------------------ documentos importados


def _imported(
    documents: Sequence[HistoryDocument], customers: Iterable[Customer]
) -> tuple[DemoImportedDocument, ...]:
    by_tax_id = {str(customer.tax_id): customer.id for customer in customers if customer.tax_id}
    return tuple(
        DemoImportedDocument(
            filename=document.name,
            content=document.content,
            text_source=document.text_source,
            outcome=_outcome(document, by_tax_id),
        )
        for document in documents
    )


def _outcome(document: HistoryDocument, by_tax_id: Mapping[str, CustomerId]) -> DemoDocumentOutcome:
    """Descartado si es un «otro»; en revisión si el dominio le ve motivos; si no, aprobado.

    Uno de un proveedor, aprobado como compra (RN-14): su proveedor lo crea la aprobación.
    """
    if document.other is not None:
        return DemoDiscarded(other=document.other)
    extraction = document.extraction
    if extraction is None:  # pragma: no cover - lo impide HistoryDocument
        msg = f"{document.name} no trae extracción ni es un «otro»."
        raise DemoDataError(msg)
    if document.review_reasons:
        return DemoPendingReview(extraction=extraction)
    if extraction.kind.is_supplier:
        return DemoPurchase(extraction=extraction)
    printed = extraction.customer.tax_id.value
    customer_id = None if printed is None else by_tax_id.get(str(TaxId(printed)))
    if customer_id is None:
        # Los PDF son de estos datos: un cliente que no está en ellos es un PDF ajeno.
        msg = f"El cliente de {document.name} no está entre los de los datos de ejemplo."
        raise DemoDataError(msg)
    return DemoApproved(extraction=extraction, customer_id=customer_id)


# ------------------------------------------------------------ campos obligatorios


def _objects(item: Json, field: str) -> list[Json]:
    return [mapping(value, field) for value in items(item.get(field), field)]


def _text(item: Json, field: str) -> str:
    return text(item.get(field), field)


def _flag(item: Json, field: str) -> bool:
    return flag(item.get(field), field)


def _optional_flag(item: Json, field: str) -> bool | None:
    return None if item.get(field) is None else _flag(item, field)


def _day(item: Json, field: str) -> date:
    value = day(item.get(field), field)
    if value is None:
        raise shape(field)
    return value


def _decimal(item: Json, field: str) -> Decimal:
    value = decimal(item.get(field), field)
    if value is None:
        raise shape(field)
    return value


def _money(item: Json, field: str) -> Money:
    value = money(item.get(field), field)
    if value is None:
        raise shape(field)
    return value


def _of[T](known: Mapping[str, T], item: Json, field: str) -> T:
    """Lo que nombra ``field``, que tiene que estar en los mismos datos."""
    found = known.get(_text(item, field))
    if found is None:
        raise shape(field)
    return found
