"""Adaptador PostgreSQL de ``PurchaseQueries`` (ADR-036, RF-CM-03, RF-CM-04).

Aparte de ``billing_queries.py``: una consulta de compras nunca lee ventas, ni
al revés (RN-14). Solo lee; filtra por la cuenta fijada y RLS lo vuelve a hacer
(ADR-024). No comprueba que el documento siga aprobado: excluirlo borra su
compra en la misma transacción (RN-08) y los triggers de la 0030 no dejan que
exista sin él.

Índices (EXPLAIN en ``docs/02-arquitectura.md``):
``ix_purchase_documents_tenant_id_issue_date`` y ``…_supplier_id`` (0031) y
``ix_purchase_lines_tenant_id_item_reference`` (0028). El concepto y el nombre
del proveedor leen las filas de la cuenta: con RLS, PostgreSQL no puede usar un
índice de texto o de trigramas, porque ``@@`` y ``%`` no son *leakproof*.
"""

from typing import Any

from sqlalchemy import ColumnElement, String, and_, cast, func, or_, select

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.purchase_queries import (
    PurchaseLineMatch,
    PurchaseRef,
    PurchaseSummary,
    SupplierMatch,
)
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.model import PurchaseKind
from kapataz.infrastructure.persistence.bounded_queries import (
    REGCONFIG,
    BoundedQueries,
    bounded,
    description_vector,
)
from kapataz.infrastructure.persistence.like import LIKE_ESCAPE, escape_like
from kapataz.infrastructure.persistence.purchase_repository import COUNTED_KINDS, to_purchase_line
from kapataz.infrastructure.persistence.tables import (
    PurchaseDocumentRow,
    PurchaseLineRow,
    PurchaseVatRowRow,
    SupplierRow,
)

# Las líneas de un albarán sin valorar no pueden dar un precio (``net_unit_price``).
_IS_VALUED = or_(PurchaseLineRow.unit_price.is_not(None), PurchaseLineRow.amount.is_not(None))
_REF_COLUMNS = (
    PurchaseDocumentRow.id,
    PurchaseDocumentRow.source_document_id,
    PurchaseDocumentRow.kind,
    PurchaseDocumentRow.number,
    PurchaseDocumentRow.issue_date,
    PurchaseDocumentRow.supplier_id,
    SupplierRow.name.label("supplier_name"),
)
_ITS_SUPPLIER = and_(
    SupplierRow.tenant_id == PurchaseDocumentRow.tenant_id,
    SupplierRow.id == PurchaseDocumentRow.supplier_id,
)


class SqlPurchaseQueries(BoundedQueries):
    @bounded
    async def search_suppliers(self, text: str, *, limit: int) -> tuple[SupplierMatch, ...]:
        await self._set_name_similarity()
        key = func.customer_name_key(SupplierRow.name)
        wanted = func.customer_name_key(cast(text, String))
        pattern = func.concat("%", func.customer_name_key(cast(escape_like(text), String)), "%")
        rows = await self._run(
            select(SupplierRow.id, SupplierRow.name)
            .where(
                SupplierRow.tenant_id == self._scope.tenant_id,
                or_(key.like(pattern, escape=LIKE_ESCAPE), key.op("%")(wanted)),
            )
            .order_by(func.similarity(key, wanted).desc(), SupplierRow.name, SupplierRow.id)
            .limit(limit)
        )
        return tuple(SupplierMatch(id=SupplierId(row.id), name=row.name) for row in rows)

    @bounded
    async def counted_purchases(
        self, *, period: DateRange, supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseSummary, ...]:
        document, vat = PurchaseDocumentRow, PurchaseVatRowRow
        its_rows = and_(
            vat.tenant_id == document.tenant_id, vat.purchase_document_id == document.id
        )
        query = (
            select(
                *_REF_COLUMNS,
                select(func.sum(vat.base)).where(its_rows).scalar_subquery().label("base"),
                select(func.sum(vat.tax)).where(its_rows).scalar_subquery().label("tax"),
            )
            .join(SupplierRow, _ITS_SUPPLIER)
            .where(
                *self._of(supplier_id),
                document.kind.in_(COUNTED_KINDS),
                document.issue_date.between(period.start, period.end),
            )
            .order_by(document.issue_date.desc(), document.id.desc())
            .limit(limit)
        )
        return tuple(
            PurchaseSummary(
                ref=_ref(row),
                supplier_id=SupplierId(row.supplier_id),
                supplier_name=row.supplier_name,
                base=row.base,
                tax=row.tax,
            )
            for row in await self._run(query)
        )

    @bounded
    async def lines_by_reference(
        self, reference: str, *, supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseLineMatch, ...]:
        spellings = sorted({reference, reference.upper()})
        return await self._lines(
            PurchaseLineRow.item_reference.in_(spellings), supplier_id=supplier_id, limit=limit
        )

    @bounded
    async def lines_by_concept(
        self, concept: str, *, supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseLineMatch, ...]:
        query = func.plainto_tsquery(REGCONFIG, concept)
        return await self._lines(
            # Sin palabras con significado («de», «la»), no busca nada.
            and_(
                func.numnode(query) > 0,
                description_vector(PurchaseLineRow.description).op("@@")(query),
            ),
            supplier_id=supplier_id,
            limit=limit,
        )

    async def _lines(
        self, match: ColumnElement[bool], *, supplier_id: SupplierId | None, limit: int
    ) -> tuple[PurchaseLineMatch, ...]:
        document, line = PurchaseDocumentRow, PurchaseLineRow
        query = (
            select(line, *_REF_COLUMNS, document.approved_at)
            .join(
                document,
                and_(
                    document.tenant_id == line.tenant_id, document.id == line.purchase_document_id
                ),
            )
            .join(SupplierRow, _ITS_SUPPLIER)
            .where(
                line.tenant_id == self._scope.tenant_id, match, _IS_VALUED, *self._of(supplier_id)
            )
            .order_by(
                document.issue_date.desc(),
                document.approved_at.desc(),
                document.id.desc(),
                line.position.desc(),
            )
            .limit(limit)
        )
        return tuple(
            PurchaseLineMatch(
                ref=_ref(row),
                supplier_id=SupplierId(row.supplier_id),
                supplier_name=row.supplier_name,
                approved_at=row.approved_at,
                position=row.PurchaseLineRow.position,
                line=to_purchase_line(row.PurchaseLineRow),
            )
            for row in await self._run(query)
        )

    def _of(self, supplier_id: SupplierId | None) -> list[ColumnElement[bool]]:
        filters: list[ColumnElement[bool]] = [
            PurchaseDocumentRow.tenant_id == self._scope.tenant_id
        ]
        if supplier_id is not None:
            filters.append(PurchaseDocumentRow.supplier_id == supplier_id)
        return filters


def _ref(row: Any) -> PurchaseRef:  # noqa: ANN401 - fila de SQLAlchemy
    return PurchaseRef(
        purchase_id=PurchaseDocumentId(row.id),
        source_document_id=SourceDocumentId(row.source_document_id),
        kind=PurchaseKind(row.kind),
        number=row.number,
        issue_date=row.issue_date,
    )
