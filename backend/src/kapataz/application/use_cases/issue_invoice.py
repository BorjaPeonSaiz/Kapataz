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
3. el contador de la serie y el año (``series_counters.lock``).

Las emisiones simultáneas de una cuenta esperan en la cabeza de la cadena,
aunque sean de series distintas; las de cuentas distintas no se esperan entre
sí. Las comprobaciones de RN-F-04, RN-F-06 y RN-F-13 se hacen después, con
todo bloqueado, en ``Invoice.issue``.
"""

from dataclasses import dataclass
from datetime import date, datetime
from uuid import uuid4

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.fiscal import BillingRecordSubmissionPort
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.repositories import SeriesCounter
from kapataz.domain.accounts.model import TenantId, TenantKind
from kapataz.domain.billing.billing_record import BillingRecord, SystemInfo, registration_record
from kapataz.domain.billing.errors import (
    InvoiceAlreadyIssuedError,
    InvoiceNotFoundError,
    MissingIssueDataError,
)
from kapataz.domain.billing.ids import BillingRecordId, InvoiceId
from kapataz.domain.billing.invoice import Invoice, missing_to_issue
from kapataz.domain.billing.numbering import next_number
from kapataz.domain.billing.party import Party
from kapataz.domain.billing.quote import QuoteVersion
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date


@dataclass(frozen=True, slots=True)
class IssuedInvoice:
    """Resultado de la emisión: la factura emitida y su registro de alta."""

    invoice: Invoice
    record: BillingRecord


class RealInvoicingDisabledError(ApplicationError):
    """Emitir en una cuenta normal con pendientes legales abiertos (RN-13, ADR-012)."""

    slug = "emision-solo-en-demostracion"


class IssueInvoice:
    """Convierte un borrador en una factura numerada e inmutable con su registro encadenado.

    ``system`` es el bloque SistemaInformatico de los registros (ADR-012), y
    ``real_invoicing``, si se puede emitir fuera de la demostración
    (``REAL_INVOICING_ENABLED``). Todavía no lo compone ``bootstrap.py``: se
    conecta a la app con el router de facturas (fase 2.2 del Bloque 8). Hasta
    entonces solo lo construyen las pruebas y ``seed_demo``.
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        submission: BillingRecordSubmissionPort,
        system: SystemInfo,
        *,
        real_invoicing: bool,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._submission = submission
        self._system = system
        self._real_invoicing = real_invoicing

    async def execute(self, tenant_id: TenantId, invoice_id: InvoiceId) -> IssuedInvoice:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await self._require_allowed_here(uow, tenant_id)
            # Bloqueo 1: la fila del borrador.
            draft = await uow.invoices.get_for_update(invoice_id)
            if draft is None:
                raise InvoiceNotFoundError("La factura no existe.")
            if draft.is_issued:
                raise InvoiceAlreadyIssuedError("La factura ya está emitida.")

            # Bloqueo 2: la cabeza de la cadena, siempre antes que el contador (RN-F-07).
            previous = await uow.billing_chain.lock_head()

            # Bloqueo 3: el contador de la serie y del año de la fecha de
            # expedición (RN-F-01). La hora se toma antes porque da el año.
            now = self._clock.now()
            issue_date = fiscal_date(now)
            counter = await uow.series_counters.lock(draft.series, issue_date.year)
            # Se lee con el contador bloqueado, para que otra emisión no se
            # cuele entre la comprobación de RN-F-04 y el número.
            last_issue_date = await uow.series_counters.last_issue_date(draft.series)

            # Emisión en el dominio: RN-F-06, RN-F-04 con ``last_issue_date`` y
            # RN-F-13 con el destinatario y la vivienda copiados de la versión
            # del presupuesto.
            issuer, recipient = await self._parties(uow, draft)
            quote_version = await self._quote_version(uow, draft)
            number = next_number(draft.series, issue_date.year, counter.last_number)
            issued = draft.issue(
                number=number,
                issue_date=issue_date,
                issued_at=now,
                issuer=issuer,
                recipient=recipient,
                last_issue_date=last_issue_date,
                quote_version=quote_version,
            )
            await uow.invoices.mark_issued(issued)
            await uow.series_counters.save(
                SeriesCounter(
                    series=counter.series,
                    year=counter.year,
                    last_number=number,
                    last_issue_date=issue_date,
                )
            )

            # Registro de alta encadenado con el último de la cuenta (RN-F-07).
            record = registration_record(
                record_id=BillingRecordId(uuid4()),
                invoice=issued,
                previous=previous,
                system=self._system,
                generated_at=now,
            )
            await uow.billing_chain.append(record)

            # Envío del registro: no hace nada hasta el Bloque 12 (ADR-012).
            await self._submission.submit(record)

            await uow.commit()
        return IssuedInvoice(invoice=issued, record=record)

    async def _require_allowed_here(self, uow: UnitOfWork, tenant_id: TenantId) -> None:
        """El tipo de cuenta sale de ``tenants``, nunca de quien llama."""
        if self._real_invoicing:
            return
        tenant = await uow.accounts.get_tenant(tenant_id)
        if tenant is None or tenant.kind is not TenantKind.DEMO:
            msg = "Todavía solo se pueden emitir facturas en la demostración."
            raise RealInvoicingDisabledError(msg)

    @staticmethod
    async def _parties(uow: UnitOfWork, draft: Invoice) -> tuple[Party, Party]:
        """Emisor y destinatario, o todos los datos obligatorios que faltan a la vez (RN-F-06)."""
        professional = await uow.professional.get()
        customer = await uow.customers.get(draft.customer_id)
        if customer is None:
            # Las claves foráneas compuestas impiden un borrador sin su cliente.
            msg = "El borrador cita un cliente que no existe en la cuenta."
            raise RuntimeError(msg)
        missing = missing_to_issue(draft, professional, customer)
        if missing:
            raise MissingIssueDataError(missing)
        return Party.issuer_from(professional), Party.recipient_from(customer)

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


def fiscal_date(instant: datetime) -> date:
    """Fecha de expedición que corresponde a un instante (calendario español).

    No la de UTC: una factura emitida a las 00:30 en Madrid es de ese día,
    aunque en UTC sea el anterior. Provisional: Canarias va una hora por detrás
    y solo cambiaría la fecha entre las 23:00 y las 00:00 de Canarias;
    pendiente del asesor fiscal y, si hace falta, del perfil fiscal (RF-CF-01).
    Decisión documentada en ADR-012.
    """
    return spain_date(instant)
