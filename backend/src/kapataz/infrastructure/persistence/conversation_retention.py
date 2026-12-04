"""Adaptador PostgreSQL de ``ConversationRetention`` (retención de 90 días del chat).

Usa los índices de la migración 0017: ``(tenant_id, created_at)`` de los
mensajes y ``(tenant_id, user_id, last_message_at)`` de las conversaciones.
``kapataz_app`` tiene ``DELETE`` sobre las dos tablas justo para esto.
"""

from datetime import datetime

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.infrastructure.persistence.tables import ConversationMessageRow, ConversationRow
from kapataz.infrastructure.persistence.tenant_scope import TenantScope


class SqlConversationRetention:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def delete_messages_before(self, cutoff: datetime) -> int:
        result = await self._session.execute(
            delete(ConversationMessageRow).where(
                ConversationMessageRow.tenant_id == self._scope.tenant_id,
                ConversationMessageRow.created_at < cutoff,
            )
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def delete_conversations_inactive_since(self, cutoff: datetime) -> int:
        result = await self._session.execute(
            delete(ConversationRow).where(
                ConversationRow.tenant_id == self._scope.tenant_id,
                ConversationRow.last_message_at < cutoff,
            )
        )
        return int(result.rowcount)  # type: ignore[attr-defined]
