"""Lo facturado: lo que aporta cada factura y su suma (ADR-017, RF-CO-04, RN-02).

Lo que aporta una factura a lo facturado (su importe neto):

- emitida ordinaria o histórica: su base y su cuota;
- rectificativa por diferencias: su base y su cuota, que ya son la
  diferencia (pueden ser negativas);
- rectificativa por sustitución: su base y su cuota (el contenido correcto)
  menos lo que sustituye (``CorrectiveInvoice.rectified_totals``).

La rectificativa cuenta en la fecha y el cliente de la rectificativa, que es
el documento que lo cambia; agrupar es cosa de quien suma.

La regla vive aquí, y no en las consultas, porque la usan dos caminos: el
agregado (``Invoice.net_invoiced``) y las consultas de lectura, que leen los
importes ya guardados sin reconstruir cada factura. Así los dos restan igual.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Self

from kapataz.domain.billing.money import Money, sum_money


@dataclass(frozen=True, slots=True)
class NetInvoiced:
    """Base y cuota que aporta una factura a lo facturado, ya neta."""

    base: Money
    tax: Money

    @property
    def total(self) -> Money:
        """Base más cuota, como ``TaxBreakdown.total``: sin retención ni garantía."""
        return self.base + self.tax


def net_invoiced(base: Money, tax: Money, rectified: tuple[Money, Money] | None) -> NetInvoiced:
    """Lo que aporta una factura con esa base y esa cuota.

    ``rectified`` es la base y la cuota que sustituye una rectificativa por
    sustitución (``CorrectiveInvoice.rectified_totals``) y None en cualquier
    otra factura, también en la rectificativa por diferencias, cuyas líneas ya
    son la diferencia. Se pasa como par para que no quepa restar la base sin
    la cuota.
    """
    if rectified is None:
        return NetInvoiced(base, tax)
    rectified_base, rectified_tax = rectified
    return NetInvoiced(base - rectified_base, tax - rectified_tax)


@dataclass(frozen=True, slots=True)
class InvoicedAmounts:
    """Base, cuota y total (base + cuota) facturados, y de cuántos documentos salen."""

    base: Money
    tax: Money
    document_count: int

    def __post_init__(self) -> None:
        if self.document_count < 0:
            msg = "Una suma no sale de un número negativo de documentos."
            raise ValueError(msg)

    @property
    def total(self) -> Money:
        return self.base + self.tax

    @classmethod
    def zero(cls) -> Self:
        return cls(Money.zero(), Money.zero(), 0)


def add_up_invoiced(nets: Iterable[NetInvoiced]) -> InvoicedAmounts:
    """Suma exacta de lo que aportan unas facturas; la suma vacía es cero.

    No trunca ni redondea: cada sumando ya es un ``Money`` (RN-03). Quien
    suma un periodo tiene que pasar todos sus documentos; una parte daría una
    cifra falsa (RN-02).
    """
    items = list(nets)
    return InvoicedAmounts(
        sum_money(item.base for item in items),
        sum_money(item.tax for item in items),
        len(items),
    )
