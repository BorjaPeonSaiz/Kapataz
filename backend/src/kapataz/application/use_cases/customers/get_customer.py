"""Un cliente con su NIF y su domicilio, para editarlo (``docs/08`` §5)."""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.documents.common import CustomerNotFoundError
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import Customer, CustomerId


class GetCustomer:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, customer_id: CustomerId) -> Customer:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            customer = await uow.customers.get(customer_id)
        if customer is None:
            raise CustomerNotFoundError("El cliente no existe.")
        return customer
