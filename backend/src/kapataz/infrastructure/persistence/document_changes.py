"""PostgresDocumentChangeFeed: los avisos de ``NOTIFY kapataz_documentos``, repartidos por cuenta.

La migración 0005 avisa de cada alta o cambio de estado de un documento, al
confirmar la transacción, con la cuenta, el documento y el estado. Aquí una
sola conexión por proceso escucha el canal (``LISTEN`` de asyncpg) y reparte
cada aviso **solo** a las suscripciones de su cuenta (RN-10). El canal es
global: cualquiera que escuche ve los avisos de todas las cuentas, y por eso
el aviso solo lleva identificadores y estado. Quien recibe un aviso no se fía
de él: relee el documento con la cuenta fijada (``WatchDocumentProgress``).

La conexión se abre con la primera suscripción y se cierra al apagar la app
(``aclose``). Si se corta, cada suscripción recibe ``lost`` (puede haberse
perdido algún aviso) y la siguiente espera vuelve a conectar. Una suscripción
que acumula más de ``max_pending`` documentos sin leer también pasa a
``lost``: no guarda avisos sin límite.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Final
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from kapataz.application.ports.document_changes import DocumentChanges
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId

DOCUMENTS_CHANNEL: Final = "kapataz_documentos"
DEFAULT_MAX_PENDING: Final = 1000

_log = structlog.get_logger(__name__)


class _Subscription:
    def __init__(self, feed: "PostgresDocumentChangeFeed", max_pending: int) -> None:
        self._feed = feed
        self._max_pending = max_pending
        self._pending: set[SourceDocumentId] = set()
        self._lost = False
        self._event = asyncio.Event()

    def push(self, document_id: SourceDocumentId) -> None:
        if len(self._pending) >= self._max_pending:
            self.mark_lost()
            return
        self._pending.add(document_id)
        self._event.set()

    def mark_lost(self) -> None:
        self._pending.clear()
        self._lost = True
        self._event.set()

    async def next_changes(self, max_wait: float) -> DocumentChanges:
        await self._feed.ensure_listening()
        if not self._event.is_set():
            try:
                await asyncio.wait_for(self._event.wait(), max_wait)
            except TimeoutError:
                return DocumentChanges()
        changes = DocumentChanges(frozenset(self._pending), self._lost)
        self._pending.clear()
        self._lost = False
        self._event.clear()
        return changes


class PostgresDocumentChangeFeed:
    def __init__(self, engine: AsyncEngine, *, max_pending: int = DEFAULT_MAX_PENDING) -> None:
        if max_pending < 1:
            msg = "Una suscripción guarda al menos un aviso."
            raise ValueError(msg)
        self._engine = engine
        self._max_pending = max_pending
        self._subscriptions: dict[TenantId, set[_Subscription]] = {}
        self._connection: AsyncConnection | None = None
        self._driver: Any = None  # asyncpg.Connection: asyncpg no publica tipos.
        self._lock: asyncio.Lock | None = None
        self._closing: set[asyncio.Task[None]] = set()

    @asynccontextmanager
    async def subscribe(self, tenant_id: TenantId) -> AsyncIterator[_Subscription]:
        # Primero se escucha y después se apunta: una suscripción ya apuntada
        # cuando la conexión se (re)abre puede haber perdido avisos.
        await self.ensure_listening()
        subscription = _Subscription(self, self._max_pending)
        self._subscriptions.setdefault(tenant_id, set()).add(subscription)
        try:
            yield subscription
        finally:
            # Sin await: si la petición se cancela, esto tiene que hacerse igual.
            mine = self._subscriptions.get(tenant_id)
            if mine is not None:
                mine.discard(subscription)
                if not mine:
                    del self._subscriptions[tenant_id]

    def is_listening(self) -> bool:
        return self._driver is not None

    async def ensure_listening(self) -> bool:
        """Abre la conexión que escucha si no lo está. False si la base de datos no responde."""
        if self.is_listening():
            return True
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self.is_listening():
                return True
            connection = None
            try:
                connection = await self._engine.connect()
                raw = await connection.get_raw_connection()
                driver: Any = raw.driver_connection
                await driver.add_listener(DOCUMENTS_CHANNEL, self._on_notify)
                driver.add_termination_listener(self._on_terminated)
            except Exception as error:  # noqa: BLE001 - sin escucha, el SSE sigue con latidos
                _log.warning("progreso_sin_escucha", error=type(error).__name__)
                if connection is not None:
                    await connection.close()
                return False
            self._connection, self._driver = connection, driver
            self._mark_all_lost()
            return True

    async def aclose(self) -> None:
        """Deja de escuchar y devuelve la conexión. Se llama al apagar la app."""
        connection, driver = self._connection, self._driver
        self._connection, self._driver = None, None
        if driver is not None:
            driver.remove_termination_listener(self._on_terminated)
            try:
                await driver.remove_listener(DOCUMENTS_CHANNEL, self._on_notify)
            except Exception as error:  # noqa: BLE001 - la conexión ya puede estar cerrada
                _log.warning("progreso_sin_desuscribir", error=type(error).__name__)
        if connection is not None:
            await _discard(connection)

    def _on_notify(self, _connection: object, _pid: int, _channel: str, payload: str) -> None:
        try:
            notice = json.loads(payload)
            tenant_id = TenantId(UUID(notice["tenant_id"]))
            document_id = SourceDocumentId(UUID(notice["document_id"]))
        except (ValueError, KeyError, TypeError):
            # No se registra el aviso: solo debería llevar identificadores, pero
            # si no tiene la forma esperada no se sabe qué lleva.
            _log.warning("aviso_de_progreso_no_valido")
            return
        for subscription in tuple(self._subscriptions.get(tenant_id, ())):
            subscription.push(document_id)

    def _on_terminated(self, _connection: object) -> None:
        _log.warning("progreso_conexion_cerrada")
        connection = self._connection
        self._connection, self._driver = None, None
        self._mark_all_lost()
        if connection is not None:
            # Se devuelve al pool como inservible; el callback no puede esperar.
            task = asyncio.get_running_loop().create_task(_discard(connection))
            self._closing.add(task)
            task.add_done_callback(self._closing.discard)

    def _mark_all_lost(self) -> None:
        for subscriptions in self._subscriptions.values():
            for subscription in subscriptions:
                subscription.mark_lost()


async def _discard(connection: AsyncConnection) -> None:
    try:
        await connection.invalidate()
        await connection.close()
    except Exception as error:  # noqa: BLE001 - ya estaba cortada
        _log.warning("progreso_sin_cerrar", error=type(error).__name__)
