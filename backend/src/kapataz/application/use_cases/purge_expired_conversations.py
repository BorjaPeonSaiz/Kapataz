"""Retención de las conversaciones del chat: 90 días (Borja, 04/12/2026; ADR-030).

Lo lanza cada día la tarea periódica del worker (``kapataz.purge_conversations``),
cuenta por cuenta: cada cuenta en su propia transacción, con la cuenta fijada
(ADR-024), para que RLS limite el borrado a ella y el fallo de una no deje sin
limpiar las demás. El plazo se cuenta con el ``Clock`` (ADR-001), nunca con la
hora del sistema.

Se borra:

1. cada mensaje escrito hace más de 90 días, aunque la conversación siga
   viva: el plazo es del texto, no de la conversación;
2. cada conversación sin mensajes desde hace más de 90 días, con sus
   propuestas en cascada. Sus trazas (``agent_runs``) se quedan, sin texto y
   sin la conversación, para medir coste y calidad.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId, demo_tenant_id
from kapataz.domain.clock import Clock

CONVERSATION_RETENTION: Final = timedelta(days=90)


@dataclass(frozen=True, slots=True)
class PurgedConversations:
    """Cuánto se ha borrado de una cuenta: solo números."""

    messages: int
    conversations: int


class PurgeExpiredConversations:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def accounts(self) -> tuple[TenantId, ...]:
        """Las cuentas que pueden tener conversaciones: las que tienen usuarios y sus demos.

        En la demostración conversa el usuario de la cuenta padre. El espacio
        puede no existir: entonces no hay nada que borrar.
        """
        async with self._uow_factory() as uow:
            accounts = await uow.accounts.tenant_ids_with_users()
        return tuple(
            tenant for account in accounts for tenant in (account, demo_tenant_id(account))
        )

    async def execute(self, tenant_id: TenantId) -> PurgedConversations:
        """Borra lo que pasa del plazo en una cuenta, en una transacción."""
        cutoff = self._clock.now() - CONVERSATION_RETENTION
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            messages = await uow.conversation_retention.delete_messages_before(cutoff)
            conversations = await uow.conversation_retention.delete_conversations_inactive_since(
                cutoff
            )
            await uow.commit()
        return PurgedConversations(messages, conversations)
