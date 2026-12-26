"""Si toca avisar de que la foto no sustituye al papel (``docs/10`` §3.1, C2).

El aviso sale una vez por cuenta, con la primera foto. No hace falta apuntar
que se ha visto: un documento de fotos no se borra nunca, tampoco al excluirlo
o si falla, así que tener uno ya lo dice, desde cualquier dispositivo. Si el
usuario ve el aviso y no llega a subir nada, sale otra vez.
"""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId


class CheckPhotoNotice:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId) -> bool:
        """Si la cuenta no ha subido aún ninguna foto de un documento."""
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return not await uow.documents.has_photos()
