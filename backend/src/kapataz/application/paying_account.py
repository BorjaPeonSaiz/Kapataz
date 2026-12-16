"""La suscripción es de la cuenta que paga, también en su demostración (D1, RN-12).

Un espacio de demostración no tiene suscripción propia: se mira la de su
cuenta padre, que sale de la fila de ``tenants`` y no de quien pregunta. El
límite de IA sigue la misma regla en ``ai_usage.metering.usage_group``.
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.domain.accounts.model import TenantId


class PayingAccountSubscriptions:
    """``SubscriptionPort`` que pregunta siempre por la cuenta que paga."""

    def __init__(self, subscriptions: SubscriptionPort, uow_factory: UnitOfWorkFactory) -> None:
        self._subscriptions = subscriptions
        self._uow_factory = uow_factory

    async def is_active(self, tenant_id: TenantId) -> bool:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            tenant = await uow.accounts.get_tenant(tenant_id)
        parent = None if tenant is None else tenant.parent_tenant_id
        return await self._subscriptions.is_active(parent or tenant_id)
