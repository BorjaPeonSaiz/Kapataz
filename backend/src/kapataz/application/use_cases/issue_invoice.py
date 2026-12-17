"""Emisión de una factura (RF-FA-02, RN-F-01, RN-F-04, RN-F-06, RN-F-07, RN-F-13; arquitectura §7).

Todo ocurre en una sola transacción. Si algo falla, se deshace entero y no se
consume ningún número, así que no quedan huecos (RN-F-01). Los bloqueos se
toman en este orden, el mismo en toda operación que añade un registro de
facturación (RN-F-07), para que dos emisiones no se bloqueen entre sí. Antes
que ninguno se comprueba dónde se emite: mientras quede un pendiente legal,
solo en un espacio de demostración (RN-13, ADR-012).

1. la fila del borrador (``get_for_update``), para que nadie cambie sus líneas
   ni lo emita otra vez mientras se numera;
2. la cabeza de la cadena de la cuenta (``lock_head``);
3. el contador de la serie y el año (``series_counters.lock``);
4. si sale de un presupuesto, la fila del presupuesto: así lo pendiente no
   cambia mientras se comprueba (RN-F-11) y después se pone su estado.

En la misma transacción se encola el indexado de la factura para la búsqueda,
si es de las que se indexan (ADR-007, «Bloque 8»; ADR-026).

Las emisiones simultáneas de una cuenta esperan en la cabeza de la cadena,
aunque sean de series distintas; las de cuentas distintas no se esperan entre
sí. Con el contador bloqueado se calcula el resumen de emisión, el mismo que
enseña la hoja de confirmación: si falta algo, si la serie choca con el
histórico o si el número, la fecha o lo que supera lo pendiente no son los que
confirmó el usuario, no se emite.
Las comprobaciones de RN-F-04 y RN-F-13 se hacen después, en ``Invoice.issue``.
"""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID, uuid4

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.fiscal import BillingRecordSubmissionPort
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.repositories import SeriesCounter
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.invoices.common import (
    InvoiceView,
    invoice_view,
    lock_source_quote,
    record_event,
    refresh_quote,
    require_draft,
)
from kapataz.application.use_cases.invoices.issue_summary import (
    IssueConfirmation,
    IssueSummary,
    IssueSummaryOutdatedError,
    fiscal_date,
    issue_summary,
    series_to_issue,
)
from kapataz.application.use_cases.search.index_invoice import may_be_indexed
from kapataz.domain.accounts.model import TenantId, TenantKind, UserId
from kapataz.domain.audit.model import AuditDetail, AuditEventType
from kapataz.domain.billing.billing_record import BillingRecord, SystemInfo, registration_record
from kapataz.domain.billing.errors import (
    InvoiceNotFoundError,
    MissingIssueDataError,
    SeriesNotAvailableError,
)
from kapataz.domain.billing.ids import BillingRecordId, InvoiceId, QuoteId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice
from kapataz.domain.billing.party import IssuerContact, Party
from kapataz.domain.billing.quote import QuoteVersion
from kapataz.domain.clock import Clock


@dataclass(frozen=True, slots=True)
class IssuedInvoice:
    """Resultado de la emisión: la factura, su registro de alta y cómo se enseña."""

    invoice: Invoice
    record: BillingRecord
    view: InvoiceView


class RealInvoicingDisabledError(ApplicationError):
    """Emitir en una cuenta normal con pendientes legales abiertos (RN-13, ADR-012)."""

    slug = "emision-solo-en-demostracion"


