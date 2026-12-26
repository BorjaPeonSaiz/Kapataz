"""Esquemas de compras y proveedores (RF-CM-01). Los importes, como texto decimal (RN-01).

En su propio módulo, con su traducción: los esquemas de facturas y presupuestos
no conocen las compras (RN-15).
"""

import base64
import binascii
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from kapataz.api.schemas.cursor import InvalidCursorError
from kapataz.api.schemas.documents import MoneyText
from kapataz.application.ports.purchases import PurchaseCursor, PurchaseListItem
from kapataz.application.use_cases.purchases.list_purchases import PurchasePage
from kapataz.domain.purchases.ids import PurchaseDocumentId
from kapataz.domain.purchases.supplier import Supplier
from kapataz.domain.purchases.totals import PurchaseTotals

PurchaseKindValue = Literal["invoice", "delivery_note", "offer"]

_CURSOR_SEPARATOR = "|"


class PurchaseSupplierOut(BaseModel):
    id: UUID
    name: str


class PurchaseSummaryOut(BaseModel):
    id: UUID
    document_id: UUID = Field(description="Su documento, con el original (`/api/documents/{id}`).")
    kind: PurchaseKindValue
    supplier: PurchaseSupplierOut
    number: str | None
    issue_date: date
    printed_total: MoneyText | None = Field(
        description="Total impreso; un albarán sin valorar no lo trae."
    )
    is_credit_note: bool = Field(
        description="Abono: factura en negativo, que resta del total (RN-16)."
    )


class PurchaseTotalsOut(BaseModel):
    """Lo comprado en el periodo: solo facturas, con los abonos restando (RN-16)."""

    base: MoneyText
    tax: MoneyText
    total: MoneyText = Field(description="Base más cuota; la retención de IRPF no resta.")
    invoice_count: int = Field(ge=0)


class PurchasePageOut(BaseModel):
    items: list[PurchaseSummaryOut]
    next_cursor: str | None = Field(description="`null` en la última página.")
    totals: PurchaseTotalsOut | None = Field(
        description=(
            "Del proveedor y el periodo pedidos, sea cual sea la clase. `null` en las páginas "
            "siguientes: no cambia."
        )
    )


class SupplierSummaryOut(BaseModel):
    id: UUID
    name: str
    tax_id: str | None = Field(description="Distingue a dos proveedores con el mismo nombre.")


class SupplierListOut(BaseModel):
    items: list[SupplierSummaryOut]


def purchase_page_out(page: PurchasePage) -> PurchasePageOut:
    return PurchasePageOut(
        items=[_summary_out(item) for item in page.items],
        next_cursor=None if page.next_cursor is None else cursor_text(page.next_cursor),
        totals=None if page.totals is None else _totals_out(page.totals),
    )


def supplier_summary_out(supplier: Supplier) -> SupplierSummaryOut:
    return SupplierSummaryOut(
        id=supplier.id,
        name=supplier.name,
        tax_id=None if supplier.tax_id is None else str(supplier.tax_id),
    )


def _summary_out(item: PurchaseListItem) -> PurchaseSummaryOut:
    return PurchaseSummaryOut(
        id=item.id,
        document_id=item.source_document_id,
        kind=item.kind.value,
        supplier=PurchaseSupplierOut(id=item.supplier_id, name=item.supplier_name),
        number=item.number,
        issue_date=item.issue_date,
        printed_total=None if item.printed_total is None else str(item.printed_total.amount),
        is_credit_note=item.is_credit_note,
    )


def _totals_out(totals: PurchaseTotals) -> PurchaseTotalsOut:
    return PurchaseTotalsOut(
        base=str(totals.base.amount),
        tax=str(totals.tax.amount),
        total=str(totals.total.amount),
        invoice_count=len(totals.documents),
    )


def cursor_text(cursor: PurchaseCursor) -> str:
    raw = f"{cursor.issue_date.isoformat()}{_CURSOR_SEPARATOR}{cursor.id}"
    return base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii").rstrip("=")


def cursor_in(text: str) -> PurchaseCursor:
    try:
        padded = text + "=" * (-len(text) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
        issue_date, purchase_id = raw.split(_CURSOR_SEPARATOR)
        return PurchaseCursor(date.fromisoformat(issue_date), PurchaseDocumentId(UUID(purchase_id)))
    except (ValueError, UnicodeError, binascii.Error) as error:
        raise InvalidCursorError("El cursor no es válido.") from error
