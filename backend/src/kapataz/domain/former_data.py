"""Datos anteriores de un cliente o de un proveedor, que se siguen ocultando a Claude (S10-54).

Al corregir una ficha o fusionar dos, el nombre, el NIF y el domicilio que dejan
de estar registrados pueden seguir en una conversación o en un documento. Se
guardan solo para el diccionario de seudónimos (RN-11, ADR-030): no salen en
ninguna pantalla.
"""

import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Protocol

from kapataz.domain.customers.tax_id import domestic_tax_id

# Con menos, es un relleno («-», «x», «s/n»): taparlo en todos los textos solo estorba.
_MIN_LETTERS_OR_DIGITS: Final = 3


class FormerDataKind(StrEnum):
    NAME = "name"
    TAX_ID = "tax_id"
    ADDRESS = "address"


@dataclass(frozen=True, slots=True)
class FormerDatum:
    kind: FormerDataKind
    value: str = field(repr=False)

    def is_written_as(self, text: str) -> bool:
        """Si ``text`` es este dato, sin contar mayúsculas, tildes, espacios ni separadores."""
        if self.kind is FormerDataKind.TAX_ID:
            return domestic_tax_id(text) == self.value
        return _plain(text) == _plain(self.value)

    @property
    def identifies_someone(self) -> bool:
        """Falso para un relleno y para un NIF sin cifras, que es un rótulo leído como valor."""
        if self.kind is FormerDataKind.TAX_ID and not any(char.isdigit() for char in self.value):
            return False
        return sum(char.isalnum() for char in self.value) >= _MIN_LETTERS_OR_DIGITS


class PartyData(Protocol):
    """Lo que tienen en común ``Customer`` y ``Supplier``."""

    @property
    def name(self) -> str: ...

    @property
    def tax_id(self) -> object | None: ...

    @property
    def address(self) -> str | None: ...


def replaced_data(
    before: PartyData, after: PartyData, *, earlier: Iterable[FormerDatum] = ()
) -> tuple[FormerDatum, ...]:
    """Lo que tenía ``before``, con sus datos ``earlier``, y ya no tiene ``after``.

    Sin lo que solo cambia en mayúsculas, tildes o espacios: el dato de ahora ya lo tapa.
    """
    current = party_data(after)
    return tuple(
        datum
        for datum in dict.fromkeys((*earlier, *party_data(before)))
        if datum.identifies_someone
        and not any(datum.kind is now.kind and now.is_written_as(datum.value) for now in current)
    )


def party_data(party: PartyData) -> tuple[FormerDatum, ...]:
    values = (
        (FormerDataKind.NAME, party.name),
        (FormerDataKind.TAX_ID, party.tax_id),
        (FormerDataKind.ADDRESS, party.address),
    )
    return tuple(FormerDatum(kind, str(value)) for kind, value in values if value is not None)


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", " ".join(text.split()))
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()
