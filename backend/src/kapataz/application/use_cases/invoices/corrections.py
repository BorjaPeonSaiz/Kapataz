"""Corregir una factura emitida (RF-FA-04, RN-F-03, ADR-037, ``docs/08`` §10.2).

El usuario dice qué ha pasado y cómo tenía que ser; la clase, el tipo y los
importes los pone el dominio (``correction``). Sale un borrador, del que solo
se editan el motivo y la descripción (E4; Borja, 16/12/2026), y se emite como
cualquier factura.

Solo hay un borrador de rectificativa entre las facturas que comparten saldo.
Se crea con la cabeza de la cadena bloqueada, como se cobra y se emite: dos
pestañas a la vez no preparan dos, y ninguno sale de una factura que otra
acaba de corregir.
"""

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.invoices.common import (
    InvoiceView,
    cited_version,
    draft_for_change,
    invoice_view,
    own_invoice,
    record_event,
    source_quote,
)
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.codes import BillingPhase, LineOrigin
from kapataz.domain.billing.correction import (
    CorrectionCause,
    CorrectionRequest,
    CorrectionTarget,
    correction_target,
    prepare_correction,
    prepare_overbilling_correction,
)
from kapataz.domain.billing.errors import CorrectionNotAvailableError, InvalidInvoiceError
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.phases import OverbillingPlan
from kapataz.domain.billing.quote_billing import final_plan
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date


@dataclass(frozen=True, slots=True, kw_only=True)
class CorrectionOptions:
    """Qué se puede corregir de una factura y con qué importes de partida.

    ``obstacles`` da el motivo de cada causa que no se puede usar, o None.
    ``lines`` es la base facturada hoy de cada línea que se puede corregir, con
    lo que ya ajustaron otras rectificativas; ``gross``, lo mismo de un
    anticipo, con IVA incluido. ``draft_id`` es el borrador que ya hay.
    """

    invoice: Invoice
    draft_id: InvoiceId | None
    obstacles: Mapping[CorrectionCause, str | None]
    lines: Mapping[int, Money] = field(default_factory=dict)
    gross: Money | None = None


async def _target(
    uow: UnitOfWork, invoice_id: InvoiceId
) -> tuple[CorrectionTarget, set[InvoiceId]]:
    """La factura lista para corregirse y las que comparten su saldo."""
    invoice = await own_invoice(uow, invoice_id)
    group = await uow.invoices.list_group([invoice_id])
    return correction_target(invoice, group), {item.id for item in group}


class GetCorrectionOptions:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, invoice_id: InvoiceId) -> CorrectionOptions:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            target, group = await _target(uow, invoice_id)
            draft_id = await uow.invoices.corrective_draft(group)
        invoice = target.invoice
        is_advance = invoice.gross_amount is not None
        return CorrectionOptions(
            invoice=invoice,
            draft_id=draft_id,
            obstacles={cause: target.obstacle(cause) for cause in CorrectionCause},
            lines={
                position: target.line_base_today(position)
                for position, line in enumerate(invoice.lines, start=1)
                if line.origin is not LineOrigin.PRIOR_INVOICE and not is_advance
            },
            gross=target.net_base + target.net_tax if is_advance else None,
        )


class CreateCorrection:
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
        invoice_id: InvoiceId,
        request: CorrectionRequest,
    ) -> InvoiceView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            draft = await create_correction_in(
                uow,
                user_id=user_id,
                invoice_id=invoice_id,
                request=request,
                clock=self._clock,
                new_id=self._new_id,
            )
            view = await invoice_view(uow, draft, today=spain_date(self._clock.now()))
            await uow.commit()
        return view


async def preview_correction(
    uow: UnitOfWork,
    invoice_id: InvoiceId,
    request: CorrectionRequest,
    *,
    new_id: Callable[[], UUID],
    now: datetime,
) -> tuple[CorrectionTarget, CorrectiveInvoice]:
    """La factura que se corrige y el borrador que saldría, sin guardar nada.

    Los mismos errores que al crearlo: ``CorrectionNotAvailableError`` si ese
    motivo no se puede usar o ya hay un borrador de rectificativa.
    """
    target, group = await _target(uow, invoice_id)
    await _require_no_draft(uow, group)
    quote = await source_quote(uow, target.invoice)
    draft = prepare_correction(
        target,
        request,
        new_id=InvoiceId(new_id()),
        created_at=now,
        quoted=() if quote is None else cited_version(quote, target.invoice).lines,
    )
    return target, draft


