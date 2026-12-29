"""Vacía la demostración de la cuenta de la sesión (RF-CF-04, ADR-039).

La cuenta sale del usuario autenticado, nunca de la petición, esté la sesión en
la demostración o fuera de ella. La base de datos lo comprueba otra vez
(``delete_account_data``): solo borra el espacio de la cuenta fijada. Todas las
sesiones de la cuenta vuelven a la suya.

No hace falta la suscripción activa: no crea nada ni usa la IA (RN-12).
"""

import contextlib
import logging
from typing import Final

from kapataz.application.errors import AccountInUseError
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.account_space import demo_space_of
from kapataz.application.use_cases.purge_account_files import PurgeAccountFiles
from kapataz.domain.accounts.errors import DemoSpaceUnavailableError
from kapataz.domain.accounts.model import AuthenticatedUser, TenantId

_log = logging.getLogger(__name__)

# Con un documento a medio leer o una factura a medio emitir en la demostración, la base de
# datos corta una de las dos transacciones. No queda nada a medias: basta con repetirla.
_ATTEMPTS: Final = 3


class EmptyDemoSpace:
    def __init__(self, uow_factory: UnitOfWorkFactory, purge_files: PurgeAccountFiles) -> None:
        self._uow_factory = uow_factory
        self._purge_files = purge_files

    async def execute(self, user: AuthenticatedUser) -> None:
        demo_id = await self._delete_rows(user.paying_tenant_id)
        try:
            await self._purge_files.purge(demo_id)
        except OSError as error:
            # Los datos ya no están; la carpeta queda apuntada y la borra el worker.
            _log.warning("carpeta_sin_borrar error_type=%s", type(error).__name__)

    async def _delete_rows(self, account_id: TenantId) -> TenantId:
        for _ in range(_ATTEMPTS - 1):
            with contextlib.suppress(AccountInUseError):
                return await self._delete_once(account_id)
        return await self._delete_once(account_id)

    async def _delete_once(self, account_id: TenantId) -> TenantId:
        async with self._uow_factory() as uow:
            demo_id = await demo_space_of(uow, account_id)
            if demo_id is None:
                raise DemoSpaceUnavailableError("La cuenta no tiene datos de ejemplo.")
            await uow.set_tenant(account_id)
            await uow.accounts.delete_account_data(demo_id)
            await uow.commit()
        return demo_id
