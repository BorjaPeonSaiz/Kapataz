"""Objeto de valor LineItem: una línea con precio de una factura."""

from dataclasses import dataclass
from decimal import Decimal

from kapataz.domain.billing.calculation import line_base
from kapataz.domain.billing.codes import LineOrigin
from kapataz.domain.billing.errors import InvalidLineItemError
from kapataz.domain.billing.ids import InvoiceId, QuoteLineId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.catalog.model import MAX_UNIT_LENGTH, is_unit_text
from kapataz.domain.text import is_trimmed

MAX_LINE_DESCRIPTION_LENGTH = 1000


@dataclass(frozen=True, slots=True)
class RectifiedLine:
    """Línea de una factura emitida que corrige otra de una rectificativa (RN-F-03)."""

    invoice_id: InvoiceId
    position: int

    def __post_init__(self) -> None:
        if self.position < 1:
            raise InvalidLineItemError("Las líneas de una factura se numeran desde 1.")


@dataclass(frozen=True, slots=True)
class LineItem:
    """Concepto concreto con cantidad y precio dentro de una factura.

    - ``is_material`` cuenta para el límite del 40 % de material (RN-F-13).
    - ``outside_works`` marca lo que no forma parte de la obra (muebles o
      electrodomésticos que solo se venden): va al 21 % en otra factura.
    - ``origin`` es None si la factura no sale de un presupuesto. Si sale,
      distingue lo presupuestado (``QUOTE``, con la línea del presupuesto en
      ``quote_line_id``), el trabajo adicional y la resta de una factura
      anterior en la fase final (``PRIOR_INVOICE``, RN-F-12).
    - ``unit`` es la que se imprime («ud», «m2», «h»), como en el presupuesto;
      puede faltar.
    - ``rectifies`` es, en una rectificativa por diferencias, la línea que
      corrige. Con ella, una segunda corrección sabe lo que ya se ajustó.
    - ``corrected_quantity`` es, en esa diferencia, la cantidad con la que
      queda la línea corregida (cero si el trabajo no se hizo). Con ella se
      sabe lo certificado de cada línea del presupuesto (RN-F-11). Falta en la
      de un anticipo, que se corrige por el importe cobrado.
    """

    description: str
    quantity: Quantity
    unit_price: Money
    discount: Percentage | None = None
    is_material: bool = False
    outside_works: bool = False
    origin: LineOrigin | None = None
    quote_line_id: QuoteLineId | None = None
    prior_invoice_id: InvoiceId | None = None
    unit: str | None = None
    rectifies: RectifiedLine | None = None
    corrected_quantity: Decimal | None = None

    def __post_init__(self) -> None:
        _check_description(self.description)
        if self.is_material and self.outside_works:
            msg = "Una línea fuera de la obra no puede ser material de la obra."
            raise InvalidLineItemError(msg)
        if self.unit is not None and not is_unit_text(self.unit):
            msg = f"La unidad no puede estar vacía ni pasar de {MAX_UNIT_LENGTH} caracteres."
            raise InvalidLineItemError(msg)
        if (self.origin is LineOrigin.QUOTE) != (self.quote_line_id is not None):
            msg = "Solo una línea del presupuesto, y siempre, cita su línea de presupuesto."
            raise InvalidLineItemError(msg)
        if (self.origin is LineOrigin.PRIOR_INVOICE) != (self.prior_invoice_id is not None):
            msg = "Solo una línea que resta una factura anterior, y siempre, la cita."
            raise InvalidLineItemError(msg)
        if self.origin is LineOrigin.PRIOR_INVOICE:
            _check_single_amount(self)
            if self.unit_price.is_positive():
                raise InvalidLineItemError("La resta de una factura anterior no suma.")
        if self.rectifies is not None:
            if self.origin is not None:
                msg = "Una diferencia corrige una línea; no viene del presupuesto."
                raise InvalidLineItemError(msg)
            _check_single_amount(self)
        if self.corrected_quantity is not None:
            _check_corrected_quantity(self.corrected_quantity, rectifies=self.rectifies)
        # Una base que pasa del máximo de Money se rechaza al crear la línea.
        _ = self.base

    @property
    def base(self) -> Money:
        return line_base(self.quantity, self.unit_price, self.discount)

    @property
    def priced_base(self) -> Money | None:
        """La base, que en una factura siempre existe (ver ``WorksLine``)."""
        return self.base

    @property
    def counts_for_works(self) -> bool:
        """Si la línea forma parte de la obra para calcular el 40 % (RN-F-13)."""
        return not self.outside_works and self.origin is not LineOrigin.PRIOR_INVOICE

    @property
    def is_additional_work(self) -> bool:
        return self.origin is LineOrigin.ADDITIONAL


def _check_description(description: str) -> None:
    if not is_trimmed(description):
        raise InvalidLineItemError("Una línea necesita una descripción sin espacios sobrantes.")
    if len(description) > MAX_LINE_DESCRIPTION_LENGTH:
        msg = f"La descripción de una línea admite {MAX_LINE_DESCRIPTION_LENGTH} caracteres."
        raise InvalidLineItemError(msg)


def _check_corrected_quantity(quantity: Decimal, *, rectifies: RectifiedLine | None) -> None:
    if rectifies is None:
        msg = "Solo la diferencia de una línea dice con qué cantidad queda esa línea."
        raise InvalidLineItemError(msg)
    # Cero es «no realizado»; si no, tiene que ser una cantidad válida.
    if quantity != 0:
        Quantity(quantity)


def _check_single_amount(line: LineItem) -> None:
    # La resta de una factura anterior o la diferencia de una línea es una
    # base: una unidad a ese precio, sin descuento ni marcas de obra que
    # alteren el 40 %.
    if (
        line.quantity != Quantity.one()
        or line.discount is not None
        or line.is_material
        or line.outside_works
        or line.unit is not None
    ):
        msg = "Una resta o una diferencia es una unidad a su precio, sin más."
        raise InvalidLineItemError(msg)
