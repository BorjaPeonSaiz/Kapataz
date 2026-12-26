"""Objeto de valor ContentHash: huella del fichero importado (RF-IN-07)."""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Self

from kapataz.domain.documents.errors import InvalidSourceDocumentError

_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class ContentHash:
    """SHA-256 de los bytes del fichero, en hexadecimal en minúsculas.

    Es de los bytes tal cual se subieron, no del texto extraído: dos PDF con el
    mismo texto y distinta maquetación son documentos distintos, y el mismo PDF
    subido dos veces es el mismo aunque el OCR lo lea distinto cada vez. Solo se
    admite la forma canónica para que la restricción única de la base de datos
    (cuenta, hash) no deje pasar el mismo hash en mayúsculas.
    """

    value: str

    def __post_init__(self) -> None:
        if not _SHA256_HEX.fullmatch(self.value):
            msg = "El hash de contenido es un SHA-256 en hexadecimal en minúsculas."
            raise InvalidSourceDocumentError(msg)

    @classmethod
    def of(cls, content: bytes) -> Self:
        return cls(hashlib.sha256(content).hexdigest())

    @classmethod
    def of_photos(cls, photos: Sequence[bytes]) -> Self:
        """Huella de un documento de fotos (ADR-010): la de sus fotos, en orden.

        El SHA-256 de la concatenación de los SHA-256 de cada foto: las mismas
        fotos en otro orden son otro documento, y unir los bytes sin más no
        distinguiría dónde acaba cada foto.
        """
        if not photos:
            raise InvalidSourceDocumentError("Un documento de fotos lleva al menos una.")
        digests = b"".join(hashlib.sha256(photo).digest() for photo in photos)
        return cls(hashlib.sha256(digests).hexdigest())

    def __str__(self) -> str:
        return self.value
