"""Crear borradores de factura: sueltos o de un presupuesto (RF-FA-01, 03 y 10, RF-PR-07).

Un borrador no gasta número: lo recibe al emitirse (RF-FA-02). El tipo de IVA
no se elige; sale de los datos de la obra (RN-F-13), y en uno suelto es
provisional hasta que se rellenan.

Al facturar un presupuesto se bloquea su fila: dos pestañas a la vez no
preparan dos veces la misma obra. Si lo que se vende aparte va a otro tipo de
IVA que la obra, salen dos borradores (D8, ``docs/08`` §8.3). Por fases, lo que
se vende aparte se prepara con la final.
"""

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.invoices.common import InvoiceView, invoice_view, record_event
from kapataz.application.use_cases.quotes.common import QuoteLineNotFoundError, require_customer
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.codes import BillingPhase
from kapataz.domain.billing.errors import QuoteNotFoundError
from kapataz.domain.billing.ids import InvoiceId, QuoteId, QuoteLineId
from kapataz.domain.billing.invoice import Invoice, advance_line
from kapataz.domain.billing.invoice_vat import phase_vat
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import Series
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import Quote
from kapataz.domain.billing.quote_billing import (
    final_lines,
    full_invoice_lines,
    outside_is_pending,
    progress_lines,
    realized_lines,
    require_phase,
)
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from kapataz.domain.billing.works_vat import split_by_vat
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.spain_time import spain_date

_GENERAL = VatTreatment.taxed(TaxRate.general())


class CreateInvoiceDraft:
    """Factura suelta: cliente y descripción; lo demás, en el editor (``docs/08`` §8.1)."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subscriptions: SubscriptionPort,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions
        self._new_id = new_id

    async def execute(
        self,
        tenant_id: TenantId,
        user_id: UserId,
        customer_id: CustomerId,
        description: str | None,
    ) -> InvoiceView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await require_customer(uow, customer_id)
            draft = Invoice(
                id=InvoiceId(self._new_id()),
                tenant_id=tenant_id,
                customer_id=customer_id,
                # La definitiva es la de «Mis datos» al emitir.
                series=Series.invoices(),
                treatment=_GENERAL,
                lines=(),
                created_at=self._clock.now(),
                description=description,
            )
            await _add(uow, draft, user_id, None, self._clock, self._new_id)
            view = await invoice_view(uow, draft, today=spain_date(self._clock.now()))
            await uow.commit()
        return view


@dataclass(frozen=True, slots=True, kw_only=True)
class PhaseRequest:
    """Qué se factura ahora de un presupuesto.

    ``gross_amount`` es lo cobrado en un anticipo, con IVA incluido; ``done``,
    lo hecho ahora de cada línea en una certificación.
    """

    phase: BillingPhase
    reverse_charge: bool = False
    gross_amount: Money | None = None
    done: Mapping[QuoteLineId, Quantity] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (self.phase is BillingPhase.ADVANCE) != (self.gross_amount is not None):
            msg = "El importe cobrado es del anticipo, y solo de él."
            raise ValueError(msg)
        if self.done and self.phase is not BillingPhase.PROGRESS:
            msg = "Lo hecho de cada línea solo se dice en una certificación."
            raise ValueError(msg)


class InvoiceQuote:
    """Prepara la factura completa o una fase de un presupuesto aceptado (RF-FA-10)."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subscriptions: SubscriptionPort,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions
        self._new_id = new_id

    async def execute(
        self, tenant_id: TenantId, user_id: UserId, quote_id: QuoteId, request: PhaseRequest
    ) -> tuple[InvoiceView, ...]:
        """Los borradores, primero el de la obra."""
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            quote = await uow.quotes.get_for_update(quote_id)
            if quote is None:
                raise QuoteNotFoundError("El presupuesto no existe.")
            invoices = await uow.invoices.list_for_quote(quote_id)
            require_phase(quote, invoices, request.phase)
            drafts = self._drafts(quote, invoices, request)
            for draft in drafts:
                await _add(uow, draft, user_id, quote_id, self._clock, self._new_id)
            # Con todos ya guardados: cada uno cuenta para lo pendiente del otro.
            today = spain_date(self._clock.now())
            views = [await invoice_view(uow, draft, today=today) for draft in drafts]
            await uow.commit()
        return tuple(views)

    def _drafts(
        self, quote: Quote, invoices: Collection[Invoice], request: PhaseRequest
    ) -> list[Invoice]:
        version = quote.current_version
        phase = request.phase
        if phase is BillingPhase.FULL:
            # El tipo de la obra sale del presupuesto entero; después se reparte.
            treatment = _treatment(quote, BillingPhase.PROGRESS, (), request)
            groups = split_by_vat(full_invoice_lines(quote, invoices), treatment)
            return [self._draft(quote, phase, group.treatment, group.lines) for group in groups]
        if phase is BillingPhase.FINAL:
            realized = realized_lines(quote, invoices)
            treatment = _treatment(quote, phase, realized, request)
            drafts = [self._draft(quote, phase, treatment, final_lines(realized, invoices))]
            if outside_is_pending(quote, invoices):
                sold = tuple(x.to_invoice_line() for x in version.lines if x.outside_works)
                drafts.append(self._draft(quote, BillingPhase.FULL, _GENERAL, sold))
            return drafts
        if request.gross_amount is not None:
            treatment = _treatment(quote, phase, (), request)
            subject = version.subject
            text = "Anticipo" if subject is None else f"Anticipo de {subject}"
            line = advance_line(request.gross_amount, treatment, text)
            return [self._draft(quote, phase, treatment, (line,), request.gross_amount)]
        if not request.done.keys() <= {line.id for line in version.lines}:
            raise QuoteLineNotFoundError("La línea no es del presupuesto.")
        lines = progress_lines(version, request.done)
        return [self._draft(quote, phase, _treatment(quote, phase, lines, request), lines)]

    def _draft(
        self,
        quote: Quote,
        phase: BillingPhase,
        treatment: VatTreatment,
        lines: tuple[LineItem, ...],
        gross_amount: Money | None = None,
    ) -> Invoice:
        version = quote.current_version
        return Invoice(
            id=InvoiceId(self._new_id()),
            tenant_id=quote.tenant_id,
            customer_id=quote.customer_id,
            series=Series.invoices(),
            treatment=treatment,
            lines=lines,
            created_at=self._clock.now(),
            description=version.subject,
            phase_type=phase,
            quote_version_id=version.id,
            gross_amount=gross_amount,
        )


def _treatment(
    quote: Quote, phase: BillingPhase, lines: tuple[LineItem, ...], request: PhaseRequest
) -> VatTreatment:
    version = quote.current_version
    return phase_vat(
        phase,
        lines,
        version.lines,
        version.recipient_type,
        version.dwelling_over_two_years,
        reverse_charge=request.reverse_charge,
    ).treatment


async def _add(
    uow: UnitOfWork,
    draft: Invoice,
    user_id: UserId,
    source: QuoteId | None,
    clock: Clock,
    new_id: Callable[[], UUID],
) -> None:
    await uow.invoices.add_draft(draft)
    await record_event(
        uow,
        invoice=draft,
        user_id=user_id,
        event_type=AuditEventType.INVOICE_DRAFT_CREATED,
        clock=clock,
        new_id=new_id,
        details=None if source is None else {"source_quote_id": source},
    )
