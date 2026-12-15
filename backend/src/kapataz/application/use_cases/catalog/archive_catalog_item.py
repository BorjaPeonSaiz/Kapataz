"""Archivar y restaurar un concepto (§9.3): archivar no borra y es reversible.

Restaurar un concepto cuyo nombre ya usa otro activo da 409, como el alta.
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.catalog.common import own_item
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId
from kapataz.domain.clock import Clock


class ArchiveCatalogItem:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, subscriptions: SubscriptionPort
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions

    async def execute(self, tenant_id: TenantId, item_id: CatalogItemId) -> CatalogItem:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            archived = (await own_item(uow, item_id)).archive(clock=self._clock)
            await uow.catalog.save(archived)
            await uow.commit()
        return archived
