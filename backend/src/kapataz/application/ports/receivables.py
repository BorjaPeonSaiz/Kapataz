"""Listado de facturas de la app con su saldo (RF-FA-06, RF-FA-14, ``docs/08`` §7).

Solo las de la app: del histórico importado no se sabe qué se ha cobrado. El
saldo es el del grupo (ADR-037) y lo lleva la factura más antigua sin sustituir
(``InvoiceListItem.carries_balance``); los filtros de cobro devuelven solo
esas, para no contar dos veces la misma deuda.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Final, Protocol

from kapataz.domain.billing.balance import InvoiceBalance
from kapataz.domain.billing.codes import BillingPhase, InvoiceStatus
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.customers.model import CustomerId

# Longitud máxima de la búsqueda del listado (número o cliente).
MAX_INVOICE_SEARCH_LENGTH: Final = 100


class InvoiceFilter(StrEnum):
    """Los botones del filtro. ``UNPAID`` incluye las cobradas en parte y las vencidas."""

    ALL = "all"
    DRAFT = "draft"
    UNPAID = "unpaid"
    OVERDUE = "overdue"
    PAID = "paid"
    REFUND_DUE = "refund_due"


@dataclass(frozen=True, slots=True)
class InvoiceCursor:
    """Posición en el listado: borradores primero y, dentro, de la más reciente a la más antigua.

    ``at`` es la hora de creación de un borrador o la de emisión de una emitida.
    """

    status: InvoiceStatus
    at: datetime
    id: InvoiceId


@dataclass(frozen=True, slots=True)
class InvoiceReference:
    """Otra factura, para enlazarla."""

    id: InvoiceId
    number: DocumentNumber


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceListItem:
    """Una factura o un borrador en el listado.

    ``total`` es None en un borrador al que le faltan datos para decidir el IVA.
    ``balance`` es None en un borrador y en una factura sustituida.
    ``balance_of`` es la que lleva el saldo, si no es ella misma.
    ``rectified``: la corrige una rectificativa emitida por diferencias.
    """

    id: InvoiceId
    status: InvoiceStatus
    is_corrective: bool
    phase: BillingPhase | None
    number: DocumentNumber | None
    customer_id: CustomerId
    customer_name: str = field(repr=False)
    description: str | None = field(repr=False)
    issue_date: date | None
    due_date: date | None
    total: Money | None
    balance: InvoiceBalance | None
    balance_of: InvoiceReference | None
    substituted_by: InvoiceReference | None
    rectified: bool
    sorted_at: datetime

    @property
    def carries_balance(self) -> bool:
        return self.balance is not None and self.balance_of is None

    @property
    def cursor(self) -> InvoiceCursor:
        return InvoiceCursor(self.status, self.sorted_at, self.id)


@dataclass(frozen=True, slots=True)
class OverdueSummary:
    """Cuántas deudas han vencido y cuánto suma lo vencido, no el total de las facturas."""

    count: int
    amount: Money


class Receivables(Protocol):
    """``today`` es siempre la fecha en España, del ``Clock`` de quien llama."""

    async def page(
        self,
        *,
        wanted: InvoiceFilter,
        search: str | None,
        after: InvoiceCursor | None,
        limit: int,
        today: date,
    ) -> tuple[InvoiceListItem, ...]: ...

    async def counts(self, *, search: str | None, today: date) -> Mapping[InvoiceFilter, int]: ...

    async def overdue(self, *, today: date) -> OverdueSummary: ...
