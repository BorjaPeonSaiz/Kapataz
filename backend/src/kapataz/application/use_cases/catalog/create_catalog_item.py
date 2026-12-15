"""Añadir un concepto al catálogo (§9.2). Un nombre repetido entre los activos, 409."""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.catalog.common import CatalogItemInput, require_unique_concept
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId, CatalogItemOrigin
from kapataz.domain.clock import Clock


class CreateCatalogItem:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subscriptions: SubscriptionPort,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions
        self._new_id = new_id

    async def execute(self, tenant_id: TenantId, data: CatalogItemInput) -> CatalogItem:
        await require_active_subscription(self._subscriptions, tenant_id)
        item = CatalogItem(
            id=CatalogItemId(self._new_id()),
            tenant_id=tenant_id,
            concept=data.concept,
            unit=data.unit,
            reference_price=data.reference_price,
            origin=CatalogItemOrigin.MANUAL,
            is_material=data.is_material,
            created_at=self._clock.now(),
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await require_unique_concept(uow, item.concept)
            await uow.catalog.add(item)
            await uow.commit()
        return item
