"""Progreso de la ingesta de la cuenta, para el SSE (ADR-026, RN-10).

Se suscribe a los avisos de la cuenta (``DocumentChangeFeed``) y, por cada
tanda, vuelve a leer los documentos con la cuenta fijada (RLS): lo que sale
es lo que dice la base de datos, no lo que decía el aviso. Solo
identificadores y estado (``DocumentProgress``), nunca el nombre del fichero
ni nada del contenido.

Eventos, en orden:

- ``ProgressReady`` al empezar, ya suscrito: lo que cambie desde aquí llega.
  Quien escucha lee entonces el listado, sin perder nada entre medias.
- ``DocumentProgress`` por cada documento que ha cambiado.
- ``ProgressResync`` si se han podido perder avisos: hay que releer el listado.
- ``ProgressHeartbeat`` si no pasa nada en ``heartbeat_seconds``, para que
  ningún proxy cierre la conexión por inactividad.

El flujo termina a los ``max_seconds``: el navegador (``EventSource``) se
vuelve a conectar solo, y al hacerlo se comprueba otra vez la sesión. Así una
sesión cerrada no sigue recibiendo avisos indefinidamente.
"""

import time
from collections.abc import AsyncIterator, Callable, Collection
from dataclasses import dataclass
from typing import Final

from kapataz.application.ports.document_changes import DocumentChangeFeed
from kapataz.application.ports.documents import DocumentProgress
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId

DEFAULT_HEARTBEAT_SECONDS: Final = 15.0
DEFAULT_MAX_SECONDS: Final = 600.0


@dataclass(frozen=True, slots=True)
class ProgressReady:
    pass


@dataclass(frozen=True, slots=True)
class ProgressHeartbeat:
    pass


@dataclass(frozen=True, slots=True)
class ProgressResync:
    pass


type ProgressEvent = ProgressReady | ProgressHeartbeat | ProgressResync | DocumentProgress


class WatchDocumentProgress:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        feed: DocumentChangeFeed,
        *,
        heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
        max_seconds: float = DEFAULT_MAX_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if heartbeat_seconds <= 0 or max_seconds <= 0:
            msg = "Los plazos del progreso son positivos."
            raise ValueError(msg)
        self._uow_factory = uow_factory
        self._feed = feed
        self._heartbeat_seconds = heartbeat_seconds
        self._max_seconds = max_seconds
        self._monotonic = monotonic

    async def stream(self, tenant_id: TenantId) -> AsyncIterator[ProgressEvent]:
        deadline = self._monotonic() + self._max_seconds
        async with self._feed.subscribe(tenant_id) as subscription:
            yield ProgressReady()
            while (remaining := deadline - self._monotonic()) > 0:
                changes = await subscription.next_changes(min(self._heartbeat_seconds, remaining))
                if changes.is_empty:
                    yield ProgressHeartbeat()
                    continue
                if changes.lost:
                    yield ProgressResync()
                for progress in await self._read(tenant_id, changes.document_ids):
                    yield progress

    async def _read(
        self, tenant_id: TenantId, document_ids: Collection[SourceDocumentId]
    ) -> tuple[DocumentProgress, ...]:
        if not document_ids:
            return ()
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.documents.progress(document_ids)
