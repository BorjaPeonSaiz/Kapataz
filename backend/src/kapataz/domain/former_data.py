"""Datos anteriores que se siguen ocultando a Claude (S10-54).

Son de un cliente, de un proveedor o del propio profesional. Al corregir una
ficha, fusionar dos o cambiar «Mis datos», lo que deja de estar registrado puede
seguir en una conversación o en un documento. Se guarda solo para el diccionario
de seudónimos (RN-11, ADR-030): no sale en ninguna pantalla.
"""

import unicodedata
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Protocol

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.customers.tax_id import domestic_tax_id
from kapataz.domain.settings.iban import Iban, InvalidIbanError
from kapataz.domain.settings.phone_number import InvalidPhoneNumberError, PhoneNumber
from kapataz.domain.settings.professional import Professional

# Con menos, es un relleno («-», «x», «s/n»): taparlo en todos los textos solo estorba.
_MIN_LETTERS_OR_DIGITS: Final = 3


class FormerDataKind(StrEnum):
    NAME = "name"
    TAX_ID = "tax_id"
    ADDRESS = "address"
    # Solo del profesional.
    PHONE = "phone"
    EMAIL = "email"
    IBAN = "iban"


@dataclass(frozen=True, slots=True)
class FormerDatum:
    kind: FormerDataKind
    value: str = field(repr=False)

    def is_written_as(self, text: str) -> bool:
        """Si ``text`` es este dato, sin contar mayúsculas, tildes, espacios ni separadores."""
        match self.kind:
            case FormerDataKind.TAX_ID:
                return domestic_tax_id(text) == self.value
            case FormerDataKind.PHONE:
                return _phone(text) == self.value
            case FormerDataKind.EMAIL:
                return EmailAddress.normalize(text) == self.value
            case FormerDataKind.IBAN:
                return _iban(text) == self.value
            case FormerDataKind.NAME | FormerDataKind.ADDRESS:
                return _plain(text) == _plain(self.value)

    @property
    def identifies_someone(self) -> bool:
        """Falso para un relleno y para un NIF sin cifras, que es un rótulo leído como valor."""
        if self.kind is FormerDataKind.TAX_ID and not any(char.isdigit() for char in self.value):
            return False
        return sum(char.isalnum() for char in self.value) >= _MIN_LETTERS_OR_DIGITS


class PartyData(Protocol):
    """Lo que tienen en común ``Customer``, ``Supplier`` y ``Professional``."""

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
    return _no_longer_in((*earlier, *party_data(before)), party_data(after))


def replaced_professional_data(
    before: Professional, after: Professional
) -> tuple[FormerDatum, ...]:
    """Como ``replaced_data``, con el nombre comercial, el teléfono, el email y el IBAN."""
    return _no_longer_in(professional_data(before), professional_data(after))


def party_data(party: PartyData) -> tuple[FormerDatum, ...]:
    return _data(
        (FormerDataKind.NAME, party.name),
        (FormerDataKind.TAX_ID, party.tax_id),
        (FormerDataKind.ADDRESS, party.address),
    )


def professional_data(professional: Professional) -> tuple[FormerDatum, ...]:
    """El nombre comercial es otro nombre: si pasa a ser la razón social, no es anterior."""
    return party_data(professional) + _data(
        (FormerDataKind.NAME, professional.trade_name),
        (FormerDataKind.PHONE, professional.phone),
        (FormerDataKind.EMAIL, professional.email),
        (FormerDataKind.IBAN, professional.iban),
    )


def _data(*values: tuple[FormerDataKind, object | None]) -> tuple[FormerDatum, ...]:
    return tuple(FormerDatum(kind, str(value)) for kind, value in values if value is not None)


def _no_longer_in(
    data: Iterable[FormerDatum], current: Collection[FormerDatum]
) -> tuple[FormerDatum, ...]:
    return tuple(
        datum
        for datum in dict.fromkeys(data)
        if datum.identifies_someone
        and not any(datum.kind is now.kind and now.is_written_as(datum.value) for now in current)
    )


def _phone(text: str) -> str | None:
    try:
        return str(PhoneNumber.parse(text))
    except InvalidPhoneNumberError:
        return None


def _iban(text: str) -> str | None:
    try:
        return str(Iban.parse(text))
    except InvalidIbanError:
        return None


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", " ".join(text.split()))
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()
