"""Repositorios de las compras y la unidad de trabajo que los tiene (ADR-036).

``UnitOfWork`` no los tiene a propósito (RN-15): un caso de uso de
presupuestos, facturas o precios recibe una unidad de trabajo sin compras, y
el contrato de import-linter comprueba que ni siquiera conoce sus tipos. Solo
quien pide una ``PurchaseUnitOfWork`` puede leerlas.
"""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.former_data import FormerDataRepository
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.ports.purchase_queries import PurchaseQueries
from kapataz.domain.billing.money import Money
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.model import PurchaseDocument, PurchaseKind
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId
from kapataz.domain.purchases.totals import PurchaseTotals


@dataclass(frozen=True, slots=True)
class PurchaseCursor:
    """Posición en el listado, de la más reciente a la más antigua: la última compra vista."""

    issue_date: date
    id: PurchaseDocumentId


@dataclass(frozen=True, slots=True, kw_only=True)
class PurchaseListItem:
    """Una compra en el listado (RF-CM-01): lo impreso, sin sus líneas."""

    id: PurchaseDocumentId
    source_document_id: SourceDocumentId
    supplier_id: SupplierId
    supplier_name: str = field(repr=False)
    kind: PurchaseKind
    number: str | None = field(repr=False)
    issue_date: date
    printed_total: Money | None

    @property
    def cursor(self) -> PurchaseCursor:
        return PurchaseCursor(self.issue_date, self.id)

    @property
    def is_credit_note(self) -> bool:
        """Abono del proveedor: una factura en negativo (RN-16)."""
        return (
            self.kind is PurchaseKind.INVOICE
            and self.printed_total is not None
            and self.printed_total < Money.zero()
        )


class SupplierRepository(Protocol):
    """Proveedores de la cuenta fijada. Se deduplican como los clientes (RF-CM-02)."""

    @property
    def former(self) -> FormerDataRepository[SupplierId]:
        """Lo que tenían antes de corregirlos o fusionarlos, como el de los clientes (S10-54)."""
        ...

    async def add(self, supplier: Supplier) -> None:
        """Lanza ``DuplicateSupplierTaxIdError`` si la cuenta ya tiene uno con ese NIF."""
        ...

    async def save(self, supplier: Supplier) -> Supplier:
        """Guarda la ficha editada y la devuelve con su ``lock_version`` nuevo.

        ``DataModifiedError`` si alguien lo guardó después de leer
        ``supplier.lock_version``; ``DuplicateSupplierTaxIdError``, como ``add``.
        """
        ...

    async def delete(self, supplier_id: SupplierId) -> None:
        """Lo borra. La base de datos rechaza el de un proveedor con compras."""
        ...

    async def get(self, supplier_id: SupplierId) -> Supplier | None: ...

    async def get_for_update(self, supplier_id: SupplierId) -> Supplier | None:
        """Bloqueado hasta el final: nadie le añade compras ni lo cambia mientras tanto."""
        ...

    async def lock_all(self) -> None:
        """Bloquea todos hasta el final, en el orden en que los bloquea una fusión."""
        ...

    async def get_by_tax_id(self, tax_id: SupplierTaxId) -> Supplier | None: ...

    async def find_similar_by_name(
        self, name: str, *, min_similarity: float, limit: int
    ) -> tuple[Supplier, ...]:
        """Los de nombre parecido, del más al menos, sin acentos ni mayúsculas."""
        ...

    async def search(
        self, text: str | None, *, tax_id: SupplierTaxId | None, limit: int
    ) -> tuple[Supplier, ...]:
        """Por orden alfabético, los que llevan ``text`` en el nombre o tienen ese NIF."""
        ...

    async def list_all(self, *, limit: int) -> tuple[Supplier, ...]:
        """Del más antiguo al más reciente, para el diccionario de seudónimos (RNF-17)."""
        ...


class PurchaseRepository(Protocol):
    """Compras confirmadas, de solo lectura (ADR-036): se guardan y se retiran enteras."""

    async def add(self, purchase: PurchaseDocument) -> None:
        """En la misma transacción que aprueba su documento, y después de guardarlo.

        La base de datos rechaza la compra de un documento sin aprobar o de otra clase.
        ``DataModifiedError`` si su proveedor se ha borrado o fusionado a la vez.
        """
        ...

    async def count_for_supplier(self, supplier_id: SupplierId) -> int:
        """Cuántas tiene, de cualquier clase."""
        ...

    async def move_to_supplier(self, source: SupplierId, target: SupplierId) -> None:
        """Pasa todas las de ``source`` a ``target``, al fusionarlos (RF-CM-02)."""
        ...

    async def get_for_document(self, document_id: SourceDocumentId) -> PurchaseDocument | None: ...

    async def page(
        self,
        *,
        supplier_id: SupplierId | None,
        kind: PurchaseKind | None,
        period: DateRange | None,
        after: PurchaseCursor | None,
        limit: int,
    ) -> tuple[PurchaseListItem, ...]:
        """De la más reciente a la más antigua (``issue_date``, ``id``), con esos filtros."""
        ...

    async def totals(
        self, *, supplier_id: SupplierId | None, period: DateRange | None
    ) -> PurchaseTotals:
        """Lo mismo que ``domain.purchases.totals.purchase_totals``.

        La base de datos suma el desglose de cada documento; el total, a partir de ahí.
        """
        ...

    async def delete_for_document(self, document_id: SourceDocumentId) -> None:
        """La retira al excluir su documento (RN-08), en la misma transacción."""
        ...


class PurchaseUnitOfWork(UnitOfWork, Protocol):
    @property
    def suppliers(self) -> SupplierRepository: ...

    @property
    def purchases(self) -> PurchaseRepository: ...

    @property
    def purchase_queries(self) -> PurchaseQueries: ...


class PurchaseUnitOfWorkFactory(Protocol):
    def __call__(self) -> AbstractAsyncContextManager[PurchaseUnitOfWork]: ...
