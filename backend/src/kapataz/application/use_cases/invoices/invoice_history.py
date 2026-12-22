"""Historial de una factura (RF-FA-08, ``docs/08`` §10.4).

Los eventos de ``audit_events`` de la factura y de las que comparten su saldo
(ADR-037): así se ven también los de sus rectificativas y los cobros apuntados
desde cualquiera de ellas. Del más reciente al más antiguo. Solo lectura; los
eventos no llevan datos personales (ADR-035).
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.receivables import InvoiceReference
from kapataz.application.use_cases.invoices.common import own_invoice
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.audit.model import AuditEvent
from kapataz.domain.billing.ids import InvoiceId

if TYPE_CHECKING:
    from kapataz.domain.billing.invoice import Invoice


@dataclass(frozen=True, slots=True)
class InvoiceHistoryEntry:
    """Un evento y, si es de otra factura del grupo, cuál."""

    event: AuditEvent
    other: InvoiceReference | None


class GetInvoiceHistory:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self, tenant_id: TenantId, invoice_id: InvoiceId
    ) -> tuple[InvoiceHistoryEntry, ...]:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            invoice = await own_invoice(uow, invoice_id)
            # Un borrador no comparte saldo con nadie: solo su propia historia.
            group = await uow.invoices.list_group([invoice.id]) if invoice.is_issued else ()
            members: dict[InvoiceId, Invoice] = {m.id: m for m in group} | {invoice.id: invoice}
            events = [
                event
                for member_id in members
                for event in await uow.audit_events.list_for_subject(member_id)
            ]
        events.sort(key=lambda event: (event.occurred_at, event.id), reverse=True)
        others = {
            member.id: InvoiceReference(member.id, member.number)
            for member in group
            if member.id != invoice_id and member.number is not None
        }
        return tuple(
            InvoiceHistoryEntry(event, others.get(InvoiceId(event.subject_id))) for event in events
        )
