"""Alta de un cliente desde el formulario (§5.1): nombre y, si se sabe, NIF y domicilio.

El NIF es único en la cuenta (409 ``cliente-con-nif-repetido``). Emitir una
factura exigirá NIF y domicilio (RN-F-06); un presupuesto no.
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId


class CreateCustomer:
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

    async def execute(
        self, tenant_id: TenantId, *, name: str, tax_id: TaxId | None, address: str | None
    ) -> Customer:
        await require_active_subscription(self._subscriptions, tenant_id)
        customer = Customer(
            id=CustomerId(self._new_id()),
            tenant_id=tenant_id,
            name=name,
            tax_id=tax_id,
            address=address,
            created_at=self._clock.now(),
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.customers.add(customer)
            await uow.commit()
        return customer
