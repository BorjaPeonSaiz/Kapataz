"""El libro de facturas emitidas que se lleva la gestoría (RF-FA-09, ``docs/08`` §11.2).

Solo las emitidas con la app, por fecha de expedición: ni borradores ni el
histórico importado. Los datos del cliente son los de la factura, no los de hoy.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Protocol

from kapataz.application.ports.billing_queries import DateRange
from kapataz.domain.billing.codes import CorrectionType, InvoiceType
from kapataz.domain.billing.invoiced import NetInvoiced, net_invoiced
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.billing.quantity import Percentage
from kapataz.domain.billing.tax import TaxRate


class InvoiceBookFormat(StrEnum):
    XLSX = "xlsx"
    CSV = "csv"


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceBookEntry:
    """Una factura del libro, con sus importes guardados.

    ``tax_rate`` es None con inversión del sujeto pasivo. ``rectified`` (base y
    cuota) y ``rectified_withholding`` son lo que sustituye una rectificativa por
    sustitución; None en cualquier otra.
    """

    number: DocumentNumber
    issue_date: date
    operation_date: date | None
    invoice_type: InvoiceType
    customer_tax_id: str = field(repr=False)
    customer_name: str = field(repr=False)
    description: str = field(repr=False)
    base: Money
    tax_rate: TaxRate | None
    tax: Money
    withholding_rate: Percentage | None
    withholding: Money
    total: Money
    rectifies: tuple[DocumentNumber, ...] = ()
    correction_type: CorrectionType | None = None
    rectified: tuple[Money, Money] | None = None
    rectified_withholding: Money | None = None

    @property
    def is_reverse_charge(self) -> bool:
        return self.tax_rate is None

    @property
    def net(self) -> NetInvoiced:
        """Lo que aporta a lo facturado, con la regla del dominio (ADR-017)."""
        return net_invoiced(self.base, self.tax, self.rectified)

    @property
    def net_withholding(self) -> Money:
        if self.rectified_withholding is None:
            return self.withholding
        return self.withholding - self.rectified_withholding


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceBookTotals:
    """Lo facturado: una rectificativa por sustitución suma solo la diferencia (ADR-017)."""

    base: Money
    tax: Money
    withholding: Money

    @property
    def total(self) -> Money:
        return self.base + self.tax


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceBook:
    """``created_at`` es la hora a la que se genera, para los metadatos del fichero."""

    period: DateRange
    entries: tuple[InvoiceBookEntry, ...]
    totals: InvoiceBookTotals
    is_demo: bool
    created_at: datetime


class InvoiceBookReader(Protocol):
    async def entries(self, period: DateRange, *, limit: int) -> tuple[InvoiceBookEntry, ...]:
        """Las emitidas en el periodo, por fecha y número, como mucho ``limit``."""
        ...


class InvoiceBookWriter(Protocol):
    async def write(self, book: InvoiceBook, wanted: InvoiceBookFormat) -> bytes: ...
