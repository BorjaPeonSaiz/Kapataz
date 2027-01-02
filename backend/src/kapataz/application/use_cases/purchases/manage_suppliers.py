"""Ficha de un proveedor: verla, corregirla, fusionarla y borrarla (RF-CM-02, ``docs/11`` §6.3).

Las compras no cambian: llevan lo impreso en su documento, y solo se mueven de
proveedor al fusionar (ADR-036). No se reindexa nada, porque no entran en la
búsqueda de trabajos parecidos (RN-14). Lo que deja de estar en la ficha al
corregirla o fusionarla se guarda para seguir ocultándolo a Claude (S10-54).

Fusionar y borrar no se deshacen. Por eso bloquean las fichas antes de mirar
sus compras: una que se esté aprobando a la vez espera o se cuenta, pero no se
queda sin proveedor. Y exigen el ``lock_version`` que vio el usuario, para no
perder datos que no ha visto.
"""

from dataclasses import dataclass, replace

from kapataz.application.ports.purchases import PurchaseUnitOfWork, PurchaseUnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import (
    SupplierNotFoundError,
    require_active_subscription,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.former_data import replaced_data
from kapataz.domain.purchases.errors import SupplierWithPurchasesError
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId


class AbsorbedSupplierNotFoundError(SupplierNotFoundError):
    """Falta el que desaparece en la fusión, que no es el recurso de la ruta."""


@dataclass(frozen=True, slots=True)
class SupplierDetail:
    """Un proveedor y cuántas compras tiene, de cualquier clase."""

    supplier: Supplier
    purchase_count: int


class GetSupplier:
    def __init__(self, uow_factory: PurchaseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, supplier_id: SupplierId) -> SupplierDetail:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            supplier = await uow.suppliers.get(supplier_id)
            if supplier is None:
                raise SupplierNotFoundError("El proveedor no existe.")
            return await _detail(uow, supplier)


class UpdateSupplier:
    def __init__(
        self, uow_factory: PurchaseUnitOfWorkFactory, subscriptions: SubscriptionPort
    ) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(
        self,
        tenant_id: TenantId,
        supplier_id: SupplierId,
        *,
        name: str,
        tax_id: SupplierTaxId | None,
        address: str | None,
        lock_version: int,
    ) -> SupplierDetail:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.suppliers.get(supplier_id)
            if current is None:
                raise SupplierNotFoundError("El proveedor no existe.")
            current.ensure_lock_version(lock_version)
            saved = await uow.suppliers.save(
                replace(current, name=name, tax_id=tax_id, address=address)
            )
            await uow.suppliers.former.remember(saved.id, replaced_data(current, saved))
            detail = await _detail(uow, saved)
            await uow.commit()
        return detail


class MergeSuppliers:
    """Pasa las compras de ``absorbed_id`` a ``supplier_id`` y borra el primero."""

    def __init__(
        self, uow_factory: PurchaseUnitOfWorkFactory, subscriptions: SubscriptionPort
    ) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(
        self,
        tenant_id: TenantId,
        supplier_id: SupplierId,
        absorbed_id: SupplierId,
        *,
        lock_version: int,
        absorbed_lock_version: int,
    ) -> SupplierDetail:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            # Siempre en el mismo orden: fusionar A en B y B en A a la vez no se bloquea.
            found = {
                wanted: await uow.suppliers.get_for_update(wanted)
                for wanted in sorted({supplier_id, absorbed_id})
            }
            kept, absorbed = found[supplier_id], found[absorbed_id]
            if kept is None:
                raise SupplierNotFoundError("El proveedor no existe.")
            if absorbed is None:
                raise AbsorbedSupplierNotFoundError("El proveedor que se fusiona no existe.")
            merged = kept.absorb(absorbed)
            kept.ensure_lock_version(lock_version)
            absorbed.ensure_lock_version(absorbed_lock_version)
            await uow.purchases.move_to_supplier(absorbed.id, kept.id)
            # Los anteriores del que desaparece se irían con él.
            earlier = await uow.suppliers.former.of(absorbed.id)
            await uow.suppliers.former.remember(
                kept.id, replaced_data(absorbed, merged, earlier=earlier)
            )
            # Antes de guardar el que queda, que puede tomar su NIF: es único en la cuenta.
            await uow.suppliers.delete(absorbed.id)
            detail = await _detail(uow, await uow.suppliers.save(merged))
            await uow.commit()
        return detail


class DeleteSupplier:
    """Solo sin compras: con ellas se fusiona o se corrige."""

    def __init__(
        self, uow_factory: PurchaseUnitOfWorkFactory, subscriptions: SubscriptionPort
    ) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(
        self, tenant_id: TenantId, supplier_id: SupplierId, *, lock_version: int
    ) -> None:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.suppliers.get_for_update(supplier_id)
            if current is None:
                raise SupplierNotFoundError("El proveedor no existe.")
            current.ensure_lock_version(lock_version)
            if await uow.purchases.count_for_supplier(supplier_id):
                raise SupplierWithPurchasesError("El proveedor tiene compras.")
            await uow.suppliers.delete(supplier_id)
            await uow.commit()


async def _detail(uow: PurchaseUnitOfWork, supplier: Supplier) -> SupplierDetail:
    return SupplierDetail(supplier, await uow.purchases.count_for_supplier(supplier.id))
