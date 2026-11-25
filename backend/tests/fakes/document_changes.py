"""Avisos de cambios de documentos en memoria, para las pruebas del SSE sin PostgreSQL.

Como ``PostgresDocumentChangeFeed``: cada suscripción solo recibe los avisos de
su cuenta. ``publish`` se puede llamar desde otro hilo (el de la prueba, con el
``TestClient`` corriendo la app en el suyo).
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from kapataz.application.ports.document_changes import DocumentChanges
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId


class _Subscription:
    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._pending: set[SourceDocumentId] = set()
        self._lost = False
        self._event = asyncio.Event()

    def push(self, document_id: SourceDocumentId | None) -> None:
        if document_id is None:
            self._lost = True
        else:
            self._pending.add(document_id)
        self._event.set()

    async def next_changes(self, max_wait: float) -> DocumentChanges:
        try:
            await asyncio.wait_for(self._event.wait(), max_wait)
        except TimeoutError:
            return DocumentChanges()
        changes = DocumentChanges(frozenset(self._pending), self._lost)
        self._pending.clear()
        self._lost = False
        self._event.clear()
        return changes


class MemoryDocumentChangeFeed:
    def __init__(self) -> None:
        self._subscriptions: dict[TenantId, list[_Subscription]] = {}
        self.subscribed: list[TenantId] = []

    @asynccontextmanager
    async def subscribe(self, tenant_id: TenantId) -> AsyncIterator[_Subscription]:
        subscription = _Subscription()
        self._subscriptions.setdefault(tenant_id, []).append(subscription)
        self.subscribed.append(tenant_id)
        try:
            yield subscription
        finally:
            self._subscriptions[tenant_id].remove(subscription)

    def publish(self, tenant_id: TenantId, document_id: SourceDocumentId | None) -> None:
        """Avisa del documento a las suscripciones de ``tenant_id``; None es «se han perdido»."""
        for subscription in list(self._subscriptions.get(tenant_id, ())):
            subscription.loop.call_soon_threadsafe(subscription.push, document_id)

    def subscribers(self, tenant_id: TenantId) -> int:
        return len(self._subscriptions.get(tenant_id, ()))
