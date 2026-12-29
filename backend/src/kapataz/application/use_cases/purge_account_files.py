"""Borra del disco la carpeta de una cuenta ya borrada (ADR-039).

La base de datos y el disco no comparten transacción: primero se confirman las
filas y después se borra la carpeta. ``account_file_purges`` recuerda la que
falta, y la tarea periódica del worker lo repite hasta que no existe.

La fila se quita con la carpeta ya borrada y en la misma transacción que la
bloquea. Mientras esté, la demostración no se puede volver a cargar: su id es
siempre el mismo y el reintento borraría los ficheros nuevos.
"""

from dataclasses import dataclass

from kapataz.application.ports.file_storage import AccountFilesPort
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId


@dataclass(frozen=True, slots=True)
class PurgedFolders:
    removed: int
    failed: int


class PurgeAccountFiles:
    def __init__(self, uow_factory: UnitOfWorkFactory, storage: AccountFilesPort) -> None:
        self._uow_factory = uow_factory
        self._storage = storage

    async def execute(self) -> PurgedFolders:
        """Todas las pendientes. Una que el disco no deja borrar no detiene a las demás."""
        async with self._uow_factory() as uow:
            pending = await uow.accounts.pending_file_purges()
        removed = failed = 0
        for tenant_id in pending:
            try:
                removed += await self.purge(tenant_id)
            except OSError:
                failed += 1
        return PurgedFolders(removed, failed)

    async def purge(self, tenant_id: TenantId) -> bool:
        """``False`` si no estaba pendiente. Con un ``OSError`` del disco, sigue pendiente."""
        async with self._uow_factory() as uow:
            if not await uow.accounts.finish_file_purge(tenant_id):
                return False
            await self._storage.delete_account(tenant_id)
            await uow.commit()
        return True
