"""Posible duplicado: mismo emisor, número y fecha que otro documento (RF-IN-05).

El mismo PDF ya lo impide su hash (RF-IN-07). Esto es la misma factura en otro
fichero: la foto del papel y el PDF que llegó después por email.
"""

from hashlib import sha256
from typing import Final

from kapataz.domain.customers.tax_id import domestic_tax_id
from kapataz.domain.documents.extraction import Extraction

_SEPARATOR: Final = "|"


def duplicate_key(extraction: Extraction) -> str | None:
    """Lo que comparten dos documentos iguales; None si falta el emisor, el número o la fecha.

    El emisor es su NIF y, si no se ha leído, su nombre. El nombre y el número
    se comparan sin espacios ni mayúsculas. Es un hash para no guardar otra vez
    datos personales y para que el índice sea de tamaño fijo. La migración 0031
    lo calcula en SQL para los documentos que ya había: si cambia, hay que
    recalcularlo.
    """
    issuer = extraction.issuer
    number, issued = extraction.number.value, extraction.issue_date.value
    if issuer.tax_id.value is not None:
        who = domestic_tax_id(issuer.tax_id.value)
    else:
        who = _squashed(issuer.name.value)
    if not who or not _squashed(number) or issued is None:
        return None
    raw = _SEPARATOR.join((who, _squashed(number), issued.isoformat()))
    return sha256(raw.encode()).hexdigest()


def _squashed(value: str | None) -> str:
    return "" if value is None else "".join(value.split()).lower()
