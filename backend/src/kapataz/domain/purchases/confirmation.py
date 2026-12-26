"""De una extracción confirmada a una compra (RF-CM-01, RN-14, ADR-036).

Es a las compras lo que ``historical_from`` al histórico: quien llama ya ha
comprobado que no quedan motivos que bloqueen (``SourceDocument.confirm``); si
aun así falta un dato, es un error.
"""

from datetime import datetime
from typing import Final

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.extraction import DocumentKind, ExtractedLine, Extraction
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.unit_price import line_amount
from kapataz.domain.purchases.errors import InvalidPurchaseError
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.model import (
    PurchaseDocument,
    PurchaseKind,
    PurchaseLine,
    PurchaseVatRow,
)

PURCHASE_KINDS: Final = {
    DocumentKind.SUPPLIER_INVOICE: PurchaseKind.INVOICE,
    DocumentKind.SUPPLIER_DELIVERY_NOTE: PurchaseKind.DELIVERY_NOTE,
    DocumentKind.SUPPLIER_OFFER: PurchaseKind.OFFER,
}


def purchase_from(
    extraction: Extraction,
    *,
    purchase_id: PurchaseDocumentId,
    tenant_id: TenantId,
    source_document_id: SourceDocumentId,
    supplier_id: SupplierId,
    approved_at: datetime,
) -> PurchaseDocument:
    kind = PURCHASE_KINDS.get(extraction.kind)
    if kind is None:
        # RN-14: una venta nunca se guarda como compra.
        raise InvalidPurchaseError("Un documento tuyo no es una compra.")
    return PurchaseDocument(
        id=purchase_id,
        tenant_id=tenant_id,
        source_document_id=source_document_id,
        supplier_id=supplier_id,
        kind=kind,
        number=extraction.number.value,
        issue_date=_required(extraction.issue_date.value, "la fecha"),
        lines=tuple(
            _line(line, with_amount=kind is PurchaseKind.INVOICE) for line in extraction.lines
        ),
        vat_breakdown=tuple(
            PurchaseVatRow(
                rate=row.rate.value,
                base=_required(row.base.value, "la base"),
                tax=_required(row.amount.value, "la cuota"),
            )
            for row in extraction.vat_breakdown
        ),
        withholding=extraction.withholding_amount.value,
        printed_total=extraction.total.value,
        approved_at=approved_at,
    )


def _line(line: ExtractedLine, *, with_amount: bool) -> PurchaseLine:
    quantity, price, discount = line.quantity.value, line.unit_price.value, line.discount.value
    amount = line.amount.value
    if with_amount and amount is None and quantity is not None and price is not None:
        # Sin importe impreso, el de una factura lo calcula el dominio (RN-02).
        amount = line_amount(quantity, price, discount)
    return PurchaseLine(
        description=_required(line.concept.value, "el concepto de una línea"),
        item_reference=None if line.item_reference is None else line.item_reference.value,
        quantity=quantity,
        unit=line.unit.value,
        unit_price=price,
        discount=discount,
        amount=amount,
        vat_rate=line.vat_rate.value,
    )


def _required[T](value: T | None, what: str) -> T:
    if value is None:
        msg = f"Falta {what}: no se puede guardar la compra."
        raise InvalidPurchaseError(msg)
    return value
