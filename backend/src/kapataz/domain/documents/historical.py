"""Histórico importado: HistoricalInvoice, HistoricalQuote y HistoricalLine.

RF-IN-09, RN-F-08 y ADR-017.

Es lo que queda de un documento al aprobar su extracción (RF-IN-06). Es de solo
lectura: estos tipos no tienen métodos que lo cambien, ni serie, ni contador,
ni estado fiscal, ni ``BillingRecord``. Corregirlo es excluirlo y volver a
aprobar el documento, que crea otro (``SourceDocument.reopen``); nunca se
modifica (RF-IN-09).

Traducción del total impreso (ADR-020, decisión 4; ADR-017, cierre):

- Se guarda lo impreso: las filas del desglose (tipo, base y cuota), la
  retención de IRPF, la garantía, el total y el líquido.
- Los importes del dominio se **derivan** de las filas y las retenciones, con
  los mismos nombres que ``InvoiceTotals``, para que las consultas traten igual
  las dos fuentes: ``total_amount`` = base + cuota (ImporteTotal de la AEAT),
  ``collectible`` = ``total_amount`` − IRPF (lo que equivale al ``total``
  impreso) y ``amount_due`` = ``collectible`` − garantía.
- ``printed_total`` es el total tal como se imprimió. Si el usuario aprobó
  manteniendo un total que no cuadra, ``printed_total`` ≠ ``collectible``: las
  consultas usan los importes derivados, porque base y cuota son lo que se
  declaró, y la cita al documento enseña lo impreso.

No se reutiliza ``InvoiceTotals`` ni ``LineItem``: su ``TaxRate`` es la lista
cerrada de lo que la app emite (un 18 % antiguo no cabe), su ``LineItem``
recalcula la base que aquí es impresa y lleva marcas de la emisión (material,
origen) que un documento ajeno no tiene. Se comparten los objetos de valor
``Money``, ``Quantity`` y ``Percentage``.

El asunto del trabajo (``subject``) se guarda tal como se aprobó (ADR-017,
ajuste del 01/12/2026): es lo que la búsqueda de trabajos parecidos indexa del
documento entero (ADR-007).
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import TypedDict
from uuid import UUID

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.calculation import line_base
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.customers.tax_id import TaxId, domestic_tax_id
from kapataz.domain.documents.errors import InvalidHistoricalDocumentError
from kapataz.domain.documents.extraction import (
    MAX_SUBJECT_LENGTH,
    MAX_TEXT_LENGTH,
    DocumentKind,
    ExtractedLine,
    ExtractedParty,
    Extraction,
    is_printed_tax_id,
    is_printed_text,
    is_subject_text,
)
from kapataz.domain.documents.ids import HistoricalInvoiceId, HistoricalQuoteId, SourceDocumentId
from kapataz.domain.redaction import masked_repr, name_repr, tax_id_repr

# El asunto, como en ``Extraction``: puede llevar el domicilio de la obra.
_SUBJECT_REPR = name_repr


@dataclass(frozen=True, slots=True)
class HistoricalParty:
    """Emisor o cliente tal como figuran en el documento importado.

    ``tax_id`` es el NIF impreso, válido o no: el histórico conserva el
    documento como es. Para enlazar con un ``Customer`` (RF-IN-08) se usa
    ``valid_tax_id``.
    """

    name: str
    tax_id: str | None
    address: str | None

    def __post_init__(self) -> None:
        _check_text(self.name, "El nombre")
        if self.address is not None:
            _check_text(self.address, "El domicilio")
        if self.tax_id is not None and not is_printed_tax_id(self.tax_id):
            raise InvalidHistoricalDocumentError("El NIF impreso va normalizado.")

    def __repr__(self) -> str:
        # Política común de ``domain.redaction``. El NIF impreso es texto, no
        # ``TaxId``, así que se oculta aquí con el mismo criterio.
        return masked_repr(self, name=name_repr, tax_id=tax_id_repr, address=name_repr)

    @property
    def valid_tax_id(self) -> TaxId | None:
        # Uno impreso como NIF-IVA («ESB12345674») es el mismo NIF.
        return None if self.tax_id is None else TaxId.from_printed(domestic_tax_id(self.tax_id))


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoricalLine:
    """Línea del histórico: lo impreso, con su base (``amount``) siempre presente.

    Sirve para el precio habitual de un concepto (RN-07) y los trabajos
    parecidos: por eso el importe no puede faltar, aunque falten el precio o
    la cantidad (una partida alzada).
    """

    description: str
    quantity: Quantity | None
    unit: str | None
    unit_price: Money | None
    discount: Percentage | None
    amount: Money
    vat_rate: Percentage | None

    def __post_init__(self) -> None:
        _check_text(self.description, "El concepto")
        if self.unit is not None:
            _check_text(self.unit, "La unidad")


@dataclass(frozen=True, slots=True)
class HistoricalVatRow:
    """Fila del desglose de IVA impresa. ``rate`` None: inversión del sujeto pasivo."""

    rate: Percentage | None
    base: Money
    tax: Money


@dataclass(frozen=True, slots=True)
class HistoricalShare:
    """Retención de IRPF o de garantía impresa: el importe y, si consta, el tipo."""

    rate: Percentage | None
    amount: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class _HistoricalDocument:
    """Lo común a una factura y un presupuesto del histórico.

    ``customer_id`` es el cliente de la cuenta con el que se enlaza al aprobar
    (RF-IN-08); ``customer`` es cómo figura en el papel, que no cambia aunque
    el cliente cambie después. ``subject`` es el asunto del trabajo, si el
    documento lo trae y se leyó.

    El ``repr`` lo definen aquí y lo heredan la factura y el presupuesto
    (``repr=False`` en ellos), para que ninguno enseñe el asunto en claro.
    """

    tenant_id: TenantId
    source_document_id: SourceDocumentId
    customer_id: CustomerId
    number: str
    issue_date: date
    issuer: HistoricalParty | None
    customer: HistoricalParty
    lines: tuple[HistoricalLine, ...]
    vat_breakdown: tuple[HistoricalVatRow, ...]
    reverse_charge: bool
    withholding: HistoricalShare | None
    guarantee: HistoricalShare | None
    printed_total: Money
    printed_amount_due: Money | None
    approved_at: datetime
    subject: str | None

    def __repr__(self) -> str:
        return masked_repr(self, subject=_SUBJECT_REPR)

    def __post_init__(self) -> None:
        _check_text(self.number, "El número")
        if self.subject is not None and not is_subject_text(self.subject):
            msg = (
                "El asunto va con los espacios normalizados, sin caracteres de control, "
                f"y admite {MAX_SUBJECT_LENGTH} caracteres."
            )
            raise InvalidHistoricalDocumentError(msg)
        if not self.lines:
            raise InvalidHistoricalDocumentError("Un documento del histórico tiene líneas.")
        if not self.vat_breakdown:
            raise InvalidHistoricalDocumentError("Un documento del histórico tiene desglose.")
        rates = [row.rate for row in self.vat_breakdown]
        if len(set(rates)) != len(rates):
            raise InvalidHistoricalDocumentError("El desglose de IVA no repite tipo.")
        if self.approved_at.tzinfo is None:
            raise InvalidHistoricalDocumentError("La aprobación debe llevar zona horaria.")
        # Que los importes derivados quepan en Money se comprueba al crearlo,
        # no cuando una consulta los pida.
        _ = self.amount_due

    @property
    def base(self) -> Money:
        return sum_money(row.base for row in self.vat_breakdown)

    @property
    def tax(self) -> Money:
        return sum_money(row.tax for row in self.vat_breakdown)

    @property
    def total_amount(self) -> Money:
        """Base + cuota: el ImporteTotal de la AEAT, como ``InvoiceTotals.total_amount``."""
        return self.base + self.tax

    @property
    def withholding_amount(self) -> Money:
        return Money.zero() if self.withholding is None else self.withholding.amount

    @property
    def guarantee_amount(self) -> Money:
        return Money.zero() if self.guarantee is None else self.guarantee.amount

    @property
    def collectible(self) -> Money:
        """Total − retención de IRPF: lo que equivale al total impreso (ADR-020, decisión 4)."""
        return self.total_amount - self.withholding_amount

    @property
    def amount_due(self) -> Money:
        """Líquido a percibir: ``collectible`` − garantía."""
        return self.collectible - self.guarantee_amount

    @property
    def matches_printed_total(self) -> bool:
        """Si el total impreso cuadra; si no, se aprobó aceptando la diferencia."""
        return self.printed_total == self.collectible


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class HistoricalInvoice(_HistoricalDocument):
    """Factura emitida por el profesional antes de usar la app, ya revisada."""

    id: HistoricalInvoiceId
    due_date: date | None


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class HistoricalQuote(_HistoricalDocument):
    """Presupuesto anterior a la app, ya revisado.

    Alimenta el precio habitual y los presupuestos parecidos (RF-PR-02, RN-06),
    pero no los presupuestos pendientes de respuesta (RF-CO-04), que son los
    de la app.
    """

    id: HistoricalQuoteId
    valid_until: date | None


def historical_from(
    extraction: Extraction,
    *,
    historical_id: UUID,
    tenant_id: TenantId,
    source_document_id: SourceDocumentId,
    customer_id: CustomerId,
    approved_at: datetime,
) -> HistoricalInvoice | HistoricalQuote:
    """Histórico de una extracción aprobada: factura o presupuesto según su clase.

    Quien llama ya ha comprobado que no quedan motivos que bloqueen
    (``SourceDocument.approve``); si aun así falta un dato, es un error.
    """
    common = _CommonFields(
        tenant_id=tenant_id,
        source_document_id=source_document_id,
        customer_id=customer_id,
        number=_required(extraction.number.value, "el número"),
        issue_date=_required(extraction.issue_date.value, "la fecha"),
        issuer=_party_or_none(extraction.issuer),
        customer=_party(extraction.customer),
        lines=tuple(_line(line) for line in extraction.lines),
        vat_breakdown=tuple(
            HistoricalVatRow(
                rate=row.rate.value,
                base=_required(row.base.value, "la base"),
                tax=_required(row.amount.value, "la cuota"),
            )
            for row in extraction.vat_breakdown
        ),
        reverse_charge=extraction.reverse_charge.value is True,
        withholding=_share(extraction.withholding_rate.value, extraction.withholding_amount.value),
        guarantee=_share(extraction.guarantee_rate.value, extraction.guarantee_amount.value),
        printed_total=_required(extraction.total.value, "el total"),
        printed_amount_due=extraction.amount_due.value,
        approved_at=approved_at,
        # Sin leer (``subject`` None) y leído sin valor son lo mismo aquí: el
        # histórico no guarda confianzas, solo lo que consta.
        subject=None if extraction.subject is None else extraction.subject.value,
    )
    if extraction.kind.is_supplier:
        # RN-14: una compra nunca entra en el histórico de ventas.
        raise InvalidHistoricalDocumentError("Un documento de un proveedor no es del histórico.")
    if extraction.kind is DocumentKind.INVOICE:
        return HistoricalInvoice(
            id=HistoricalInvoiceId(historical_id), due_date=extraction.due_date.value, **common
        )
    return HistoricalQuote(
        id=HistoricalQuoteId(historical_id), valid_until=extraction.valid_until.value, **common
    )


class _CommonFields(TypedDict):
    tenant_id: TenantId
    source_document_id: SourceDocumentId
    customer_id: CustomerId
    number: str
    issue_date: date
    issuer: HistoricalParty | None
    customer: HistoricalParty
    lines: tuple[HistoricalLine, ...]
    vat_breakdown: tuple[HistoricalVatRow, ...]
    reverse_charge: bool
    withholding: HistoricalShare | None
    guarantee: HistoricalShare | None
    printed_total: Money
    printed_amount_due: Money | None
    approved_at: datetime
    subject: str | None


def _party(party: ExtractedParty) -> HistoricalParty:
    return HistoricalParty(
        name=_required(party.name.value, "el nombre del cliente"),
        tax_id=party.tax_id.value,
        address=party.address.value,
    )


def _party_or_none(party: ExtractedParty) -> HistoricalParty | None:
    # El emisor es el propio profesional: si no se leyó su nombre, no se
    # inventa; el documento se cita igual.
    if party.name.value is None:
        return None
    return _party(party)


def _line(line: ExtractedLine) -> HistoricalLine:
    quantity, price, discount = line.quantity.value, line.unit_price.value, line.discount.value
    amount = line.amount.value
    if amount is None and quantity is not None and price is not None:
        # Sin importe impreso, la base de la línea la calcula el dominio (RN-02).
        amount = line_base(quantity, price.to_money(), discount)
    return HistoricalLine(
        description=_required(line.concept.value, "el concepto de una línea"),
        quantity=quantity,
        unit=line.unit.value,
        unit_price=None if price is None else price.to_money(),
        discount=discount,
        amount=_required(amount, "el importe de una línea"),
        vat_rate=line.vat_rate.value,
    )


def _share(rate: Percentage | None, amount: Money | None) -> HistoricalShare | None:
    if amount is None:
        if rate is not None:
            raise InvalidHistoricalDocumentError("Una retención con tipo necesita su importe.")
        return None
    return HistoricalShare(rate=rate, amount=amount)


def _required[T](value: T | None, what: str) -> T:
    if value is None:
        msg = f"Falta {what}: no se puede guardar en el histórico."
        raise InvalidHistoricalDocumentError(msg)
    return value


def _check_text(text: str, what: str) -> None:
    # El criterio es el de la extracción (``is_printed_text``): lo que se pudo
    # aprobar siempre cabe en el histórico. Solo cambia el error.
    if not is_printed_text(text):
        msg = (
            f"{what} no puede estar vacío ni tener espacios en los bordes, "
            f"y admite {MAX_TEXT_LENGTH} caracteres."
        )
        raise InvalidHistoricalDocumentError(msg)
