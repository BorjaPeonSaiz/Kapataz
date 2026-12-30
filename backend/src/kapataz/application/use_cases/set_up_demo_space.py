"""Carga los datos de ejemplo en la demostración de la cuenta de la sesión (RF-CF-04, RN-13).

Lo que hace «Probar con datos de ejemplo», en la misma petición: son
segundos. Primero, el contenido, en una transacción (``LoadDemoSpace``);
después, los envíos y las emisiones, cada una en la suya (``DemoBiller``).
Mientras tanto el espacio está marcado como a medio cargar y nadie puede
entrar en él.

Si algo falla, se vacía y se puede repetir: nunca queda una demostración a
medias. Si se para el servidor y nadie lo recoge, lo vacía la siguiente carga,
pasado ``DEMO_LOAD_TIMEOUT``.

Una carga a la vez por cuenta y ``MAX_CONCURRENT_DEMO_LOADS`` en total: las
demás esperan sin ocupar conexiones de la base de datos (S10-45). La cuenta va
en memoria, porque la app corre en un solo proceso; con varios, lo que impide
dos demostraciones sigue siendo la base de datos.

La búsqueda no está lista al terminar: el indexado va por la cola, como en la
app (ADR-007).

``DemoBiller`` entra con un alias privado y ``__all__`` solo declara
``SetUpDemoSpace``: emite en la cuenta que recibe, y la API no puede llegar a
él desde aquí (S10-43; el porqué, en ``load_demo_space``).
"""

import asyncio
import logging
from typing import Final

from kapataz.application.errors import DemoLoadFailedError
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.account_space import demo_tenant_of
from kapataz.application.use_cases.demo_space import (
    MAX_CONCURRENT_DEMO_LOADS,
    DemoDatasetPort,
    DemoTrade,
    LoadedDemoSpace,
)
from kapataz.application.use_cases.demo_space_billing import DemoBiller as _DemoBiller
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.empty_demo_space import EmptyDemoSpace
from kapataz.application.use_cases.load_demo_space import LoadDemoSpace
from kapataz.domain.accounts.errors import (
    DemoSpaceAlreadyExistsError,
    DemoSpaceBeingEmptiedError,
    DemoSpaceBeingLoadedError,
    DemoSpaceUnavailableError,
)
from kapataz.domain.accounts.model import AuthenticatedUser, Tenant, TenantId, demo_tenant_id
from kapataz.domain.clock import Clock

__all__ = ["SetUpDemoSpace"]

_log = logging.getLogger(__name__)

_FAILED: Final = "No se han cargado los datos de ejemplo."
_BEING_LOADED: Final = "Los datos de ejemplo se están cargando."


class SetUpDemoSpace:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subscriptions: SubscriptionPort,
        dataset: DemoDatasetPort,
        load: LoadDemoSpace,
        biller: _DemoBiller,
        empty: EmptyDemoSpace,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions
        self._dataset = dataset
        self._load = load
        self._biller = biller
        self._empty = empty
        self._loading: set[TenantId] = set()
        self._slots = asyncio.Semaphore(MAX_CONCURRENT_DEMO_LOADS)

    async def execute(self, user: AuthenticatedUser, trade: DemoTrade) -> None:
        account = user.paying_tenant_id
        if account in self._loading:
            raise DemoSpaceBeingLoadedError(_BEING_LOADED)
        self._loading.add(account)
        try:
            async with self._slots:
                await self._set_up(user, trade)
        finally:
            self._loading.discard(account)

    async def _set_up(self, user: AuthenticatedUser, trade: DemoTrade) -> None:
        await require_active_subscription(self._subscriptions, user.tenant_id)
        await self._make_room(user)
        loaded = await self._load_content(user, trade)
        try:
            await self._biller.bill(loaded.demo_tenant_id, user.user_id, loaded.billing)
            await self._finish(loaded)
        except Exception as error:
            # Solo el tipo: el texto de un error de la base de datos puede llevar datos.
            _log.warning("demostracion_sin_terminar error_type=%s", type(error).__name__)
            await self._discard(user, loaded)
            raise DemoLoadFailedError(_FAILED) from error

    async def _make_room(self, user: AuthenticatedUser) -> None:
        """Con una demostración entera o cargándose, no se sigue; una abandonada se vacía."""
        demo = await self._demo_of(user)
        if demo is None:
            return
        if demo.demo_loading_since is None:
            raise DemoSpaceAlreadyExistsError("La cuenta ya tiene datos de ejemplo.")
        if not demo.demo_load_abandoned(self._clock.now()):
            raise DemoSpaceBeingLoadedError(_BEING_LOADED)
        _log.warning("demostracion_abandonada demo_tenant_id=%s", demo.id)
        # Si otra petición la recoge antes, ``DemoSpaceBeingLoadedError``: está cargando la suya.
        await self._empty.execute(user, unfinished_since=demo.demo_loading_since)

    async def _load_content(self, user: AuthenticatedUser, trade: DemoTrade) -> LoadedDemoSpace:
        demo_id = demo_tenant_id(user.paying_tenant_id)
        try:
            content = await asyncio.to_thread(self._dataset.content, trade, demo_id)
            return await self._load.execute(user, lambda _demo_id: content)
        except DemoSpaceAlreadyExistsError:
            # No estaba al empezar: otra petición acaba de ganar la carrera.
            raise DemoSpaceBeingLoadedError(_BEING_LOADED) from None
        except DemoSpaceBeingEmptiedError:
            raise
        except Exception as error:
            _log.warning("demostracion_sin_cargar error_type=%s", type(error).__name__)
            raise DemoLoadFailedError(_FAILED) from error

    async def _finish(self, loaded: LoadedDemoSpace) -> None:
        async with self._uow_factory() as uow:
            await uow.set_tenant(loaded.demo_tenant_id)
            if not await uow.accounts.finish_demo_load(loaded.demo_tenant_id, loaded.loaded_at):
                raise DemoSpaceUnavailableError("Los datos de ejemplo se han vaciado al cargarlos.")
            await uow.commit()

    async def _discard(self, user: AuthenticatedUser, loaded: LoadedDemoSpace) -> None:
        """Vacía lo cargado, si sigue siendo de esta carga. Si no puede, lo hará la siguiente."""
        try:
            await self._empty.execute(user, unfinished_since=loaded.loaded_at)
        except DemoSpaceBeingLoadedError:
            # Ya no es la nuestra: la vació otra petición, que puede estar cargando la suya.
            _log.info("demostracion_de_otra_carga")
        except Exception as error:  # noqa: BLE001 - lo que cuenta es el fallo de la carga
            _log.warning("demostracion_sin_vaciar error_type=%s", type(error).__name__)

    async def _demo_of(self, user: AuthenticatedUser) -> Tenant | None:
        async with self._uow_factory() as uow:
            return await demo_tenant_of(uow, user.paying_tenant_id)
