"""Restaurar un concepto archivado (§9.3). Si su nombre ya lo usa otro activo, 409."""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.catalog.common import own_item, require_unique_concept
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId


class RestoreCatalogItem:
    def __init__(self, uow_factory: UnitOfWorkFactory, subscriptions: SubscriptionPort) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(self, tenant_id: TenantId, item_id: CatalogItemId) -> CatalogItem:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            item = await own_item(uow, item_id)
            if not item.is_active:
                await require_unique_concept(uow, item.concept, except_id=item.id)
            restored = item.restore()
            await uow.catalog.save(restored)
            await uow.commit()
        return restored
