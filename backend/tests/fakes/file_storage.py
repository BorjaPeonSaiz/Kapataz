"""Almacenamiento de ficheros en memoria para las pruebas sin disco."""

from kapataz.application.ports.file_storage import (
    FileKey,
    StoredFileAlreadyExistsError,
    StoredFileNotFoundError,
)
from kapataz.domain.accounts.model import TenantId


class MemoryFileStorage:
    """Como ``LocalFileStorage``: no sobrescribe y borrar lo que no existe no falla."""

    def __init__(self) -> None:
        self.files: dict[FileKey, bytes] = {}
        self.fail_on_save = False
        self.fail_on_delete = False
        self.fail_on_exists = False

    async def save(self, key: FileKey, content: bytes) -> None:
        if self.fail_on_save:
            msg = "Disco lleno (simulado)."
            raise OSError(msg)
        if key in self.files:
            msg = "Ya hay un fichero guardado con esa clave."
            raise StoredFileAlreadyExistsError(msg)
        self.files[key] = content

    async def read(self, key: FileKey) -> bytes:
        try:
            return self.files[key]
        except KeyError:
            msg = "No hay ningún fichero guardado con esa clave."
            raise StoredFileNotFoundError(msg) from None

    async def exists(self, key: FileKey) -> bool:
        if self.fail_on_exists:
            msg = "El disco no responde (simulado)."
            raise OSError(msg)
        return key in self.files

    async def delete(self, key: FileKey) -> None:
        if self.fail_on_delete:
            msg = "El disco no deja borrar (simulado)."
            raise OSError(msg)
        self.files.pop(key, None)

    async def delete_account(self, tenant_id: TenantId) -> None:
        if self.fail_on_delete:
            msg = "El disco no deja borrar (simulado)."
            raise OSError(msg)
        for key in [key for key in self.files if key.tenant_id == tenant_id]:
            del self.files[key]
