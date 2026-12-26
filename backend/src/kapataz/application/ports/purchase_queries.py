"""PurchaseQueries: lo que preguntan las herramientas del agente sobre las compras (ADR-036).

Aparte de ``BillingQueries``, que es de las ventas (RN-14), y solo en
``PurchaseUnitOfWork`` (RN-15). Como en ella: solo de la cuenta fijada, hechos
sin reglas (qué suma y qué es un precio de coste lo decide
``domain.purchases``), sin datos de la cuenta en ``repr`` y acotadas en filas y
en tiempo (``BillingQueryTimeoutError``).
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

from kapataz.application.ports.billing_queries import DateRange
from kapataz.domain.billing.money import Money
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.purchases.cost_price import CostPrice, cost_price_of
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.model import PurchaseKind, PurchaseLine
from kapataz.domain.purchases.totals import purchase_totals


@dataclass(frozen=True, slots=True, kw_only=True)
class SupplierMatch:
    """Un proveedor cuyo nombre contiene el texto buscado o se le parece."""

    id: SupplierId
    name: str = field(repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class PurchaseRef:
    """La compra que se cita (RF-CM-03): se abre por su documento original.

    ``number`` es el impreso, texto del PDF; una oferta puede no tenerlo.
    """

    purchase_id: PurchaseDocumentId
    source_document_id: SourceDocumentId
    kind: PurchaseKind
    number: str | None = field(repr=False)
    issue_date: date


@dataclass(frozen=True, slots=True, kw_only=True)
class PurchaseSummary:
    """Una compra con la suma de su desglose, para sumarla (``CountedPurchase``)."""

    ref: PurchaseRef
    supplier_id: SupplierId
    supplier_name: str = field(repr=False)
    base: Money
    tax: Money

    @property
    def id(self) -> PurchaseDocumentId:
        return self.ref.purchase_id

    @property
    def kind(self) -> PurchaseKind:
        return self.ref.kind

    @property
    def total(self) -> Money:
        """Base más cuota, con la misma regla que el total comprado (RN-16)."""
        return purchase_totals((self,)).total

    @property
    def is_credit_note(self) -> bool:
        """Un abono del proveedor: resta en el total comprado (RN-16)."""
        return self.total.is_negative()


@dataclass(frozen=True, slots=True, kw_only=True)
class PurchaseLineMatch:
    """Una línea de compra del concepto pedido, con su documento y su proveedor."""

    ref: PurchaseRef
    supplier_id: SupplierId
    supplier_name: str = field(repr=False)
    approved_at: datetime
    position: int
    line: PurchaseLine = field(repr=False)

    @property
    def cost_price(self) -> CostPrice | None:
        """Su precio de coste con la regla del dominio, o None si no lo trae o resta."""
        return cost_price_of(
            self.line,
            supplier_id=self.supplier_id,
            kind=self.ref.kind,
            issue_date=self.ref.issue_date,
            approved_at=self.approved_at,
            purchase_document_id=self.ref.purchase_id,
            line_position=self.position,
        )


class PurchaseQueries(Protocol):
    """Consultas de lectura de las compras de la cuenta fijada en la unidad de trabajo."""

    async def search_suppliers(self, text: str, *, limit: int) -> tuple[SupplierMatch, ...]:
        """Como ``BillingQueries.search_customers``: contienen ``text`` o se le parecen."""
        ...

    async def counted_purchases(
        self, *, period: DateRange, supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseSummary, ...]:
        """Las compras del periodo que suman en el total comprado (RN-16).

        De la más reciente a la más antigua, como mucho ``limit``. Quien suma
        pide una más de las que admite, como en ``invoiced_documents``.
        """
        ...

    async def lines_by_reference(
        self, reference: str, *, supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseLineMatch, ...]:
        """Las líneas con esa referencia de artículo exacta, tal cual o en mayúsculas.

        Solo las que traen un precio o un importe: las de un albarán sin valorar
        no pueden dar un precio de coste y ocuparían el sitio de las que sí.
        De la más reciente a la más antigua, como mucho ``limit``.
        """
        ...

    async def lines_by_concept(
        self, concept: str, *, supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseLineMatch, ...]:
        """Las líneas cuyo concepto tiene todas las palabras de ``concept``.

        Solo las que traen un precio o un importe, como ``lines_by_reference``.
        La misma búsqueda y el mismo orden que ``BillingQueries.price_samples``.
        """
        ...
