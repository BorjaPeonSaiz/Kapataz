"""Lo común a los casos de uso de facturas (RF-FA-01, RF-FA-03, RF-FA-08, ``docs/08`` §8).

- **Carga para cambiar** (``draft_for_change``): bloquea la fila, así un cambio
  y una emisión del mismo borrador no se cruzan. Una factura de otra cuenta no
  existe (404, RN-10); una emitida no cambia (409, RN-F-02); y una guardada
  después de abrirla, 409.
- **Lo que enseña la pantalla** (``invoice_view``): la factura con el
  presupuesto del que sale, la decisión del IVA, los avisos y lo que falta para
  emitirla hoy. De un borrador de un presupuesto, además, en cuánto supera lo
  pendiente (RN-F-11) y, si es la fase final, qué sale de ella (RN-F-12). De
  una emitida, el saldo que comparte con sus rectificativas y sus movimientos
  (``Settlement``, ADR-037).
- **Estado del presupuesto** (``refresh_quote``): sale de sus facturas
  (``quote_billing``) y se recalcula al emitir una y al borrar un borrador.
- **Registro** (``record_event``): en la misma transacción que el cambio
  (ADR-035), solo con ids y valores cerrados.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.accounts.model import UserId
from kapataz.domain.assistant.ids import PendingActionId
from kapataz.domain.audit.model import (
    AuditActor,
    AuditDetail,
    AuditEvent,
    AuditEventId,
    AuditEventType,
)
from kapataz.domain.billing.balance import InvoiceBalance, invoice_balance
from kapataz.domain.billing.codes import BillingPhase, RecipientType
from kapataz.domain.billing.errors import InvoiceAlreadyIssuedError, InvoiceNotFoundError
from kapataz.domain.billing.ids import InvoiceId, QuoteId, QuoteVersionId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice, missing_to_issue
from kapataz.domain.billing.invoice_vat import (
    InvoiceWarning,
    invoice_warnings,
    is_outside_only,
    works_basis,
    works_decision,
)
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.billing.payment import Payment
from kapataz.domain.billing.phases import FinalPhasePlan, OverbillingPlan, PendingExcess
from kapataz.domain.billing.quantity import Percentage
from kapataz.domain.billing.quote import Quote, QuoteVersion
from kapataz.domain.billing.quote_billing import billed, final_plan, pending_excess
from kapataz.domain.billing.works_vat import WorksVatDecision
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import Customer

_NO_QUOTE = "La factura cita un presupuesto que no existe en la cuenta."


@dataclass(frozen=True, slots=True)
class QuoteReference:
    """El presupuesto del que sale una factura."""

    id: QuoteId
    number: DocumentNumber


@dataclass(frozen=True, slots=True, kw_only=True)
class Settlement:
    """El saldo de una factura emitida con las que lo comparten, incluida ella."""

    balance: InvoiceBalance
    today: date
    group: tuple[Invoice, ...]
    movements: tuple[Payment, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class InvoiceView:
    """Una factura con lo que la pantalla enseña de fuera de ella.

    ``recipient_type`` y ``dwelling_over_two_years`` son los suyos o, en el
    borrador que sale de un presupuesto, los de su versión. ``decision`` es None
    si faltan datos para decidir el IVA o si todo va fuera de la obra.

    ``excess`` y ``final`` solo los lleva un borrador que sale de un presupuesto;
    ``settlement``, una emitida. ``last_withholding``, solo un borrador: la
    retención que se ofrece sin aplicarla (``docs/08`` §8.2). Una rectificativa no decide su
    IVA: lleva el de la factura que corrige o el que se corrigió al prepararla.
    """

    invoice: Invoice
    customer_name: str = field(repr=False)
    quote: QuoteReference | None
    recipient_type: RecipientType | None
    dwelling_over_two_years: bool | None
    decision: WorksVatDecision | None
    warnings: tuple[InvoiceWarning, ...]
    missing: tuple[str, ...]
    excess: PendingExcess | None = None
    final: FinalPhasePlan | OverbillingPlan | None = None
    settlement: Settlement | None = None
    last_withholding: Percentage | None = None

    @property
    def vat_pending(self) -> bool:
        """El 21 % es provisional: faltan el destinatario o la vivienda."""
        return (
            self.decision is None
            and not isinstance(self.invoice, CorrectiveInvoice)
            and not is_outside_only(self.invoice.lines)
        )


async def draft_for_change(uow: UnitOfWork, invoice_id: InvoiceId, lock_version: int) -> Invoice:
    """El borrador, bloqueado, con el ``lock_version`` que leyó la pantalla."""
    draft = await uow.invoices.get_for_update(invoice_id)
    if draft is None:
        raise InvoiceNotFoundError("La factura no existe.")
    require_draft(draft)
    draft.ensure_lock_version(lock_version)
    return draft


def require_draft(invoice: Invoice) -> None:
    if invoice.is_issued:
        raise InvoiceAlreadyIssuedError("La factura ya está emitida.")


async def own_invoice(uow: UnitOfWork, invoice_id: InvoiceId) -> Invoice:
    invoice = await uow.invoices.get(invoice_id)
    if invoice is None:
        raise InvoiceNotFoundError("La factura no existe.")
    return invoice


async def customer_of(uow: UnitOfWork, invoice: Invoice) -> Customer:
    customer = await uow.customers.get(invoice.customer_id)
    if customer is None:
        # Las claves foráneas compuestas impiden una factura sin su cliente.
        msg = "La factura cita un cliente que no existe en la cuenta."
        raise RuntimeError(msg)
    return customer


async def source_quote(uow: UnitOfWork, invoice: Invoice) -> Quote | None:
    """El presupuesto del que sale la factura, sin bloquearlo, o None."""
    if invoice.quote_version_id is None:
        return None
    quote = await uow.quotes.get(await _quote_id(uow, invoice.quote_version_id))
    if quote is None:
        raise RuntimeError(_NO_QUOTE)
    return quote


def cited_version(quote: Quote, invoice: Invoice) -> QuoteVersion:
    return next(v for v in quote.versions if v.id == invoice.quote_version_id)


async def invoice_view(uow: UnitOfWork, invoice: Invoice, *, today: date) -> InvoiceView:
    customer = await customer_of(uow, invoice)
    quote = await source_quote(uow, invoice)
    version = None if quote is None else cited_version(quote, invoice)
    corrective = isinstance(invoice, CorrectiveInvoice)
    source = invoice if version is None or invoice.is_issued or corrective else version
    recipient_type, dwelling = source.recipient_type, source.dwelling_over_two_years
    basis = works_basis(invoice.phase_type, invoice.lines, () if version is None else version.lines)
    decision = (
        None
        if corrective or is_outside_only(invoice.lines)
        else works_decision(basis, recipient_type, dwelling)
    )
    excess, final = await _against_quote(uow, invoice, quote, version)
    missing: tuple[str, ...] = ()
    last_withholding = None
    if not invoice.is_issued:
        last_withholding = await uow.invoices.last_business_withholding()
        professional = await uow.professional.get()
        # El vencimiento de una rectificativa lo pone la emisión, aunque haya pasado.
        to_check = (
            invoice.with_dates(operation_date=invoice.operation_date, due_date=None)
            if corrective
            else invoice
        )
        missing = missing_to_issue(to_check, professional, customer, issue_date=today)
    return InvoiceView(
        invoice=invoice,
        customer_name=customer.name if invoice.recipient is None else invoice.recipient.name,
        quote=None if quote is None else QuoteReference(quote.id, quote.number),
        recipient_type=recipient_type,
        dwelling_over_two_years=dwelling,
        decision=decision,
        # Una rectificativa a la baja no se cobra: no hay pago del que avisar.
        warnings=()
        if corrective and not invoice.totals.collectible.is_positive()
        else invoice_warnings(
            invoice.treatment,
            decision,
            extra_vat_due=final is not None and bool(final.extra_vat),
            exceeds_pending=excess is not None,
        ),
        missing=missing,
        excess=excess,
        final=final,
        settlement=(await settlement_of(uow, invoice, today=today) if invoice.is_issued else None),
        last_withholding=last_withholding,
    )


async def settlement_of(uow: UnitOfWork, invoice: Invoice, *, today: date) -> Settlement:
    """El saldo de una emitida; ``today`` es la fecha en España."""
    group = await uow.invoices.list_group([invoice.id])
    movements = await uow.payments.list_for([item.id for item in group])
    balance = invoice_balance(group, movements, today)
    return Settlement(
        balance=balance,
        today=today,
        group=group,
        movements=movements,
    )


async def _against_quote(
    uow: UnitOfWork, invoice: Invoice, quote: Quote | None, version: QuoteVersion | None
) -> tuple[PendingExcess | None, FinalPhasePlan | OverbillingPlan | None]:
    """El borrador frente a las demás facturas de su presupuesto."""
    if quote is None or version is None or invoice.is_issued or invoice.phase_type is None:
        return None, None
    invoices = await uow.invoices.list_for_quote(quote.id)
    final = (
        final_plan(invoice, version, invoices) if invoice.phase_type is BillingPhase.FINAL else None
    )
    return pending_excess(invoice, version, invoices), final


async def lock_source_quote(uow: UnitOfWork, invoice: Invoice) -> None:
    """Bloquea el presupuesto: mientras, no se preparan otras facturas suyas (RN-F-11)."""
    if invoice.quote_version_id is not None:
        await uow.quotes.get_for_update(await _quote_id(uow, invoice.quote_version_id))


async def refresh_quote(uow: UnitOfWork, invoice: Invoice) -> QuoteId | None:
    """Pone el estado que dan sus facturas al presupuesto de ``invoice`` (RF-PR-04).

    Bloquea antes la fila del presupuesto: si dos facturas suyas cambian a la
    vez, la segunda espera y ya ve a la primera.
    """
    if invoice.quote_version_id is None:
        return None
    quote_id = await _quote_id(uow, invoice.quote_version_id)
    quote = await uow.quotes.get_for_update(quote_id)
    if quote is None:
        raise RuntimeError(_NO_QUOTE)
    changed = billed(quote, await uow.invoices.list_for_quote(quote_id))
    if changed is not quote:
        await uow.quotes.save(changed)
    return quote_id


async def _quote_id(uow: UnitOfWork, version_id: QuoteVersionId) -> QuoteId:
    quote_id = await uow.quotes.quote_id_of(version_id)
    if quote_id is None:
        # Las claves foráneas compuestas impiden una factura sin su versión.
        raise RuntimeError(_NO_QUOTE)
    return quote_id


async def record_event(
    uow: UnitOfWork,
    *,
    invoice: Invoice,
    user_id: UserId,
    event_type: AuditEventType,
    clock: Clock,
    new_id: Callable[[], UUID],
    details: Mapping[str, AuditDetail] | None = None,
    pending_action_id: PendingActionId | None = None,
) -> None:
    """Añade el evento de ``invoice`` a la transacción del cambio (RF-FA-08, ADR-035).

    Con ``pending_action_id``, lo hizo el agente con la confirmación del
    usuario (ADR-018): actor ``agent_confirmed`` y el id de la propuesta.
    """
    by_agent = pending_action_id is not None
    if pending_action_id is not None:
        details = {**(details or {}), "pending_action_id": pending_action_id}
    event = AuditEvent.record(
        id=AuditEventId(new_id()),
        tenant_id=invoice.tenant_id,
        actor=AuditActor.AGENT_CONFIRMED if by_agent else AuditActor.USER,
        user_id=user_id,
        event_type=event_type,
        subject_id=invoice.id,
        details=details,
        clock=clock,
    )
    await uow.audit_events.add(event)
