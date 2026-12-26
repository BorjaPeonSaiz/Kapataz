"""Total comprado: solo facturas de compra, con los abonos restando (RN-16, ADR-036).

Los albaranes no suman porque la misma compra llega después en su factura; los
presupuestos y tarifas, porque no son compras. La retención de IRPF no resta:
es base más cuota, como ``total_amount`` en las emitidas (ADR-036, «Decisiones
de la fase 1», 4). Cada total lleva los documentos que lo forman, para citarlos
(RF-CM-03).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.purchases.ids import PurchaseDocumentId
from kapataz.domain.purchases.model import PurchaseKind


class CountedPurchase(Protocol):
    """Lo que hace falta de una compra para sumarla: la compra entera o su resumen."""

    @property
    def id(self) -> PurchaseDocumentId: ...

    @property
    def kind(self) -> PurchaseKind: ...

    @property
    def base(self) -> Money: ...

    @property
    def tax(self) -> Money: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class PurchaseTotals:
    """Base, cuota y total de las facturas de compra que se sumaron, y cuáles fueron."""

    base: Money
    tax: Money
    documents: tuple[PurchaseDocumentId, ...]

    @property
    def total(self) -> Money:
        return self.base + self.tax


def purchase_totals(documents: Iterable[CountedPurchase]) -> PurchaseTotals:
    """El total comprado de ``documents``, que quien llama ya ha filtrado por periodo.

    Agrupar por proveedor o por mes es llamarla con cada grupo.
    """
    invoices = [document for document in documents if document.kind.counts_in_total]
    return PurchaseTotals(
        base=sum_money(document.base for document in invoices),
        tax=sum_money(document.tax for document in invoices),
        documents=tuple(document.id for document in invoices),
    )
