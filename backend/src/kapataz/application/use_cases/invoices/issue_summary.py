"""Lo que se confirma al emitir una factura (RF-FA-02, RN-F-01, RN-F-06, ``docs/08`` §9).

``issue_summary`` es una sola función para la hoja de confirmación
(``GetIssueSummary``, sin efecto) y para ``IssueInvoice``, que la calcula con
el contador ya bloqueado: lo que se enseña y lo que se emite no pueden salir
de reglas distintas. Si lo que el usuario vio ya no es lo que se emitiría, no
se emite y el error lleva el resumen nuevo.

La serie es la de «Mis datos» al emitir; un borrador no la compromete (§4). Si
coincide con la de facturas importadas de este año, no se emite con ella
(Borja, 16/12/2026): podría haber dos facturas con el mismo número. Las
rectificativas van en su propia serie.

De una rectificativa dice también cómo queda el saldo al emitirla: lo que habrá
que cobrar o devolver (``docs/08`` §10.2).

De una fase final que ya no tiene nada que cobrar no hay resumen: se da la obra
por facturada o se prepara una rectificativa (``docs/08`` §8.3).
"""

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Self

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.use_cases.invoices.common import (
    InvoiceView,
    customer_of,
    invoice_view,
    own_invoice,
    require_draft,
    source_quote,
)
from kapataz.application.use_cases.professional.common import SeriesClash, series_clash
from kapataz.domain.accounts.model import TenantId, TenantKind
from kapataz.domain.billing.balance import InvoiceBalance, balance_once_issued
from kapataz.domain.billing.codes import BillingPhase
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series, next_number
from kapataz.domain.billing.party import Party, missing_issuer_data, missing_recipient_data
from kapataz.domain.billing.quote_billing import require_issuable_final
from kapataz.domain.clock import Clock
from kapataz.domain.redaction import masked_repr, name_repr, tax_id_repr
from kapataz.domain.settings.professional import Professional
from kapataz.domain.spain_time import spain_date


@dataclass(frozen=True, slots=True, kw_only=True)
class IssueSummary:
    """La factura tal como se emitiría ahora, o por qué no se puede.

    ``view`` lleva el borrador ya con la serie vigente y el vencimiento que sale
    del plazo de «Mis datos»; ``view.missing``, lo que falta. El emisor y el
    destinatario son None mientras les falte algún dato. ``balance_after`` es el
    saldo que dejaría una rectificativa; None en una factura.
    """

    view: InvoiceView
    number: DocumentNumber
    issue_date: date
    issuer: Party | None
    recipient: Party | None
    clash: SeriesClash | None
    is_demo: bool
    balance_after: InvoiceBalance | None = None

    @property
    def draft(self) -> Invoice:
        return self.view.invoice

    @property
    def excess(self) -> Money | None:
        """Lo que supera lo pendiente del presupuesto: hay que confirmarlo (RN-F-11)."""
        return None if self.view.excess is None else self.view.excess.excess


@dataclass(frozen=True, slots=True, kw_only=True)
class ShownParty:
    """Un emisor o un destinatario como se vio en la hoja."""

    name: str
    tax_id: str
    address: str

    def __repr__(self) -> str:
        # Datos personales: la política común de ``domain.redaction``.
        return masked_repr(self, name=name_repr, tax_id=tax_id_repr, address=name_repr)

    @classmethod
    def of(cls, party: Party | None) -> Self | None:
        if party is None:
            return None
        return cls(name=party.name, tax_id=str(party.tax_id), address=party.address)


@dataclass(frozen=True, slots=True, kw_only=True)
class IssueConfirmation:
    """Lo que el usuario vio en la hoja antes de pulsar «Emitir factura».

    También el vencimiento y las partes: si «Mis datos» o el cliente cambian en
    otra pestaña, la factura no sale con datos que no se vieron (R8-B-10).
    """

    lock_version: int
    number: DocumentNumber
    issue_date: date
    due_date: date | None
    issuer: ShownParty | None
    recipient: ShownParty | None
    accepted_excess: Money | None = None

    @classmethod
    def of(cls, summary: IssueSummary, *, accepted_excess: Money | None = None) -> Self:
        """Lo que se confirma al aceptar ``summary`` tal como está."""
        return cls(
            lock_version=summary.draft.lock_version,
            number=summary.number,
            issue_date=summary.issue_date,
            due_date=summary.draft.due_date,
            issuer=ShownParty.of(summary.issuer),
            recipient=ShownParty.of(summary.recipient),
            accepted_excess=accepted_excess,
        )

    def is_still(self, summary: IssueSummary) -> bool:
        """Si ``summary`` es lo que se confirmó. La versión del borrador se mira al bloquearlo."""
        now = IssueConfirmation.of(summary, accepted_excess=summary.excess)
        return replace(self, lock_version=now.lock_version) == now


