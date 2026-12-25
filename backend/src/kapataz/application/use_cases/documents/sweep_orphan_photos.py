"""Barrer las fotos que quedaron en disco sin convertir (RF-IN-10, ADR-010).

La ingesta borra las fotos al convertirlas o al dar el documento por fallido.
Esto recoge lo que se le escapa: las de una subida que se cortó antes de dar de
alta el documento, los ficheros a medio escribir y las que el disco no dejó
borrar. Llevan la ubicación GPS del móvil, así que se borran al pasar de un día.
Corre en el worker: si está parado, se barren cuando vuelve.

Si un documento sigue en la cola pasado ese tiempo, pierde sus fotos: la
ingesta lo deja en ``photo_invalid`` y el usuario puede volver a subirlas.
"""

from datetime import timedelta
from typing import Final

from kapataz.application.ports.file_storage import FileNamespace, FileSweepPort, SweepResult
from kapataz.domain.clock import Clock

PHOTO_LIFETIME: Final = timedelta(hours=24)


class SweepOrphanPhotos:
    def __init__(self, storage: FileSweepPort, clock: Clock) -> None:
        self._storage = storage
        self._clock = clock

    async def execute(self) -> SweepResult:
        return await self._storage.sweep(
            FileNamespace.SOURCE_PHOTOS, self._clock.now() - PHOTO_LIFETIME
        )
