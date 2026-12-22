"""TmpfsAudioStore: el audio dictado mientras espera, en memoria (D3, A-06, T-45).

En el servidor, ``VOICE_AUDIO_DIR`` es un tmpfs que comparten la api y
``kapataz-voz`` (fase 2.3): un fallo o un reinicio nunca dejan voz en disco,
en el WAL ni en las copias. La ruta de un audio es ``<base>/<id>.wav``, con el
id de la transcripción, un UUID que genera la app: nada del usuario forma la
ruta.

Escritura: en un temporal del mismo directorio y ``os.replace`` al nombre
final, así el worker nunca lee un audio a medias. Sin ``fsync``: en un tmpfs
no hay disco al que volcar, y el audio no tiene que sobrevivir a un reinicio.
Permisos 0600: solo lo lee el usuario de la app.

El barrido compara la hora de modificación del fichero con la que da el
``Clock``; la del sistema de ficheros es la del reloj real, y la del ``Clock``
también lo es fuera de las pruebas.
"""

import asyncio
import os
import tempfile
from datetime import datetime
from pathlib import Path
from uuid import UUID

from kapataz.application.ports.speech import StoredAudioNotFoundError
from kapataz.domain.speech.ids import TranscriptionId

_SUFFIX = ".wav"
_TEMPORARY_PREFIX = ".audio-"
_DIRECTORY_MODE = 0o700


class TmpfsAudioStore:
    def __init__(self, base_dir: Path) -> None:
        if not base_dir.anchor:
            msg = "La ruta del audio (VOICE_AUDIO_DIR) tiene que ser absoluta."
            raise ValueError(msg)
        self._base = base_dir

    async def save(self, transcription_id: TranscriptionId, content: bytes) -> None:
        await asyncio.to_thread(self._save, self._path(transcription_id), content)

    async def read(self, transcription_id: TranscriptionId) -> bytes:
        return await asyncio.to_thread(self._read, self._path(transcription_id))

    async def delete(self, transcription_id: TranscriptionId) -> None:
        await asyncio.to_thread(self._path(transcription_id).unlink, missing_ok=True)

    async def sweep(self, older_than: datetime) -> int:
        return await asyncio.to_thread(self._sweep, older_than.timestamp())

    def _path(self, transcription_id: TranscriptionId) -> Path:
        # Se reconstruye desde el UUID: un str que no lo sea no forma una ruta.
        return self._base / f"{UUID(str(transcription_id))}{_SUFFIX}"

    def _save(self, path: Path, content: bytes) -> None:
        path.parent.mkdir(mode=_DIRECTORY_MODE, parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=_TEMPORARY_PREFIX)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
            Path(temporary).replace(path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    @staticmethod
    def _read(path: Path) -> bytes:
        try:
            return path.read_bytes()
        except FileNotFoundError:
            msg = "No hay audio para esa transcripción."
            raise StoredAudioNotFoundError(msg) from None

    def _sweep(self, cutoff: float) -> int:
        if not self._base.is_dir():
            return 0
        removed = 0
        for path in self._base.iterdir():
            # Solo lo que escribe este almacén: audios y temporales a medias.
            if not (path.suffix == _SUFFIX or path.name.startswith(_TEMPORARY_PREFIX)):
                continue
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except FileNotFoundError:
                continue
        return removed
