"""Preparar el mensaje para reclamar lo vencido (RF-FA-14, ``docs/08`` §10.3).

Solo lectura: no se guarda ni se envía nada, y el texto no va a los logs.
"""

from dataclasses import dataclass, field
from datetime import date

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.invoices.common import own_invoice, settlement_of
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.balance import standing_invoices, substitutions
from kapataz.domain.billing.claim import claim_text
from kapataz.domain.billing.errors import (
    InvoiceNotIssuedError,
    InvoiceNotOverdueError,
    InvoiceSubstitutedError,
)
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.money import Money
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date


@dataclass(frozen=True, slots=True, kw_only=True)
class Claim:
    text: str = field(repr=False)
    overdue: Money
    due_date: date
    has_iban: bool


class GetClaim:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, tenant_id: TenantId, invoice_id: InvoiceId) -> Claim:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            invoice = await own_invoice(uow, invoice_id)
            if not invoice.is_issued:
                raise InvoiceNotIssuedError("Un borrador no se reclama.")
            settlement = await settlement_of(uow, invoice, today=spain_date(self._clock.now()))
            professional = await uow.professional.get()
        substitute = substitutions(settlement.group).get(invoice_id)
        if substitute is not None:
            raise InvoiceSubstitutedError(substitute)
        balance = settlement.balance
        if not balance.is_overdue:
            raise InvoiceNotOverdueError("Esta factura no tiene nada vencido.")
        # Se cita la que lleva el saldo, aunque se pida desde una rectificativa.
        cited = standing_invoices(settlement.group)[0]
        if (
            professional is None
            or cited.number is None
            or cited.issue_date is None
            or balance.next_due is None
        ):  # pragma: no cover - una emitida y vencida los tiene
            msg = "Faltan datos de una factura emitida."
            raise RuntimeError(msg)
        return Claim(
            text=claim_text(
                number=cited.number,
                issue_date=cited.issue_date,
                due_date=balance.next_due,
                overdue=balance.overdue,
                professional=professional,
            ),
            overdue=balance.overdue,
            due_date=balance.next_due,
            has_iban=professional.iban is not None,
        )