async def create_correction_in(
    uow: UnitOfWork,
    *,
    user_id: UserId,
    invoice_id: InvoiceId,
    request: CorrectionRequest,
    clock: Clock,
    new_id: Callable[[], UUID],
    pending_action_id: PendingActionId | None = None,
) -> CorrectiveInvoice:
    """El borrador de la rectificativa en la transacción de ``uow``; sin ``commit``."""
    await uow.billing_chain.lock_head()
    _, draft = await preview_correction(uow, invoice_id, request, new_id=new_id, now=clock.now())
    await _add(uow, draft, user_id, clock, new_id, pending_action_id)
    return draft


class CorrectOverbilling:
    """Las rectificativas de una obra facturada de más, a partir del borrador de la final.

    Sale una por tipo de IVA (RN-F-12). El borrador de la final se queda: al
    emitirlas, queda a cero y se da la obra por facturada (``docs/08`` §8.3).
    """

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
        self, tenant_id: TenantId, user_id: UserId, final_draft_id: InvoiceId, lock_version: int
    ) -> tuple[InvoiceView, ...]:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            # El borrador antes que la cabeza de la cadena, como al emitir.
            final = await draft_for_change(uow, final_draft_id, lock_version)
            await uow.billing_chain.lock_head()
            quote = await source_quote(uow, final)
            if quote is None or final.phase_type is not BillingPhase.FINAL:
                raise CorrectionNotAvailableError(CorrectionNotAvailableError.NOT_OVERBILLED)
            invoices = await uow.invoices.list_for_quote(quote.id)
            plan = final_plan(final, cited_version(quote, final), invoices)
            if not isinstance(plan, OverbillingPlan):
                raise CorrectionNotAvailableError(CorrectionNotAvailableError.NOT_OVERBILLED)
            now = self._clock.now()
            # Cada una, un instante después de la anterior, para listarlas en este orden.
            drafts = [
                prepare_overbilling_correction(
                    proposal,
                    invoices,
                    new_id=self._new_id,
                    created_at=now + timedelta(microseconds=index),
                )
                for index, proposal in enumerate(plan.proposals)
            ]
            cited = {item.invoice_id for draft in drafts for item in draft.rectified}
            group = await uow.invoices.list_group(cited)
            await _require_no_draft(uow, {item.id for item in group})
            for draft in drafts:
                await _add(uow, draft, user_id, self._clock, self._new_id)
            views = [await invoice_view(uow, draft, today=spain_date(now)) for draft in drafts]
            await uow.commit()
        return tuple(views)


class UpdateCorrectiveDraft:
    """El motivo y la descripción; para cambiar las cantidades se empieza de nuevo (E4)."""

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
        *,
        reason: str,
        description: str | None,
    ) -> InvoiceView:
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            draft = await draft_for_change(uow, invoice_id, lock_version)
            if not isinstance(draft, CorrectiveInvoice):
                raise InvalidInvoiceError("Solo una rectificativa tiene motivo.")
            edited = draft.edit_texts(reason=reason, description=description)
            saved = await uow.invoices.save_draft(edited)
            view = await invoice_view(uow, saved, today=spain_date(self._clock.now()))
            await uow.commit()
        return view


async def _require_no_draft(uow: UnitOfWork, group: Collection[InvoiceId]) -> None:
    if await uow.invoices.corrective_draft(group) is not None:
        raise CorrectionNotAvailableError(CorrectionNotAvailableError.DRAFT_EXISTS)


async def _add(
    uow: UnitOfWork,
    draft: CorrectiveInvoice,
    user_id: UserId,
    clock: Clock,
    new_id: Callable[[], UUID],
    pending_action_id: PendingActionId | None = None,
) -> None:
    await uow.invoices.add_draft(draft)
    await record_event(
        uow,
        invoice=draft,
        user_id=user_id,
        event_type=AuditEventType.INVOICE_DRAFT_CREATED,
        clock=clock,
        new_id=new_id,
        pending_action_id=pending_action_id,
    )
