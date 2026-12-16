"""Buscador de clientes del formulario: por nombre, sin acentos ni mayúsculas (§5.1)."""

from typing import Final

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.customers.model import Customer

MAX_CUSTOMER_RESULTS: Final = 20


class SearchCustomers:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, text: str | None) -> tuple[Customer, ...]:
        wanted = " ".join(text.split()) if text else None
        if wanted is not None and len(wanted) > MAX_PARTY_NAME_LENGTH:
            msg = f"La búsqueda tiene como mucho {MAX_PARTY_NAME_LENGTH} caracteres."
            raise ValueError(msg)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.customers.search(wanted or None, limit=MAX_CUSTOMER_RESULTS)
