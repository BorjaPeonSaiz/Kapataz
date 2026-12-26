"""Repositorios de las compras y la unidad de trabajo que los tiene (ADR-036).

``UnitOfWork`` no los tiene a propósito (RN-15): un caso de uso de
presupuestos, facturas o precios recibe una unidad de trabajo sin compras, y
el contrato de import-linter comprueba que ni siquiera conoce sus tipos. Solo
quien pide una ``PurchaseUnitOfWork`` puede leerlas.
"""

from contextlib import AbstractAsyncContextManager
from typing import Protocol

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.model import PurchaseDocument
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId


class SupplierRepository(Protocol):
    """Proveedores de la cuenta fijada. Se deduplican como los clientes (RF-CM-02)."""

    async def add(self, supplier: Supplier) -> None:
        """Lanza ``DuplicateSupplierTaxIdError`` si la cuenta ya tiene uno con ese NIF."""
        ...

    async def get(self, supplier_id: SupplierId) -> Supplier | None: ...

    async def get_by_tax_id(self, tax_id: SupplierTaxId) -> Supplier | None: ...

    async def find_similar_by_name(
        self, name: str, *, min_similarity: float, limit: int
    ) -> tuple[Supplier, ...]:
        """Los de nombre parecido, del más al menos, sin acentos ni mayúsculas."""
        ...

    async def list_all(self, *, limit: int) -> tuple[Supplier, ...]:
        """Del más antiguo al más reciente, para el diccionario de seudónimos (RNF-17)."""
        ...


class PurchaseRepository(Protocol):
    """Compras confirmadas, de solo lectura (ADR-036): se guardan y se retiran enteras."""

    async def add(self, purchase: PurchaseDocument) -> None:
        """En la misma transacción que aprueba su documento, y después de guardarlo.

        La base de datos rechaza la compra de un documento sin aprobar o de otra clase.
        """
        ...

    async def get_for_document(self, document_id: SourceDocumentId) -> PurchaseDocument | None: ...

    async def delete_for_document(self, document_id: SourceDocumentId) -> None:
        """La retira al excluir su documento (RN-08), en la misma transacción."""
        ...


class PurchaseUnitOfWork(UnitOfWork, Protocol):
    @property
    def suppliers(self) -> SupplierRepository: ...

    @property
    def purchases(self) -> PurchaseRepository: ...


class PurchaseUnitOfWorkFactory(Protocol):
    def __call__(self) -> AbstractAsyncContextManager[PurchaseUnitOfWork]: ...
