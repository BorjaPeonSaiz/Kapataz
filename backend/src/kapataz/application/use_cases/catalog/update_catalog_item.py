"""Editar un concepto del catálogo (§9.2). Los presupuestos que lo citan no cambian."""

from dataclasses import replace

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.catalog.common import (
    CatalogItemInput,
    own_item,
    require_unique_concept,
)
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId


class UpdateCatalogItem:
    def __init__(self, uow_factory: UnitOfWorkFactory, subscriptions: SubscriptionPort) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(
        self, tenant_id: TenantId, item_id: CatalogItemId, data: CatalogItemInput
    ) -> CatalogItem:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            item = await own_item(uow, item_id)
            edited = replace(
                item,
                concept=data.concept,
                unit=data.unit,
                reference_price=data.reference_price,
                is_material=data.is_material,
            )
            if edited.is_active:
                await require_unique_concept(uow, edited.concept, except_id=item.id)
            await uow.catalog.save(edited)
            await uow.commit()
        return edited
