"""Guardar el borrador de factura que se edita (RF-FA-01; ``PUT /api/invoices/{id}/draft``).

Sustituye el contenido entero y vuelve a decidir el IVA de la obra (RN-F-13).
Sin evento: editar un borrador no es un hecho del registro (ADR-035).

Si la factura sale de un presupuesto, el cliente, el destinatario y la vivienda
son los suyos. Una línea que cita una del presupuesto sigue siendo
presupuestada aunque cambie; cualquier otra es trabajo adicional (RF-FA-12).

Solo edita facturas completas: los borradores de una fase y los de una
rectificativa tienen otras reglas.
"""

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.invoices.common import (
    InvoiceView,
    cited_version,
    draft_for_change,
    invoice_view,
    source_quote,
)
from kapataz.application.use_cases.quotes.common import QuoteLineNotFoundError, require_customer
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import BillingPhase, LineOrigin, RecipientType
from kapataz.domain.billing.errors import InvalidInvoiceError
from kapataz.domain.billing.ids import InvoiceId, QuoteLineId
from kapataz.domain.billing.invoice import Guarantee, Invoice
from kapataz.domain.billing.invoice_vat import invoice_vat
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.quote import QuoteVersion
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.spain_time import spain_date

# Destinatario de la obra y antigüedad de la vivienda.
type _Works = tuple[RecipientType | None, bool | None]


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceLineInput:
    """Una línea tal como la manda la pantalla; ``quote_line_id``, si es del presupuesto."""

    description: str = field(repr=False)
    quantity: Quantity
    unit: str | None
    unit_price: Money
    discount: Percentage | None = None
    is_material: bool = False
    outside_works: bool = False
    quote_line_id: QuoteLineId | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceDraftInput:
    """El contenido editable de un borrador (``docs/08`` §8.2)."""

    customer_id: CustomerId
    description: str | None = field(default=None, repr=False)
    lines: tuple[InvoiceLineInput, ...] = ()
    recipient_type: RecipientType | None = None
    dwelling_over_two_years: bool | None = None
    reverse_charge: bool = False
    withholding_rate: Percentage | None = None
    guarantee: Guarantee | None = None
    operation_date: date | None = None
    due_date: date | None = None


class UpdateInvoiceDraft:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, subscriptions: SubscriptionPort
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions

    async def execute(
        self,
        tenant_id: TenantId,
        invoice_id: InvoiceId,
        lock_version: int,
        data: InvoiceDraftInput,
    ) -> InvoiceView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            draft = await draft_for_change(uow, invoice_id, lock_version)
            if draft.phase_type is not BillingPhase.FULL:
                raise InvalidInvoiceError("Este borrador no se edita como una factura completa.")
            if data.customer_id != draft.customer_id:
                await require_customer(uow, data.customer_id)
            quote = await source_quote(uow, draft)
            edited = (
                _edit_loose(draft, data)
                if quote is None
                else _edit_from_quote(draft, data, cited_version(quote, draft))
            )
            saved = await uow.invoices.save_draft(edited)
            view = await invoice_view(uow, saved, today=spain_date(self._clock.now()))
            await uow.commit()
        return view


def _edit_loose(draft: Invoice, data: InvoiceDraftInput) -> Invoice:
    if any(line.quote_line_id is not None for line in data.lines):
        raise QuoteLineNotFoundError("La factura no sale de ningún presupuesto.")
    lines = tuple(_line(line, None) for line in data.lines)
    works = (data.recipient_type, data.dwelling_over_two_years)
    return _edit(draft, data, lines, works=works, own=works)


def _edit_from_quote(draft: Invoice, data: InvoiceDraftInput, version: QuoteVersion) -> Invoice:
    _check_quote_lines(data.lines, {line.id for line in version.lines})
    lines = tuple(
        _line(line, LineOrigin.ADDITIONAL if line.quote_line_id is None else LineOrigin.QUOTE)
        for line in data.lines
    )
    works = (version.recipient_type, version.dwelling_over_two_years)
    sent = (data.recipient_type, data.dwelling_over_two_years)
    # La pantalla puede devolver los del presupuesto tal como los leyó; otros
    # distintos los rechaza el dominio.
    return _edit(draft, data, lines, works=works, own=(None, None) if sent == works else sent)


def _edit(
    draft: Invoice,
    data: InvoiceDraftInput,
    lines: tuple[LineItem, ...],
    *,
    works: _Works,
    own: _Works,
) -> Invoice:
    """``works`` decide el IVA; ``own`` es lo que guarda la propia factura."""
    vat = invoice_vat(lines, *works, reverse_charge=data.reverse_charge)
    return draft.edit(
        customer_id=data.customer_id,
        description=data.description,
        lines=lines,
        treatment=vat.treatment,
        recipient_type=own[0],
        dwelling_over_two_years=own[1],
        withholding_rate=data.withholding_rate,
        guarantee=data.guarantee,
        operation_date=data.operation_date,
        due_date=data.due_date,
    )


def _check_quote_lines(
    lines: Collection[InvoiceLineInput], quote_line_ids: Collection[QuoteLineId]
) -> None:
    cited = Counter(line.quote_line_id for line in lines if line.quote_line_id is not None)
    if not cited.keys() <= set(quote_line_ids):
        raise QuoteLineNotFoundError("La línea no es del presupuesto.")
    if any(times > 1 for times in cited.values()):
        raise InvalidInvoiceError("Una línea del presupuesto solo va una vez en la factura.")


def _line(data: InvoiceLineInput, origin: LineOrigin | None) -> LineItem:
    return LineItem(
        description=data.description,
        quantity=data.quantity,
        unit_price=data.unit_price,
        discount=data.discount,
        is_material=data.is_material,
        outside_works=data.outside_works,
        origin=origin,
        quote_line_id=data.quote_line_id,
        unit=data.unit,
    )
