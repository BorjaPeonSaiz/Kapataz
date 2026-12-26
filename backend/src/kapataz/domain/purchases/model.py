"""Compra: PurchaseDocument, con su PurchaseKind, PurchaseLine y PurchaseVatRow (ADR-036).

Es lo que queda de un documento de proveedor al confirmarlo. De solo lectura,
como el histórico (ADR-017): estos tipos no tienen métodos que la cambien, y
corregirla es excluir el documento y volver a confirmarlo (RN-08). Solo cambia
su proveedor al confirmar una fusión (RF-CM-02).

Más flexible que el histórico, porque los documentos de un proveedor no tienen
la forma de los propios:

- Un albarán puede no llevar precios ni importes, ni desglose de IVA ni total.
- Un abono es una factura con importes negativos (RN-16).
- Una oferta o tarifa puede no tener número.

Una factura sí lleva número, desglose, total impreso e importe en cada línea:
es lo que suma en el total comprado. Base y cuota se derivan de las filas del
desglose, como en el histórico.

Se comparten los objetos de valor ``Money``, ``Quantity`` y ``Percentage``, y
el precio va en ``UnitPrice``, con cuatro decimales (0,1234 €/m). Un
abono con cantidades negativas impresas se guarda con la cantidad en positivo
y el importe en negativo: ``Quantity`` es mayor que cero.
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.documents.extraction import MAX_TEXT_LENGTH, is_printed_text
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.domain.purchases.errors import InvalidPurchaseError
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId


class CostPriceKind(StrEnum):
    """Qué es un precio de coste (RF-CM-04): lo que se pagó o lo que se ofreció."""

    PAID = "paid"
    OFFER = "offer"


class PurchaseKind(StrEnum):
    """Clase de una compra (ADR-036, «Clases de compra»)."""

    INVOICE = "invoice"
    DELIVERY_NOTE = "delivery_note"
    OFFER = "offer"

    @property
    def counts_in_total(self) -> bool:
        """RN-16: solo las facturas suman; el albarán llega después en su factura."""
        return self is PurchaseKind.INVOICE

    @property
    def cost_price_kind(self) -> CostPriceKind:
        """RF-CM-04: factura y albarán son «pagado»; presupuesto o tarifa, «oferta»."""
        return CostPriceKind.OFFER if self is PurchaseKind.OFFER else CostPriceKind.PAID


@dataclass(frozen=True, slots=True, kw_only=True)
class PurchaseLine:
    """Línea de una compra tal como se imprimió.

    ``item_reference`` es la referencia del artículo del proveedor, si consta:
    con ella se pide el precio de coste exacto. Precio e importe pueden faltar
    (un albarán sin valorar) y ser negativos (un abono).
    """

    description: str
    item_reference: str | None
    quantity: Quantity | None
    unit: str | None
    unit_price: UnitPrice | None
    discount: Percentage | None
    amount: Money | None
    vat_rate: Percentage | None

    def __post_init__(self) -> None:
        _check_text(self.description, "El concepto")
        if self.item_reference is not None:
            _check_text(self.item_reference, "La referencia")
        if self.unit is not None:
            _check_text(self.unit, "La unidad")


@dataclass(frozen=True, slots=True)
class PurchaseVatRow:
    """Fila del desglose de IVA impresa. ``rate`` None: inversión del sujeto pasivo."""

    rate: Percentage | None
    base: Money
    tax: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class PurchaseDocument:
    """Documento de un proveedor confirmado por el usuario (RF-CM-01).

    ``withholding`` es la retención de IRPF impresa, si consta: se guarda,
    pero no resta del total comprado (ADR-036, «Decisiones de la fase 1», 4).
    """

    id: PurchaseDocumentId
    tenant_id: TenantId
    source_document_id: SourceDocumentId
    supplier_id: SupplierId
    kind: PurchaseKind
    number: str | None
    issue_date: date
    lines: tuple[PurchaseLine, ...]
    vat_breakdown: tuple[PurchaseVatRow, ...]
    withholding: Money | None
    printed_total: Money | None
    approved_at: datetime

    def __post_init__(self) -> None:
        if self.number is not None:
            _check_text(self.number, "El número")
        if not self.lines:
            raise InvalidPurchaseError("Una compra tiene líneas.")
        rates = [row.rate for row in self.vat_breakdown]
        if len(set(rates)) != len(rates):
            raise InvalidPurchaseError("El desglose de IVA no repite tipo.")
        if self.approved_at.tzinfo is None:
            raise InvalidPurchaseError("La confirmación debe llevar zona horaria.")
        if self.kind is PurchaseKind.INVOICE:
            self._check_invoice()
        # Que la suma del desglose quepa en Money se comprueba al crearla.
        _ = self.total_amount

    def _check_invoice(self) -> None:
        if self.number is None:
            raise InvalidPurchaseError("Una factura de compra tiene número.")
        if not self.vat_breakdown:
            raise InvalidPurchaseError("Una factura de compra tiene desglose de IVA.")
        if self.printed_total is None:
            raise InvalidPurchaseError("Una factura de compra tiene total.")
        if any(line.amount is None for line in self.lines):
            raise InvalidPurchaseError("Cada línea de una factura de compra tiene importe.")

    @property
    def base(self) -> Money:
        return sum_money(row.base for row in self.vat_breakdown)

    @property
    def tax(self) -> Money:
        return sum_money(row.tax for row in self.vat_breakdown)

    @property
    def total_amount(self) -> Money:
        """Base + cuota, como ``total_amount`` en las emitidas y el histórico."""
        return self.base + self.tax


def _check_text(text: str, what: str) -> None:
    # El criterio de la extracción: lo que se pudo confirmar cabe en la compra.
    if not is_printed_text(text):
        msg = (
            f"{what} no puede estar vacío ni tener espacios en los bordes, "
            f"y admite {MAX_TEXT_LENGTH} caracteres."
        )
        raise InvalidPurchaseError(msg)
