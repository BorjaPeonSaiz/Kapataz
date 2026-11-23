"""Objeto de valor ContentHash: huella del fichero importado (RF-IN-07)."""

import hashlib
import re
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

    def __str__(self) -> str:
        return self.value
