"""Las fotos de un documento, juntas en un fichero hasta convertirlas (RF-IN-10, ADR-010).

Formato propio y mínimo, que solo escribe y lee la app: la marca ``KZFOTOS1``,
el número de fotos (un byte), la longitud de cada una (4 bytes, big endian) y
las fotos seguidas, en el orden de las hojas. Así un documento de fotos tiene
un solo fichero, que se guarda de forma atómica y se borra de una vez.

Lo escribe la app con fotos ya comprobadas; aun así, leerlo comprueba que
cuadra y lanza ``ValueError`` si no.
"""

import struct
from collections.abc import Sequence
from typing import Final

from kapataz.domain.documents.source_document import MAX_PHOTOS_PER_DOCUMENT

MAGIC: Final = b"KZFOTOS1"
_LENGTH = struct.Struct(">I")


def pack_photos(photos: Sequence[bytes]) -> bytes:
    if not 1 <= len(photos) <= MAX_PHOTOS_PER_DOCUMENT:
        msg = f"Un documento lleva de 1 a {MAX_PHOTOS_PER_DOCUMENT} fotos."
        raise ValueError(msg)
    if any(not photo for photo in photos):
        msg = "Una foto vacía no es una foto."
        raise ValueError(msg)
    header = bytes([len(photos)]) + b"".join(_LENGTH.pack(len(photo)) for photo in photos)
    return MAGIC + header + b"".join(photos)


def unpack_photos(data: bytes) -> tuple[bytes, ...]:
    if not data.startswith(MAGIC) or len(data) <= len(MAGIC):
        msg = "No es un fichero de fotos."
        raise ValueError(msg)
    count = data[len(MAGIC)]
    if not 1 <= count <= MAX_PHOTOS_PER_DOCUMENT:
        msg = "Número de fotos fuera de rango."
        raise ValueError(msg)
    offset = len(MAGIC) + 1
    end_of_header = offset + count * _LENGTH.size
    if len(data) < end_of_header:
        msg = "Cabecera incompleta."
        raise ValueError(msg)
    lengths = [_LENGTH.unpack_from(data, offset + i * _LENGTH.size)[0] for i in range(count)]
    if 0 in lengths or end_of_header + sum(lengths) != len(data):
        msg = "Las longitudes no cuadran con el fichero."
        raise ValueError(msg)
    photos = []
    position = end_of_header
    for length in lengths:
        photos.append(data[position : position + length])
        position += length
    return tuple(photos)
