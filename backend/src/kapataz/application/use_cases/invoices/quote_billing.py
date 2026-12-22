"""Lo facturado de un presupuesto y cerrar la obra a mano (RF-FA-10, RF-FA-11, ``docs/08`` §8.3).

``GetQuoteBilling`` es la pantalla «Facturar»: presupuestado, facturado y
pendiente, las facturas de la obra y qué se puede preparar ahora.

``CloseQuoteBilling`` es «Dar la obra por facturada» (E3; Borja, 16/12/2026):
si el borrador de la final se queda en 0,00 €, el presupuesto pasa a facturado
sin emitir nada y el borrador se borra. Queda en el registro quién y cuándo.
"""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.invoices.common import draft_for_change, record_event
from kapataz.application.use_cases.quotes.common import own_quote
from kapataz.application.use_cases.quotes.common import record_event as record_quote_event
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.codes import BillingPhase
from kapataz.domain.billing.errors import InvoiceNotFoundError, QuoteNotFoundError
from kapataz.domain.billing.ids import InvoiceId, QuoteId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.invoice_vat import works_decision
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.net_phases import net_prior_phases
from kapataz.domain.billing.phases import QuoteBillingSummary, extra_vat_on_prior_phases
from kapataz.domain.billing.quote import Quote
from kapataz.domain.billing.quote_billing import (
    QuoteLineProgress,
    billing_state,
    close_billing,
    line_progress,
    outside_is_pending,
    phase_obstacle,
)
from kapataz.domain.billing.works_vat import WorksVatDecision
from kapataz.domain.clock import Clock


@dataclass(frozen=True, slots=True, kw_only=True)
class PhaseOption:
    """Una fase, si se puede preparar y, si no, por qué.

    ``separate_outside``: se preparan dos facturas, porque lo que solo se vende
    va en la suya (D8).
    """

    phase: BillingPhase
    obstacle: str | None
    separate_outside: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteBillingView:
    """``extra_vat`` es lo que el autónomo ingresa por lo facturado al 10 % si la final va al 21."""

    quote: Quote
    summary: QuoteBillingSummary
    decision: WorksVatDecision | None
    invoices: tuple[Invoice, ...]
    phases: tuple[PhaseOption, ...]
    lines: tuple[QuoteLineProgress, ...]
    extra_vat: Money


async def quote_billing_view(uow: UnitOfWork, quote: Quote) -> QuoteBillingView:
    version = quote.current_version
    invoices = await uow.invoices.list_for_quote(quote.id)
    decision = works_decision(
        version.lines, version.recipient_type, version.dwelling_over_two_years
    )
    final = next((i for i in invoices if i.phase_type is BillingPhase.FINAL), None)
    extra = (
        ()
        if final is None
        else extra_vat_on_prior_phases(net_prior_phases(invoices), final.treatment)
    )
    return QuoteBillingView(
        quote=quote,
        summary=billing_state(version, invoices),
        decision=decision,
        invoices=invoices,
        phases=tuple(_option(quote, invoices, phase, decision) for phase in BillingPhase),
        lines=line_progress(version, invoices),
        extra_vat=sum_money(item.difference for item in extra),
    )


def _option(
    quote: Quote,
    invoices: tuple[Invoice, ...],
    phase: BillingPhase,
    decision: WorksVatDecision | None,
) -> PhaseOption:
    obstacle = phase_obstacle(quote, invoices, phase)
    # La completa solo se parte si la obra va al 10 % y aún no se ha facturado.
    splits = phase is BillingPhase.FINAL or (
        phase is BillingPhase.FULL
        and decision is not None
        and decision.is_reduced
        and not invoices
        and any(not line.outside_works for line in quote.current_version.lines)
    )
    return PhaseOption(
        phase=phase,
        obstacle=obstacle,
        separate_outside=obstacle is None and splits and outside_is_pending(quote, invoices),
    )


class GetQuoteBilling:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, quote_id: QuoteId) -> QuoteBillingView:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await quote_billing_view(uow, await own_quote(uow, quote_id))


class CloseQuoteBilling:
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
        quote_id: QuoteId,
        final_draft_id: InvoiceId,
        lock_version: int,
    ) -> QuoteBillingView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            # El borrador antes que el presupuesto, como al emitir y al borrar.
            draft = await draft_for_change(uow, final_draft_id, lock_version)
            quote = await uow.quotes.get_for_update(quote_id)
            if quote is None:
                raise QuoteNotFoundError("El presupuesto no existe.")
            if (
                draft.phase_type is not BillingPhase.FINAL
                or draft.quote_version_id != quote.current_version.id
            ):
                raise InvoiceNotFoundError("No es el borrador de la final de ese presupuesto.")
            closed = close_billing(quote, draft, await uow.invoices.list_for_quote(quote_id))
            await uow.invoices.delete_draft(final_draft_id)
            closed = await uow.quotes.save(closed)
            await record_event(
                uow,
                invoice=draft,
                user_id=user_id,
                event_type=AuditEventType.INVOICE_DRAFT_DELETED,
                clock=self._clock,
                new_id=self._new_id,
            )
            await record_quote_event(
                uow,
                tenant_id=tenant_id,
                user_id=user_id,
                event_type=AuditEventType.QUOTE_BILLING_CLOSED,
                quote=closed,
                clock=self._clock,
                new_id=self._new_id,
                details={"version": closed.current_version.version},
            )
            view = await quote_billing_view(uow, closed)
            await uow.commit()
        return view