class IssueInvoice:
    """Convierte un borrador en una factura numerada e inmutable con su registro encadenado.

    ``system`` es el bloque SistemaInformatico de los registros (ADR-012), y
    ``real_invoicing``, si se puede emitir fuera de la demostración
    (``REAL_INVOICING_ENABLED``).
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subscriptions: SubscriptionPort,
        submission: BillingRecordSubmissionPort,
        system: SystemInfo,
        *,
        real_invoicing: bool,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions
        self._submission = submission
        self._system = system
        self._real_invoicing = real_invoicing
        self._new_id = new_id

    async def execute(
        self,
        tenant_id: TenantId,
        user_id: UserId,
        invoice_id: InvoiceId,
        confirmed: IssueConfirmation | None,
    ) -> IssuedInvoice:
        """``confirmed`` es lo que vio el usuario; la API lo manda siempre.

        Solo es None al cargar los datos de ejemplo, que no tienen hoja.
        """
        await require_active_subscription(self._subscriptions, tenant_id)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await self._require_allowed_here(uow, tenant_id)
            # Bloqueo 1: la fila del borrador.
            draft = await uow.invoices.get_for_update(invoice_id)
            if draft is None:
                raise InvoiceNotFoundError("La factura no existe.")
            require_draft(draft)
            if confirmed is not None:
                draft.ensure_lock_version(confirmed.lock_version)

            # Bloqueo 2: la cabeza de la cadena, siempre antes que el contador
            # (RN-F-07). «Mis datos» también la bloquea al guardar, así que la
            # serie y los datos del emisor ya no cambian hasta el final.
            previous = await uow.billing_chain.lock_head()
            professional = await uow.professional.get()

            # Bloqueo 3: el contador de la serie y del año de la fecha de
            # expedición (RN-F-01). La hora se toma antes porque da el año.
            now = self._clock.now()
            issue_date = fiscal_date(now)
            series = series_to_issue(draft, professional)
            await uow.series_counters.lock(series, issue_date.year)
            # Se lee con el contador bloqueado, para que otra emisión no se
            # cuele entre la comprobación de RN-F-04 y el número.
            last_issue_date = await uow.series_counters.last_issue_date(series)

            # Bloqueo 4: el presupuesto del que sale.
            await lock_source_quote(uow, draft)
            summary = await issue_summary(uow, draft, issue_date=issue_date)
            issuer, recipient = _ready_parties(summary, confirmed)

            # Emisión en el dominio: RN-F-04 con ``last_issue_date`` y RN-F-13
            # con el destinatario y la vivienda copiados de la versión del
            # presupuesto.
            issued = summary.draft.issue(
                number=summary.number,
                issue_date=issue_date,
                issued_at=now,
                issuer=issuer,
                recipient=recipient,
                last_issue_date=last_issue_date,
                quote_version=await self._quote_version(uow, draft),
                issuer_contact=IssuerContact.from_professional(professional),
            )
            await uow.invoices.mark_issued(issued)
            await uow.series_counters.save(
                SeriesCounter(
                    series=summary.draft.series,
                    year=issue_date.year,
                    last_number=summary.number,
                    last_issue_date=issue_date,
                )
            )

            # Registro de alta encadenado con el último de la cuenta (RN-F-07).
            record = registration_record(
                record_id=BillingRecordId(self._new_id()),
                invoice=issued,
                previous=previous,
                system=self._system,
                generated_at=now,
            )
            await uow.billing_chain.append(record)

            # El presupuesto queda facturado o facturado en parte.
            quote_id = await refresh_quote(uow, issued)
            event_type, details = _event(issued, quote_id)
            await record_event(
                uow,
                invoice=issued,
                user_id=user_id,
                event_type=event_type,
                clock=self._clock,
                new_id=self._new_id,
                details=details,
            )
            view = await invoice_view(uow, issued, today=issue_date)

            if may_be_indexed(issued):
                await uow.indexing_queue.enqueue_invoice(tenant_id, issued.id)

            # Envío del registro: no hace nada hasta el Bloque 12 (ADR-012).
            await self._submission.submit(record)

            await uow.commit()
        return IssuedInvoice(invoice=issued, record=record, view=view)

    async def _require_allowed_here(self, uow: UnitOfWork, tenant_id: TenantId) -> None:
        """El tipo de cuenta sale de ``tenants``, nunca de quien llama."""
        if self._real_invoicing:
            return
        tenant = await uow.accounts.get_tenant(tenant_id)
        if tenant is None or tenant.kind is not TenantKind.DEMO:
            msg = "Todavía solo se pueden emitir facturas en la demostración."
            raise RealInvoicingDisabledError(msg)

    @staticmethod
    async def _quote_version(uow: UnitOfWork, draft: Invoice) -> QuoteVersion | None:
        """La versión de la que sale el borrador, o None si no sale de un presupuesto.

        No se bloquea: la versión de un presupuesto aceptado ya no cambia
        (``Quote.revise``) y la clave foránea impide borrarla mientras una
        factura la cite.
        """
        if draft.quote_version_id is None:
            return None
        version = await uow.quotes.get_version(draft.quote_version_id)
        if version is None:
            # Las claves foráneas compuestas impiden un borrador sin su versión.
            msg = "El borrador cita una versión de presupuesto que no existe en la cuenta."
            raise RuntimeError(msg)
        return version


def _ready_parties(
    summary: IssueSummary, confirmed: IssueConfirmation | None
) -> tuple[Party, Party]:
    """Emisor y destinatario si la factura puede salir tal como se confirmó."""
    if summary.view.missing:
        raise MissingIssueDataError(summary.view.missing)
    if summary.clash is not None:
        msg = "Ya hay facturas importadas de este año con esa serie."
        raise SeriesNotAvailableError(msg)
    if confirmed is not None and (
        confirmed.number,
        confirmed.issue_date,
        confirmed.accepted_excess,
    ) != (summary.number, summary.issue_date, summary.excess):
        raise IssueSummaryOutdatedError(summary)
    if summary.issuer is None or summary.recipient is None:  # pragma: no cover
        msg = "Sin datos pendientes, el emisor y el destinatario están completos."
        raise RuntimeError(msg)
    return summary.issuer, summary.recipient


def _event(
    issued: Invoice, quote_id: QuoteId | None
) -> tuple[AuditEventType, dict[str, AuditDetail]]:
    if isinstance(issued, CorrectiveInvoice):
        return AuditEventType.CORRECTIVE_ISSUED, {"correction_type": issued.correction_type.value}
    if issued.phase_type is None:  # pragma: no cover - solo falta en una rectificativa
        msg = "Una factura lleva su fase."
        raise RuntimeError(msg)
    details: dict[str, AuditDetail] = {"phase_type": issued.phase_type.value}
    if quote_id is not None:
        details["source_quote_id"] = quote_id
    return AuditEventType.INVOICE_ISSUED, details
