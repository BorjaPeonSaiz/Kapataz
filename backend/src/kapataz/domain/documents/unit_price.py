"""Precio unitario impreso, con hasta cuatro decimales (ADR-036, R9b-04).

Los proveedores imprimen precios como 0,1234 €/m: en céntimos, el importe de la
línea dejaría de cuadrar y el precio de coste saldría mal. Lo que se factura y
lo que se presupuesta sigue en ``Money``, con dos decimales (ADR-009): aquí no
hay ningún importe, solo el precio que se multiplica por la cantidad.
"""

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Final, Self

from kapataz.domain.billing.errors import InvalidAmountError
from kapataz.domain.billing.money import CENT, MAX_ABS_AMOUNT, Money, round_half_up
from kapataz.domain.billing.quantity import Percentage, Quantity

UNIT_PRICE_DECIMALS: Final = 4
_STEP: Final = Decimal("0.0001")


@dataclass(frozen=True, slots=True, order=True)
class UnitPrice:
    """Precio de una unidad, en euros. Solo ``Decimal``, nunca ``float`` (RN-01).

    Como ``Money``, rechaza lo que no cabe en vez de redondearlo en silencio, y
    admite negativos: un abono puede imprimir el precio en negativo.
    """

    value: Decimal

    def __post_init__(self) -> None:
        if type(self.value) is not Decimal:
            msg = f"UnitPrice solo admite Decimal, no {type(self.value).__name__} (RN-01)."
            raise TypeError(msg)
        if not self.value.is_finite():
            raise InvalidAmountError("Un precio tiene que ser un número finito.")
        exponent = self.value.as_tuple().exponent
        if not isinstance(exponent, int) or exponent < -UNIT_PRICE_DECIMALS:
            msg = f"Un precio unitario tiene como mucho {UNIT_PRICE_DECIMALS} decimales."
            raise InvalidAmountError(msg)
        if abs(self.value) > MAX_ABS_AMOUNT:
            raise InvalidAmountError("El precio supera el máximo admitido.")
        # Sumar cero quita el signo de un «-0».
        object.__setattr__(self, "value", self.value.quantize(_STEP) + Decimal("0.0000"))

    @classmethod
    def of(cls, value: str) -> Self:
        """Atajo para literales: ``UnitPrice.of("0.1234")``. Nunca recibe un float."""
        return cls(Decimal(value))

    @classmethod
    def round(cls, value: Fraction) -> Self:
        """Redondea a cuatro decimales, la mitad hacia fuera del cero (como RN-03)."""
        return cls(round_half_up(value, UNIT_PRICE_DECIMALS))

    @property
    def is_whole_cents(self) -> bool:
        return self.value == self.value.quantize(CENT)

    def to_money(self) -> Money:
        """El precio como ``Money``. Con más de dos decimales falla: no redondea."""
        if not self.is_whole_cents:
            raise InvalidAmountError("El precio tiene más de dos decimales.")
        return Money(self.value.quantize(CENT))

    def as_fraction(self) -> Fraction:
        return Fraction(self.value)

    def is_negative(self) -> bool:
        return self.value < 0

    def __str__(self) -> str:
        """Punto decimal, al menos dos decimales y sin ceros sobrantes: 10.00, 0.125, 0.1234."""
        if self.is_whole_cents:
            return f"{self.value:.2f}"
        return format(self.value.normalize(), "f")


def line_amount(quantity: Quantity, price: UnitPrice, discount: Percentage | None = None) -> Money:
    """Cantidad × precio × (1 − descuento), redondeado una vez a céntimos (RN-03)."""
    exact = quantity.as_fraction() * price.as_fraction()
    if discount is not None:
        exact *= 1 - discount.as_fraction()
    return Money.round(exact)
