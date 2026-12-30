"""Vacía la demostración de la cuenta de la sesión (RF-CF-04, ADR-039).

La cuenta sale del usuario autenticado, nunca de la petición, esté la sesión en
la demostración o fuera de ella. La base de datos lo comprueba otra vez
(``delete_account_data``): solo borra el espacio de la cuenta fijada. Todas las
sesiones de la cuenta vuelven a la suya.

No hace falta la suscripción activa: no crea nada ni usa la IA (RN-12).
"""

import contextlib
import logging
from datetime import datetime
from typing import Final

from kapataz.application.errors import AccountInUseError
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.account_space import demo_tenant_of
from kapataz.application.use_cases.purge_account_files import PurgeAccountFiles
from kapataz.domain.accounts.errors import DemoSpaceBeingLoadedError, DemoSpaceUnavailableError
from kapataz.domain.accounts.model import AuthenticatedUser, TenantId

_log = logging.getLogger(__name__)

# Con un documento a medio leer o una factura a medio emitir en la demostración, la base de
# datos corta una de las dos transacciones. No queda nada a medias: basta con repetirla.
_ATTEMPTS: Final = 3


class EmptyDemoSpace:
    def __init__(self, uow_factory: UnitOfWorkFactory, purge_files: PurgeAccountFiles) -> None:
        self._uow_factory = uow_factory
        self._purge_files = purge_files

    async def execute(
        self, user: AuthenticatedUser, *, unfinished_since: datetime | None = None
    ) -> None:
        """Con ``unfinished_since``, solo si sigue a medias la carga que empezó a esa hora.

        Si ya no está, o es de otra carga, ``DemoSpaceBeingLoadedError`` y no borra nada.
        """
        demo_id = await self._delete_rows(user.paying_tenant_id, unfinished_since)
        try:
            await self._purge_files.purge(demo_id)
        except OSError as error:
            # Los datos ya no están; la carpeta queda apuntada y la borra el worker.
            _log.warning("carpeta_sin_borrar error_type=%s", type(error).__name__)

    async def _delete_rows(self, account_id: TenantId, since: datetime | None) -> TenantId:
        for _ in range(_ATTEMPTS - 1):
            with contextlib.suppress(AccountInUseError):
                return await self._delete_once(account_id, since)
        return await self._delete_once(account_id, since)

    async def _delete_once(self, account_id: TenantId, since: datetime | None) -> TenantId:
        async with self._uow_factory() as uow:
            demo = await demo_tenant_of(uow, account_id)
            # Quitar la marca bloquea la fila hasta el borrado: entre comprobar y borrar, otra
            # petición no puede vaciarla ni cargar otra con el mismo id.
            if since is not None and (
                demo is None or not await uow.accounts.finish_demo_load(demo.id, since)
            ):
                raise DemoSpaceBeingLoadedError("La carga ya no es la que se iba a vaciar.")
            if demo is None:
                raise DemoSpaceUnavailableError("La cuenta no tiene datos de ejemplo.")
            await uow.set_tenant(account_id)
            await uow.accounts.delete_account_data(demo.id)
            await uow.commit()
        return demo.id
