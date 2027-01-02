"""Repositorios de proveedores y compras (ADR-036, RF-CM-01, RF-CM-02).

En su propio módulo, aparte de los de ventas (RN-14). Filtran por la cuenta
fijada (``TenantScope``) y RLS lo vuelve a hacer. Que una compra sea de solo
lectura y nazca de un documento aprobado de su clase lo comprueban además los
triggers de las migraciones 0028 y 0030.
"""

from dataclasses import replace
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    ColumnElement,
    String,
    and_,
    cast,
    delete,
    func,
    or_,
    select,
    text,
    tuple_,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.purchases import PurchaseCursor, PurchaseListItem
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import sum_money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.errors import DataModifiedError
from kapataz.domain.purchases.errors import DuplicateSupplierTaxIdError
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.model import (
    PurchaseDocument,
    PurchaseKind,
    PurchaseLine,
    PurchaseVatRow,
)
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId
from kapataz.domain.purchases.totals import PurchaseTotals
from kapataz.infrastructure.persistence.former_data_repository import SqlFormerDataRepository
from kapataz.infrastructure.persistence.like import LIKE_ESCAPE, escape_like
from kapataz.infrastructure.persistence.tables import (
    FormerPartyDataRow,
    PurchaseDocumentRow,
    PurchaseLineRow,
    PurchaseVatRowRow,
    SupplierRow,
)
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

_TAX_ID_CONSTRAINT = "uq_suppliers_tenant_id_tax_id"
_SUPPLIER_FK = "fk_purchase_documents_supplier"
# Las clases que suman en el total comprado (RN-16).
COUNTED_KINDS = tuple(kind.value for kind in PurchaseKind if kind.counts_in_total)


class SqlSupplierRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope
        self.former = SqlFormerDataRepository[SupplierId](
            session, scope, FormerPartyDataRow.supplier_id
        )

    async def add(self, supplier: Supplier) -> None:
        self._scope.check(supplier.tenant_id)
        self._session.add(
            SupplierRow(
                id=supplier.id,
                tenant_id=supplier.tenant_id,
                created_at=supplier.created_at,
                lock_version=supplier.lock_version,
                **_editable_supplier_values(supplier),
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as error:
            _raise_duplicate_tax_id(error)
            raise

    async def save(self, supplier: Supplier) -> Supplier:
        self._scope.check(supplier.tenant_id)
        try:
            lock_version = await self._session.scalar(
                update(SupplierRow)
                .where(
                    SupplierRow.tenant_id == self._scope.tenant_id,
                    SupplierRow.id == supplier.id,
                    SupplierRow.lock_version == supplier.lock_version,
                )
                .values(
                    lock_version=SupplierRow.lock_version + 1,
                    **_editable_supplier_values(supplier),
                )
                .returning(SupplierRow.lock_version)
                .execution_options(synchronize_session=False)
            )
        except IntegrityError as error:
            _raise_duplicate_tax_id(error)
            raise
        if lock_version is None:
            raise DataModifiedError("El proveedor ha cambiado desde que se leyó.")
        return replace(supplier, lock_version=lock_version)

    async def delete(self, supplier_id: SupplierId) -> None:
        await self._session.execute(
            delete(SupplierRow)
            .where(SupplierRow.tenant_id == self._scope.tenant_id, SupplierRow.id == supplier_id)
            .execution_options(synchronize_session=False)
        )

    async def get(self, supplier_id: SupplierId) -> Supplier | None:
        row = await self._session.scalar(
            select(SupplierRow).where(
                SupplierRow.tenant_id == self._scope.tenant_id, SupplierRow.id == supplier_id
            )
        )
        return None if row is None else _to_supplier(row)

    async def get_for_update(self, supplier_id: SupplierId) -> Supplier | None:
        row = await self._session.scalar(
            select(SupplierRow)
            .where(SupplierRow.tenant_id == self._scope.tenant_id, SupplierRow.id == supplier_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return None if row is None else _to_supplier(row)

    async def lock_all(self) -> None:
        await self._session.execute(
            select(SupplierRow.id)
            .where(SupplierRow.tenant_id == self._scope.tenant_id)
            .order_by(SupplierRow.id)
            .with_for_update()
        )

    async def get_by_tax_id(self, tax_id: SupplierTaxId) -> Supplier | None:
        # uq_suppliers_tenant_id_tax_id hace de índice.
        row = await self._session.scalar(
            select(SupplierRow).where(
                SupplierRow.tenant_id == self._scope.tenant_id, SupplierRow.tax_id == tax_id.value
            )
        )
        return None if row is None else _to_supplier(row)

    async def find_similar_by_name(
        self, name: str, *, min_similarity: float, limit: int
    ) -> tuple[Supplier, ...]:
        if not 0 < min_similarity <= 1 or limit < 1:
            msg = "La similitud mínima va de 0 a 1 y se pide al menos un candidato."
            raise ValueError(msg)
        # Como en los clientes: el operador % usa ix_suppliers_name_trgm con el
        # umbral de la transacción.
        await self._session.execute(
            text("SELECT set_config('pg_trgm.similarity_threshold', :threshold, true)"),
            {"threshold": str(min_similarity)},
        )
        key = func.customer_name_key(SupplierRow.name)
        wanted = func.customer_name_key(cast(name, String))
        rows = await self._session.scalars(
            select(SupplierRow)
            .where(SupplierRow.tenant_id == self._scope.tenant_id, key.op("%")(wanted))
            .order_by(func.similarity(key, wanted).desc(), SupplierRow.created_at, SupplierRow.id)
            .limit(limit)
        )
        return tuple(_to_supplier(row) for row in rows)

    async def search(
        self, text: str | None, *, tax_id: SupplierTaxId | None, limit: int
    ) -> tuple[Supplier, ...]:
        if limit < 1:
            msg = "Se pide al menos un proveedor."
            raise ValueError(msg)
        key = func.customer_name_key(SupplierRow.name)
        query = select(SupplierRow).where(SupplierRow.tenant_id == self._scope.tenant_id)
        if text:
            # Como en los clientes: ix_suppliers_name_trgm.
            pattern = func.concat("%", func.customer_name_key(cast(escape_like(text), String)), "%")
            wanted: ColumnElement[bool] = key.like(pattern, escape=LIKE_ESCAPE)
            if tax_id is not None:
                wanted = or_(wanted, SupplierRow.tax_id == tax_id.value)
            query = query.where(wanted)
        rows = await self._session.scalars(query.order_by(key, SupplierRow.id).limit(limit))
        return tuple(_to_supplier(row) for row in rows)

    async def list_all(self, *, limit: int) -> tuple[Supplier, ...]:
        if limit < 1:
            msg = "Se pide al menos un proveedor."
            raise ValueError(msg)
        rows = await self._session.scalars(
            select(SupplierRow)
            .where(SupplierRow.tenant_id == self._scope.tenant_id)
            .order_by(SupplierRow.created_at, SupplierRow.id)
            .limit(limit)
        )
        return tuple(_to_supplier(row) for row in rows)


class SqlPurchaseRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def add(self, purchase: PurchaseDocument) -> None:
        self._scope.check(purchase.tenant_id)
        self._session.add(
            PurchaseDocumentRow(
                id=purchase.id,
                tenant_id=purchase.tenant_id,
                source_document_id=purchase.source_document_id,
                supplier_id=purchase.supplier_id,
                kind=purchase.kind.value,
                number=purchase.number,
                issue_date=purchase.issue_date,
                withholding_amount=purchase.withholding,
                printed_total=purchase.printed_total,
                line_count=len(purchase.lines),
                vat_row_count=len(purchase.vat_breakdown),
                approved_at=purchase.approved_at,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as error:
            if _SUPPLIER_FK in str(error.orig):
                # Se ha borrado o fusionado después de leerlo.
                raise DataModifiedError("El proveedor ha cambiado desde que se leyó.") from None
            raise
        self._session.add_all(
            PurchaseLineRow(
                id=uuid4(),
                tenant_id=purchase.tenant_id,
                purchase_document_id=purchase.id,
                position=position,
                description=line.description,
                item_reference=line.item_reference,
                quantity=None if line.quantity is None else line.quantity.value,
                unit=line.unit,
                unit_price=line.unit_price,
                discount=None if line.discount is None else line.discount.value,
                amount=line.amount,
                vat_rate=None if line.vat_rate is None else line.vat_rate.value,
            )
            for position, line in enumerate(purchase.lines)
        )
        self._session.add_all(
            PurchaseVatRowRow(
                id=uuid4(),
                tenant_id=purchase.tenant_id,
                purchase_document_id=purchase.id,
                position=position,
                rate=None if row.rate is None else row.rate.value,
                base=row.base,
                tax=row.tax,
            )
            for position, row in enumerate(purchase.vat_breakdown)
        )
        await self._session.flush()

    async def count_for_supplier(self, supplier_id: SupplierId) -> int:
        # ix_purchase_documents_tenant_id_supplier_id.
        found = await self._session.scalar(
            select(func.count())
            .select_from(PurchaseDocumentRow)
            .where(*self._filters(supplier_id, None))
        )
        return found or 0

    async def move_to_supplier(self, source: SupplierId, target: SupplierId) -> None:
        await self._session.execute(
            update(PurchaseDocumentRow)
            .where(*self._filters(source, None))
            .values(supplier_id=target)
            .execution_options(synchronize_session=False)
        )

    async def get_for_document(self, document_id: SourceDocumentId) -> PurchaseDocument | None:
        tenant_id = self._scope.tenant_id
        row = await self._session.scalar(
            select(PurchaseDocumentRow)
            .where(
                PurchaseDocumentRow.tenant_id == tenant_id,
                PurchaseDocumentRow.source_document_id == document_id,
            )
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        lines = await self._session.scalars(
            select(PurchaseLineRow)
            .where(
                PurchaseLineRow.tenant_id == tenant_id,
                PurchaseLineRow.purchase_document_id == row.id,
            )
            .order_by(PurchaseLineRow.position)
        )
        vat_rows = await self._session.scalars(
            select(PurchaseVatRowRow)
            .where(
                PurchaseVatRowRow.tenant_id == tenant_id,
                PurchaseVatRowRow.purchase_document_id == row.id,
            )
            .order_by(PurchaseVatRowRow.position)
        )
        return _to_purchase(row, list(lines), list(vat_rows))

    async def page(
        self,
        *,
        supplier_id: SupplierId | None,
        kind: PurchaseKind | None,
        period: DateRange | None,
        after: PurchaseCursor | None,
        limit: int,
    ) -> tuple[PurchaseListItem, ...]:
        row = PurchaseDocumentRow
        query = (
            select(
                row.id,
                row.source_document_id,
                row.supplier_id,
                SupplierRow.name,
                row.kind,
                row.number,
                row.issue_date,
                row.printed_total,
            )
            .join(
                SupplierRow,
                and_(SupplierRow.tenant_id == row.tenant_id, SupplierRow.id == row.supplier_id),
            )
            .where(*self._filters(supplier_id, period))
        )
        if kind is not None:
            query = query.where(row.kind == kind.value)
        if after is not None:
            query = query.where(tuple_(row.issue_date, row.id) < tuple_(after.issue_date, after.id))
        # Los índices ix_purchase_documents_* de la migración 0031, hacia atrás.
        rows = await self._session.execute(
            query.order_by(row.issue_date.desc(), row.id.desc()).limit(limit)
        )
        return tuple(
            PurchaseListItem(
                id=PurchaseDocumentId(id_),
                source_document_id=SourceDocumentId(document_id),
                supplier_id=SupplierId(supplier),
                supplier_name=name,
                kind=PurchaseKind(kind_),
                number=number,
                issue_date=issue_date,
                printed_total=printed_total,
            )
            for id_, document_id, supplier, name, kind_, number, issue_date, printed_total in rows
        )

    async def totals(
        self, *, supplier_id: SupplierId | None, period: DateRange | None
    ) -> PurchaseTotals:
        row, vat = PurchaseDocumentRow, PurchaseVatRowRow
        # Por documento: así cada uno sale una vez, con su desglose sumado.
        rows = await self._session.execute(
            select(
                row.id,
                func.sum(vat.base),
                func.sum(vat.tax),
            )
            .join(vat, and_(vat.tenant_id == row.tenant_id, vat.purchase_document_id == row.id))
            .where(*self._filters(supplier_id, period), row.kind.in_(COUNTED_KINDS))
            .group_by(row.id, row.issue_date)
            .order_by(row.issue_date, row.id)
        )
        found = rows.all()
        return PurchaseTotals(
            base=sum_money(base for _, base, _ in found),
            tax=sum_money(tax for _, _, tax in found),
            documents=tuple(PurchaseDocumentId(id_) for id_, _, _ in found),
        )

    def _filters(
        self, supplier_id: SupplierId | None, period: DateRange | None
    ) -> list[ColumnElement[bool]]:
        row = PurchaseDocumentRow
        filters: list[ColumnElement[bool]] = [row.tenant_id == self._scope.tenant_id]
        if supplier_id is not None:
            filters.append(row.supplier_id == supplier_id)
        if period is not None:
            filters.append(row.issue_date.between(period.start, period.end))
        return filters

    async def delete_for_document(self, document_id: SourceDocumentId) -> None:
        # Las líneas y el desglose se van en cascada: solo así se borran.
        await self._session.execute(
            delete(PurchaseDocumentRow).where(
                PurchaseDocumentRow.tenant_id == self._scope.tenant_id,
                PurchaseDocumentRow.source_document_id == document_id,
            )
        )


def _editable_supplier_values(supplier: Supplier) -> dict[str, Any]:
    """Las columnas de la ficha, las mismas al crearla y al editarla."""
    tax_id = supplier.tax_id
    return {
        "name": supplier.name,
        "tax_id": None if tax_id is None else tax_id.value,
        "tax_id_type": None if tax_id is None else tax_id.type.value,
        "tax_id_country": None if tax_id is None else tax_id.country,
        "address": supplier.address,
    }


def _raise_duplicate_tax_id(error: IntegrityError) -> None:
    if _TAX_ID_CONSTRAINT in str(error.orig):
        raise DuplicateSupplierTaxIdError("Ya hay un proveedor con ese NIF.") from None


def _to_supplier(row: SupplierRow) -> Supplier:
    return Supplier(
        id=SupplierId(row.id),
        tenant_id=TenantId(row.tenant_id),
        name=row.name,
        tax_id=None if row.tax_id is None else SupplierTaxId(row.tax_id),
        address=row.address,
        created_at=row.created_at,
        lock_version=row.lock_version,
    )


def to_purchase_line(line: PurchaseLineRow) -> PurchaseLine:
    return PurchaseLine(
        description=line.description,
        item_reference=line.item_reference,
        quantity=None if line.quantity is None else Quantity(line.quantity),
        unit=line.unit,
        unit_price=line.unit_price,
        discount=None if line.discount is None else Percentage(line.discount),
        amount=line.amount,
        vat_rate=None if line.vat_rate is None else Percentage(line.vat_rate),
    )


def _to_purchase(
    row: PurchaseDocumentRow, lines: list[PurchaseLineRow], vat_rows: list[PurchaseVatRowRow]
) -> PurchaseDocument:
    return PurchaseDocument(
        id=PurchaseDocumentId(row.id),
        tenant_id=TenantId(row.tenant_id),
        source_document_id=SourceDocumentId(row.source_document_id),
        supplier_id=SupplierId(row.supplier_id),
        kind=PurchaseKind(row.kind),
        number=row.number,
        issue_date=row.issue_date,
        lines=tuple(to_purchase_line(line) for line in lines),
        vat_breakdown=tuple(
            PurchaseVatRow(
                rate=None if vat.rate is None else Percentage(vat.rate), base=vat.base, tax=vat.tax
            )
            for vat in vat_rows
        ),
        withholding=row.withholding_amount,
        printed_total=row.printed_total,
        approved_at=row.approved_at,
    )
