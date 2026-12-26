"""Importe en euros tal como lo lee el usuario, en español de España (RNF-11).

Una sola definición para todo el backend que enseña importes: los motivos de
revisión de un documento y las cifras del chat. Sigue la norma de CLDR para
es-ES, la misma de ``Intl.NumberFormat("es-ES")`` en el frontend
(``frontend/src/lib/format.ts``) y de la RAE: los millares se agrupan con punto
solo a partir de cinco cifras enteras. «1300,00 €» y «13.000,00 €».

Lo separa del símbolo un espacio normal, no el espacio duro que pone
``Intl``: quien lee estas cifras (la comprobación de cifras del chat,
``application/agent/figures.py``) admite los dos.
"""

from decimal import Decimal
from typing import Final

from kapataz.domain.billing.money import Money
from kapataz.domain.documents.unit_price import UnitPrice

# Desde cinco cifras enteras (CLDR es-ES, «minimumGroupingDigits» = 2).
_MIN_GROUPED: Final = 10_000


def format_euros(amount: Money) -> str:
    """«1300,00 €», «13.000,00 €», «-0,50 €»."""
    sign = "-" if amount.is_negative() else ""
    units, cents = f"{abs(amount.amount):.2f}".split(".")
    return f"{sign}{_grouped(units)},{cents} €"


def format_unit_price(price: UnitPrice) -> str:
    """Un precio de compra, con los decimales que tenga a partir de dos: «0,1234 €», «10,00 €»."""
    sign = "-" if price.is_negative() else ""
    units, decimals = str(price).removeprefix("-").split(".")
    return f"{sign}{_grouped(units)},{decimals} €"


def format_decimal(value: Decimal) -> str:
    """Una cantidad o un porcentaje, sin ceros de más: «24», «2,125», «12.000,5»."""
    sign = "-" if value < 0 else ""
    units, _, decimals = f"{abs(value):f}".partition(".")
    decimals = decimals.rstrip("0")
    return f"{sign}{_grouped(units)}{',' if decimals else ''}{decimals}"


def _grouped(units: str) -> str:
    return f"{int(units):,}".replace(",", ".") if int(units) >= _MIN_GROUPED else units
