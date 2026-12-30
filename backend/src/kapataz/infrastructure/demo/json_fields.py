"""Lectura con tipo de los JSON de los datos de ejemplo.

Lo leído es dato, nunca instrucción. Un campo con otra forma se rechaza
diciendo solo su nombre, porque su valor puede ser un dato personal. Los
importes son cadenas decimales: nunca ``float``.
"""

from datetime import date
from decimal import Decimal, InvalidOperation

from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage

type Json = dict[str, object]


class DemoDataError(Exception):
    """Los datos de ejemplo no están o no son los esperados. El mensaje no lleva datos."""


def money(value: object, where: str) -> Money | None:
    amount = decimal(value, where)
    return None if amount is None else Money(amount)


def percentage(value: object, where: str) -> Percentage | None:
    amount = decimal(value, where)
    return None if amount is None else Percentage(amount)


def decimal(value: object, where: str) -> Decimal | None:
    """Los importes de la verdad son cadenas decimales: nunca ``float``."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise shape(where)
    try:
        return Decimal(value)
    except InvalidOperation:
        raise shape(where) from None


def day(value: object, where: str) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(text(value, where))
    except ValueError:
        raise shape(where) from None


def flag(value: object, where: str) -> bool:
    if not isinstance(value, bool):
        raise shape(where)
    return value


def optional_text(value: object, where: str) -> str | None:
    return None if value is None else text(value, where)


def text(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise shape(where)
    return value


def mapping(value: object, where: str) -> Json:
    if not isinstance(value, dict):
        raise shape(where)
    return value


def mapping_or_empty(value: object, where: str) -> Json:
    return {} if value is None else mapping(value, where)


def items(value: object, where: str) -> list[object]:
    if not isinstance(value, list):
        raise shape(where)
    return value


def shape(where: str) -> DemoDataError:
    # Solo el nombre del campo: nunca su valor, que puede ser un dato personal.
    return DemoDataError(f"Los datos de ejemplo no tienen la forma esperada en {where}.")
