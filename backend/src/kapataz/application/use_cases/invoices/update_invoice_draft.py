"""Guardar el borrador de factura que se edita (RF-FA-01; ``PUT /api/invoices/{id}/draft``).

Sustituye el contenido entero y vuelve a decidir el IVA de la obra (RN-F-13).
Sin evento: editar un borrador no es un hecho del registro (ADR-035).

Si la factura sale de un presupuesto, el cliente, el destinatario y la vivienda
son los suyos. Una línea que cita una del presupuesto sigue siendo
presupuestada aunque cambie; cualquier otra es trabajo adicional (RF-FA-12).

Por fases (RF-FA-10): de un anticipo se edita lo cobrado y el texto de su
línea, cuyo importe lo calcula el dominio; en la final llegan los trabajos
realizados y las restas de lo ya facturado las pone siempre el servidor. Un
borrador de final puede quedar a cero o en negativo mientras se corrige: lo que
no puede es emitirse.

Los borradores de una rectificativa tienen otras reglas.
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
from kapataz.domain.billing.invoice import Guarantee, Invoice, advance_line
from kapataz.domain.billing.invoice_vat import invoice_vat, phase_vat
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.quote import QuoteVersion
from kapataz.domain.billing.quote_billing import final_lines
from kapataz.domain.billing.tax import VatTreatment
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
    """El contenido editable de un borrador (``docs/08`` §8.2 y §8.3).

    ``gross_amount`` es lo cobrado en un anticipo, con IVA incluido; de su línea
    solo cuenta el texto. ``lines`` no lleva las restas de una final.
    """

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
    gross_amount: Money | None = None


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
            if draft.phase_type is None:
                raise InvalidInvoiceError("Una rectificativa no se edita como una factura.")
            if data.customer_id != draft.customer_id:
                await require_customer(uow, data.customer_id)
            quote = await source_quote(uow, draft)
            if quote is None:
                edited = _edit_loose(draft, data)
            else:
                invoices = await uow.invoices.list_for_quote(quote.id)
                edited = _edit_from_quote(draft, data, cited_version(quote, draft), invoices)
            saved = await uow.invoices.save_draft(edited)
            view = await invoice_view(uow, saved, today=spain_date(self._clock.now()))
            await uow.commit()
        return view


def _edit_loose(draft: Invoice, data: InvoiceDraftInput) -> Invoice:
    if any(line.quote_line_id is not None for line in data.lines):
        raise QuoteLineNotFoundError("La factura no sale de ningún presupuesto.")
    lines = tuple(_line(line, None) for line in data.lines)
    works = (data.recipient_type, data.dwelling_over_two_years)
    vat = invoice_vat(lines, *works, reverse_charge=data.reverse_charge)
    return _edit(draft, data, lines, vat.treatment, own=works)


def _edit_from_quote(
    draft: Invoice, data: InvoiceDraftInput, version: QuoteVersion, invoices: Collection[Invoice]
) -> Invoice:
    _check_quote_lines(data.lines, {line.id for line in version.lines})
    lines = tuple(
        _line(line, LineOrigin.ADDITIONAL if line.quote_line_id is None else LineOrigin.QUOTE)
        for line in data.lines
    )
    works = (version.recipient_type, version.dwelling_over_two_years)
    treatment = phase_vat(
        draft.phase_type, lines, version.lines, *works, reverse_charge=data.reverse_charge
    ).treatment
    if draft.phase_type is BillingPhase.ADVANCE:
        lines = _advance_lines(data, treatment)
    elif draft.phase_type is BillingPhase.FINAL:
        lines = final_lines(lines, invoices)
    sent = (data.recipient_type, data.dwelling_over_two_years)
    # La pantalla puede devolver los del presupuesto tal como los leyó; otros
    # distintos los rechaza el dominio.
    return _edit(draft, data, lines, treatment, own=(None, None) if sent == works else sent)


def _advance_lines(data: InvoiceDraftInput, treatment: VatTreatment) -> tuple[LineItem, ...]:
    if data.gross_amount is None or len(data.lines) != 1:
        raise InvalidInvoiceError("Un anticipo lleva lo cobrado y una sola línea.")
    return (advance_line(data.gross_amount, treatment, data.lines[0].description),)


def _edit(
    draft: Invoice,
    data: InvoiceDraftInput,
    lines: tuple[LineItem, ...],
    treatment: VatTreatment,
    *,
    own: _Works,
) -> Invoice:
    """``own`` son el destinatario y la vivienda que guarda la propia factura."""
    return draft.edit(
        customer_id=data.customer_id,
        description=data.description,
        lines=lines,
        treatment=treatment,
        recipient_type=own[0],
        dwelling_over_two_years=own[1],
        withholding_rate=data.withholding_rate,
        guarantee=data.guarantee,
        operation_date=data.operation_date,
        due_date=data.due_date,
        gross_amount=data.gross_amount,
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
