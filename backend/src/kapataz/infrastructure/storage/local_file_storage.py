"""LocalFileStorage: los ficheros subidos en un directorio local, uno por cuenta (RN-10).

En el contenedor es el volumen ``kapataz-uploads`` montado en ``/data/uploads``
(``UPLOADS_DIR``, ADR-014). La ruta de un fichero es::

    <base>/<id de la cuenta>/<tipo de fichero>/<id del fichero>

Los tres componentes los pone la app: dos UUID en su forma canónica y un valor
de ``FileNamespace``. El nombre que manda el usuario nunca llega aquí, así que
no hay ``..``, barras, nombres reservados ni caracteres de control que colar
(path traversal). Aun así, la ruta resuelta se comprueba dentro de la base.

Escritura atómica: el contenido se escribe en un temporal del mismo
directorio, se vuelca a disco (``fsync``) y se enlaza con su nombre definitivo
(``os.link``), que falla si ya existe. Nadie ve nunca un fichero a medias y uno
guardado no se sobrescribe. Ficheros con permisos 0600: solo los lee el
usuario de la app (10001), que es el mismo en la api y en el worker.
"""

import asyncio
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from uuid import UUID

from kapataz.application.ports.file_storage import (
    FileKey,
    FileNamespace,
    StoredFileAlreadyExistsError,
    StoredFileNotFoundError,
    SweepResult,
)
from kapataz.domain.accounts.model import TenantId

_DIRECTORY_MODE = 0o750


class LocalFileStorage:
    def __init__(self, base_dir: Path) -> None:
        if not base_dir.anchor:
            msg = "La ruta de los ficheros subidos (UPLOADS_DIR) tiene que ser absoluta."
            raise ValueError(msg)
        self._base = base_dir

    async def save(self, key: FileKey, content: bytes) -> None:
        await asyncio.to_thread(self._save, self._path(key), content)

    async def read(self, key: FileKey) -> bytes:
        return await asyncio.to_thread(self._read, self._path(key))

    async def exists(self, key: FileKey) -> bool:
        return await asyncio.to_thread(self._path(key).is_file)

    async def delete(self, key: FileKey) -> None:
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)

    async def delete_account(self, tenant_id: TenantId) -> None:
        # Reconstruido desde su tipo, como en ``_path``: nunca sale de la base.
        await asyncio.to_thread(self._delete_folder, self._base / str(UUID(str(tenant_id))))

    async def sweep(self, namespace: FileNamespace, older_than: datetime) -> SweepResult:
        return await asyncio.to_thread(self._sweep, namespace, older_than.timestamp())

    def _path(self, key: FileKey) -> Path:
        # Se reconstruyen desde su tipo: un str con forma de UUID que no lo sea,
        # o un espacio de nombres inventado, no llega a formar una ruta.
        tenant = UUID(str(key.tenant_id))
        file_id = UUID(str(key.file_id))
        namespace = FileNamespace(key.namespace)
        path = self._base / str(tenant) / namespace.value / str(file_id)
        # Comprobación léxica, sin tocar el disco: resolve() consulta el sistema
        # de ficheros y, en Windows, devuelve otra forma de la ruta
        # (``\\?\C:\…``) si otra subida está creando la carpeta a la vez.
        if not _normalized(path).is_relative_to(_normalized(self._base)):  # pragma: no cover
            msg = "La ruta del fichero sale del directorio de subidas."
            raise ValueError(msg)
        return path

    @staticmethod
    def _save(path: Path, content: bytes) -> None:
        path.parent.mkdir(mode=_DIRECTORY_MODE, parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".subida-")
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                msg = "Ya hay un fichero guardado con esa clave."
                raise StoredFileAlreadyExistsError(msg) from None
        finally:
            Path(temporary).unlink(missing_ok=True)
        _sync_directory(path.parent)

    @staticmethod
    def _delete_folder(folder: Path) -> None:
        try:
            shutil.rmtree(folder)
        except FileNotFoundError:
            # No tenía ficheros, o el barrido de fotos ha borrado uno entre medias.
            if folder.exists():
                raise

    def _sweep(self, namespace: FileNamespace, cutoff: float) -> SweepResult:
        removed = failed = 0
        # Con ``*`` entran también los temporales, que empiezan por punto.
        for path in self._base.glob(f"*/{namespace.value}/*"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except FileNotFoundError:
                # Lo ha borrado la ingesta entre medias: es lo que se buscaba.
                continue
            except OSError:
                failed += 1
        return SweepResult(removed, failed)

    @staticmethod
    def _read(path: Path) -> bytes:
        try:
            return path.read_bytes()
        except FileNotFoundError:
            msg = "No hay ningún fichero guardado con esa clave."
            raise StoredFileNotFoundError(msg) from None


def _normalized(path: Path) -> Path:
    """La ruta sin ``.`` ni ``..``, resuelta solo sobre el texto."""
    return Path(os.path.normpath(path))


def _sync_directory(directory: Path) -> None:
    """Vuelca a disco la entrada del directorio: sin esto, un corte puede perder el nombre."""
    if os.name == "nt":  # pragma: no cover - Windows no abre directorios con os.open
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
