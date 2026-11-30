"""Único conversor entre ``Money`` y lo que guarda la base de datos (ADR-009).

Ningún otro sitio del código convierte importes: las tablas declaran sus
columnas de importe con ``Cents`` y los repositorios reciben y devuelven
``Money``. Nunca pasa por ``float``.

Hay dos formas guardadas: céntimos en ``INTEGER`` en las columnas de importe y,
en ``extraction_fields``, donde un campo puede ser de cualquier tipo, el texto
canónico con dos decimales y punto (``-1234.50``; ADR-017).
"""

import re
from decimal import Decimal
from typing import override

from sqlalchemy import Dialect, Integer
from sqlalchemy.types import TypeDecorator

from kapataz.domain.billing.money import Money


def money_to_cents(money: Money) -> int:
    """Céntimos exactos: ``Money`` tiene siempre dos decimales, así que no hay redondeo."""
    cents = money.amount.scaleb(2)
    if cents != cents.to_integral_value():  # pragma: no cover - Money lo impide
        msg = "Un importe con más de dos decimales no se guarda."
        raise ValueError(msg)
    return int(cents)


def cents_to_money(cents: int) -> Money:
    if type(cents) is not int:
        msg = f"Los céntimos son un entero, no {type(cents).__name__}."
        raise TypeError(msg)
    return Money(Decimal(cents).scaleb(-2))


# Texto canónico: signo opcional, parte entera sin ceros a la izquierda y
# siempre dos decimales. Es lo que da str(Money.amount), que Money normaliza.
_MONEY_TEXT = re.compile(r"^-?(0|[1-9][0-9]{0,7})\.[0-9]{2}$")


def money_to_text(money: Money) -> str:
    """Texto canónico de un importe: ``Money`` ya lo trae con dos decimales."""
    return str(money.amount)


def text_to_money(text: str) -> Money:
    """Importe desde su texto canónico; cualquier otra forma es un dato corrupto."""
    if not _MONEY_TEXT.fullmatch(text) or text == "-0.00":
        msg = "El texto no es un importe canónico con dos decimales y punto."
        raise ValueError(msg)
    return Money(Decimal(text))


class Cents(TypeDecorator[Money]):
    """Columna ``INTEGER`` de céntimos que en Python es ``Money``."""

    impl = Integer
    cache_ok = True

    @override
    def process_bind_param(self, value: object, dialect: Dialect) -> int | None:
        del dialect
        if value is None:
            return None
        if not isinstance(value, Money):
            msg = f"Una columna de importe solo admite Money, no {type(value).__name__}."
            raise TypeError(msg)
        return money_to_cents(value)

    @override
    def process_result_value(self, value: int | None, dialect: Dialect) -> Money | None:
        del dialect
        return None if value is None else cents_to_money(value)
