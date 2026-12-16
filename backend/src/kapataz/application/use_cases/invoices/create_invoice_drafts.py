"""Crear borradores de factura: sueltos o de un presupuesto (RF-FA-01, RF-FA-03, RF-PR-07).

Un borrador no gasta número: lo recibe al emitirse (RF-FA-02). El tipo de IVA
no se elige; sale de los datos de la obra (RN-F-13), y en uno suelto es
provisional hasta que se rellenan.

Al facturar un presupuesto se bloquea su fila: dos pestañas a la vez no
preparan dos veces la misma obra. Si lo que se vende aparte va a otro tipo de
IVA que la obra, salen dos borradores (D8, ``docs/08`` §8.3).
"""

from collections.abc import Callable
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.invoices.common import InvoiceView, invoice_view, record_event
from kapataz.application.use_cases.quotes.common import require_customer
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.errors import QuoteNotFoundError
from kapataz.domain.billing.ids import InvoiceId, QuoteId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.numbering import Series
from kapataz.domain.billing.quote import Quote
from kapataz.domain.billing.quote_billing import full_invoice_lines
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from kapataz.domain.billing.works_vat import (
    VatGroup,
    decide_works_vat,
    material_share,
    split_by_vat,
    works_treatment,
)
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.spain_time import spain_date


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
                treatment=VatTreatment.taxed(TaxRate.general()),
                lines=(),
                created_at=self._clock.now(),
                description=description,
            )
            view = await _add(uow, draft, user_id, None, self._clock, self._new_id)
            await uow.commit()
        return view


class InvoiceWholeQuote:
    """«Todo de una vez»: la factura completa de un presupuesto aceptado, o las dos."""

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
        self, tenant_id: TenantId, user_id: UserId, quote_id: QuoteId, *, reverse_charge: bool
    ) -> tuple[InvoiceView, ...]:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            quote = await uow.quotes.get_for_update(quote_id)
            if quote is None:
                raise QuoteNotFoundError("El presupuesto no existe.")
            invoices = await uow.invoices.list_for_quote(quote_id)
            views = [
                await _add(
                    uow, self._draft(quote, group), user_id, quote_id, self._clock, self._new_id
                )
                for group in _groups(quote, invoices, reverse_charge=reverse_charge)
            ]
            await uow.commit()
        return tuple(views)

    def _draft(self, quote: Quote, group: VatGroup) -> Invoice:
        version = quote.current_version
        return Invoice(
            id=InvoiceId(self._new_id()),
            tenant_id=quote.tenant_id,
            customer_id=quote.customer_id,
            series=Series.invoices(),
            treatment=group.treatment,
            lines=group.lines,
            created_at=self._clock.now(),
            description=version.subject,
            quote_version_id=version.id,
        )


async def _add(
    uow: UnitOfWork,
    draft: Invoice,
    user_id: UserId,
    source: QuoteId | None,
    clock: Clock,
    new_id: Callable[[], UUID],
) -> InvoiceView:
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
    return await invoice_view(uow, draft, today=spain_date(clock.now()))


def _groups(
    quote: Quote, invoices: tuple[Invoice, ...], *, reverse_charge: bool
) -> tuple[VatGroup, ...]:
    """Las líneas por facturar, una factura por tipo de IVA y primero la obra."""
    lines = full_invoice_lines(quote, invoices)
    version = quote.current_version
    if version.recipient_type is None:  # pragma: no cover - una versión enviada lo lleva
        msg = "Un presupuesto aceptado tiene el destinatario de la obra."
        raise RuntimeError(msg)
    decision = decide_works_vat(
        version.recipient_type, version.dwelling_over_two_years, material_share(version.lines)
    )
    treatment = works_treatment(decision, version.recipient_type, reverse_charge=reverse_charge)
    return split_by_vat(lines, treatment)
