"""FileStoragePort: los ficheros que suben los usuarios, separados por cuenta (RN-10).

La clave de un fichero la componen la cuenta, el tipo de fichero y un
identificador que genera la app. Nunca sale del nombre que manda el usuario:
ese nombre se guarda como dato (``SourceDocument.filename``) y no llega al
sistema de ficheros, así que no hay rutas que inyectar (path traversal).
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from kapataz.domain.accounts.model import TenantId


class FileNamespace(StrEnum):
    """Tipo de fichero. El valor forma parte de la ruta: no se renombra."""

    SOURCE_DOCUMENTS = "documentos"
    # Las fotos de un documento, juntas, hasta que el worker las convierte en
    # su PDF y las borra (RF-IN-10).
    SOURCE_PHOTOS = "fotos"


@dataclass(frozen=True, slots=True)
class FileKey:
    """Clave de un fichero: de qué cuenta es, de qué tipo y su identificador."""

    tenant_id: TenantId
    namespace: FileNamespace
    file_id: UUID


class StoredFileNotFoundError(Exception):
    """No hay fichero con esa clave. No lleva rutas: se puede registrar tal cual."""


class StoredFileAlreadyExistsError(Exception):
    """Ya hay un fichero con esa clave: un fichero guardado no se sobrescribe."""


class AccountFilesPort(Protocol):
    """La carpeta entera de una cuenta que ya no existe en la base de datos (ADR-039)."""

    async def delete_account(self, tenant_id: TenantId) -> None:
        """Borra todos los ficheros de la cuenta. Si no tiene, no hace nada.

        Lanza ``OSError`` si alguno no se deja borrar; se puede repetir.
        """
        ...


class FileStoragePort(AccountFilesPort, Protocol):
    async def save(self, key: FileKey, content: bytes) -> None:
        """Guarda el fichero de forma atómica: o entero o nada.

        Lanza ``StoredFileAlreadyExistsError`` si la clave ya existe.
        """
        ...

    async def read(self, key: FileKey) -> bytes:
        """Lanza ``StoredFileNotFoundError`` si no existe."""
        ...

    async def exists(self, key: FileKey) -> bool: ...

    async def delete(self, key: FileKey) -> None:
        """Borra el fichero. Si no existe, no hace nada."""
        ...


@dataclass(frozen=True, slots=True)
class SweepResult:
    """Cuántos ficheros caducados se han borrado y cuántos no se han dejado borrar."""

    removed: int
    failed: int


class FileSweepPort(Protocol):
    """Barrido por antigüedad, de todas las cuentas a la vez y sin leer ningún fichero."""

    async def sweep(self, namespace: FileNamespace, older_than: datetime) -> SweepResult:
        """Borra los ficheros de ``namespace`` guardados antes de ``older_than``.

        También los que quedaron a medio escribir. Uno que no se deje borrar no
        detiene a los demás, que pueden ser de otras cuentas.
        """
        ...
