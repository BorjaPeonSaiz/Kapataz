"""Doble guionizado de ``ConversationRetention``; el borrado real se prueba con PostgreSQL."""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from kapataz.application.ports.repositories import TenantNotSetError


@dataclass
class ScriptedConversationRetention:
    # Lo que devuelve cada borrado, por cuenta; sin entrada, 0.
    messages: dict[UUID, int] = field(default_factory=dict)
    conversations: dict[UUID, int] = field(default_factory=dict)
    # Cuentas en las que se lanza un error, para probar que una no para a las demás.
    failing: set[UUID] = field(default_factory=set)
    # (método, cuenta, fecha de corte) de cada llamada.
    calls: list[tuple[str, UUID, datetime]] = field(default_factory=list)
    _tenant: UUID | None = None

    def bind(self, tenant_id: UUID | None) -> None:
        self._tenant = tenant_id

    def _tenant_or_fail(self) -> UUID:
        if self._tenant is None:
            msg = "Retención sin cuenta fijada."
            raise TenantNotSetError(msg)
        if self._tenant in self.failing:
            msg = "fallo guionizado"
            raise RuntimeError(msg)
        return self._tenant

    async def delete_messages_before(self, cutoff: datetime) -> int:
        tenant = self._tenant_or_fail()
        self.calls.append(("messages", tenant, cutoff))
        return self.messages.get(tenant, 0)

    async def delete_conversations_inactive_since(self, cutoff: datetime) -> int:
        tenant = self._tenant_or_fail()
        self.calls.append(("conversations", tenant, cutoff))
        return self.conversations.get(tenant, 0)
