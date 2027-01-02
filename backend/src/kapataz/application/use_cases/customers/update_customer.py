"""Edita el nombre, el NIF y el domicilio de un cliente (D3, ``docs/08`` §5).

Las facturas emitidas no cambian: llevan copiados los datos del destinatario
(RN-F-02). Si cambia el nombre, que va en los fragmentos de la búsqueda, se
encola en la misma transacción el indexado de sus documentos, de sus
presupuestos enviados y de sus facturas emitidas (ADR-007). Lo que tenía antes se
guarda para seguir ocultándolo a Claude (S10-54).
"""

from dataclasses import replace

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import (
    CustomerNotFoundError,
    require_active_subscription,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.former_data import replaced_data


class UpdateCustomer:
    def __init__(self, uow_factory: UnitOfWorkFactory, subscriptions: SubscriptionPort) -> None:
        self._uow_factory = uow_factory
        self._subscriptions = subscriptions

    async def execute(
        self,
        tenant_id: TenantId,
        customer_id: CustomerId,
        *,
        name: str,
        tax_id: TaxId | None,
        address: str | None,
        lock_version: int,
    ) -> Customer:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.customers.get(customer_id)
            if current is None:
                raise CustomerNotFoundError("El cliente no existe.")
            current.ensure_lock_version(lock_version)
            saved = await uow.customers.save(
                replace(current, name=name, tax_id=tax_id, address=address)
            )
            await uow.customers.former.remember(saved.id, replaced_data(current, saved))
            if saved.name != current.name:
                await _reindex(uow, saved)
            await uow.commit()
        return saved


async def _reindex(uow: UnitOfWork, customer: Customer) -> None:
    for document_id in await uow.search_index.indexable_documents(customer.id):
        await uow.indexing_queue.enqueue(customer.tenant_id, document_id)
    for quote_id in await uow.search_index.indexable_quotes(customer.id):
        await uow.indexing_queue.enqueue_quote(customer.tenant_id, quote_id)
    for invoice_id in await uow.search_index.indexable_invoices(customer.id):
        await uow.indexing_queue.enqueue_invoice(customer.tenant_id, invoice_id)
