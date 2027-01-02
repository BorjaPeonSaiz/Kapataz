"""Esquemas de compras y proveedores (RF-CM-01). Los importes, como texto decimal (RN-01).

En su propio módulo, con su traducción: los esquemas de facturas y presupuestos
no conocen las compras (RN-15).
"""

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from kapataz.api.schemas.cursor import decode_cursor, encode_cursor
from kapataz.api.schemas.documents import MoneyText
from kapataz.application.ports.purchases import PurchaseCursor, PurchaseListItem
from kapataz.application.use_cases.purchases.list_purchases import PurchasePage
from kapataz.application.use_cases.purchases.manage_suppliers import SupplierDetail
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.customers.model import MAX_ADDRESS_LENGTH
from kapataz.domain.purchases.ids import PurchaseDocumentId
from kapataz.domain.purchases.supplier import Supplier
from kapataz.domain.purchases.totals import PurchaseTotals

PurchaseKindValue = Literal["invoice", "delivery_note", "offer"]
# PostgreSQL no admite el carácter nulo en un texto.
NO_NUL = r"^[^\x00]*$"
# Con espacios o guiones entre medias: se normaliza después.
_MAX_TAX_ID_INPUT = 30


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


class SupplierDetailOut(BaseModel):
    """La ficha de un proveedor (``docs/11`` §6.3)."""

    id: UUID
    name: str
    tax_id: str | None = Field(description="Puede ser extranjero (RF-CM-02).")
    address: str | None
    lock_version: int
    purchase_count: int = Field(
        ge=0, description="Sus compras, de cualquier clase. Solo se borra con 0."
    )


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SupplierUpdateIn(_Input):
    """La edición manda los tres datos: un campo que falta no borra nada por descuido."""

    name: str = Field(min_length=1, max_length=MAX_PARTY_NAME_LENGTH, pattern=NO_NUL)
    tax_id: str | None = Field(max_length=_MAX_TAX_ID_INPUT)
    address: str | None = Field(max_length=MAX_ADDRESS_LENGTH, pattern=NO_NUL)
    lock_version: int = Field(ge=0, description="El `lock_version` que se leyó.")


class SupplierMergeIn(_Input):
    absorbed_id: UUID = Field(description="El que desaparece: sus compras pasan al de la ruta.")
    lock_version: int = Field(ge=0, description="El `lock_version` leído del que se queda.")
    absorbed_lock_version: int = Field(
        ge=0, description="El `lock_version` leído del que desaparece."
    )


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


def supplier_detail_out(detail: SupplierDetail) -> SupplierDetailOut:
    supplier = detail.supplier
    return SupplierDetailOut(
        id=supplier.id,
        name=supplier.name,
        tax_id=None if supplier.tax_id is None else str(supplier.tax_id),
        address=supplier.address,
        lock_version=supplier.lock_version,
        purchase_count=detail.purchase_count,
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
    return encode_cursor(cursor.issue_date.isoformat(), str(cursor.id))


def cursor_in(text: str) -> PurchaseCursor:
    def build(parts: list[str]) -> PurchaseCursor:
        issue_date, purchase_id = parts
        return PurchaseCursor(date.fromisoformat(issue_date), PurchaseDocumentId(UUID(purchase_id)))

    return decode_cursor(text, build)