class IssueSummaryOutdatedError(ApplicationError):
    """El número, la fecha o el exceso no son los que se confirmaron: no se emite."""

    slug = "resumen-de-emision-desactualizado"

    def __init__(self, summary: IssueSummary) -> None:
        self.summary = summary
        super().__init__("La factura no es la que se confirmó.")


def fiscal_date(instant: datetime) -> date:
    """Fecha de expedición que corresponde a un instante (calendario español).

    No la de UTC: una factura emitida a las 00:30 en Madrid es de ese día,
    aunque en UTC sea el anterior. Provisional: Canarias va una hora por detrás
    y solo cambiaría la fecha entre las 23:00 y las 00:00 de Canarias;
    pendiente del asesor fiscal y, si hace falta, del perfil fiscal (RF-CF-01).
    Decisión documentada en ADR-012.
    """
    return spain_date(instant)


def series_to_issue(draft: Invoice, professional: Professional | None) -> Series:
    """La serie vigente; una rectificativa lleva siempre la suya."""
    if isinstance(draft, CorrectiveInvoice):
        return draft.series
    return Series.invoices() if professional is None else professional.invoice_series


async def issue_summary(uow: UnitOfWork, draft: Invoice, *, issue_date: date) -> IssueSummary:
    """El resumen de ``draft`` si se emitiera el día ``issue_date``. No cambia nada."""
    if draft.phase_type is BillingPhase.FINAL:
        quote = await source_quote(uow, draft)
        if quote is not None:
            require_issuable_final(draft, await uow.invoices.list_for_quote(quote.id))
    professional = await uow.professional.get()
    customer = await customer_of(uow, draft)
    series = series_to_issue(draft, professional)
    due_date, clash = due_date_to_issue(draft, issue_date, professional), None
    if not isinstance(draft, CorrectiveInvoice):
        printed = await uow.billing_queries.printed_invoice_numbers(issue_date.year)
        clash = series_clash(series, printed)
    ready = draft.with_series(series).with_dates(
        operation_date=draft.operation_date, due_date=due_date
    )
    counter = await uow.series_counters.get(series, issue_date.year)
    tenant = await uow.accounts.get_tenant(draft.tenant_id)
    return IssueSummary(
        view=await invoice_view(uow, ready, today=issue_date),
        number=next_number(series, issue_date.year, counter.last_number),
        issue_date=issue_date,
        issuer=None if missing_issuer_data(professional) else Party.issuer_from(professional),
        recipient=None if missing_recipient_data(customer) else Party.recipient_from(customer),
        clash=clash,
        is_demo=tenant is not None and tenant.kind is TenantKind.DEMO,
        balance_after=(
            await _balance_after(uow, ready, issue_date)
            if isinstance(ready, CorrectiveInvoice)
            else None
        ),
    )


def due_date_to_issue(
    draft: Invoice, issue_date: date, professional: Professional | None
) -> date | None:
    """El vencimiento con el que saldría: el puesto a mano o el del plazo de «Mis datos».

    Una rectificativa a la baja no se cobra, así que no vence. La que sustituye
    a otra hereda su vencimiento, o vence hoy si ya había pasado.
    """
    if isinstance(draft, CorrectiveInvoice):
        if not draft.totals.collectible.is_positive():
            return None
        if draft.due_date is not None:
            return max(draft.due_date, issue_date)
    if draft.due_date is not None or professional is None:
        return draft.due_date
    return issue_date + timedelta(days=professional.payment_days)


async def _balance_after(
    uow: UnitOfWork, draft: CorrectiveInvoice, issue_date: date
) -> InvoiceBalance:
    group = await uow.invoices.list_group([item.invoice_id for item in draft.rectified])
    movements = await uow.payments.list_for([item.id for item in group])
    return balance_once_issued(draft, group, movements, issue_date)


class GetIssueSummary:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, tenant_id: TenantId, invoice_id: InvoiceId) -> IssueSummary:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            draft = await own_invoice(uow, invoice_id)
            require_draft(draft)
            return await issue_summary(uow, draft, issue_date=fiscal_date(self._clock.now()))
