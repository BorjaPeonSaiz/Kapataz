"""El PDF de una factura o de su borrador (RF-FA-07, RN-F-09, ``docs/08`` §11.1).

- ``invoice_document`` decide qué se imprime: función pura. Los importes salen
  de la factura (RN-02) y nada interno llega al documento: ni el trabajo
  adicional, ni qué es material, ni el IVA que tenga que ingresar el
  profesional.
- **El de una emitida no cambia:** las partes, el contacto y el IBAN son las
  copias que guarda la factura (ADR-010), nunca los datos de hoy.
- **El de un borrador** lleva «BORRADOR», no lleva número y usa los datos y las
  fechas que tendría si se emitiera hoy. Se ve, pero no se comparte ni se
  descarga (E6): no es una factura.
- Sin QR ni mención a VERI*FACTU hasta el Bloque 12.
"""

from dataclasses import dataclass
from datetime import date
from typing import Final

from kapataz.application.ports.pdf_render import (
    CommercialDocument,
    CommercialDocumentKind,
    DocumentCorrection,
    DocumentGuarantee,
    DocumentLine,
    DocumentTaxRow,
    DocumentWithholding,
    PdfRenderPort,
)
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.use_cases.commercial_document import (
    RenderedPdf,
    document_party,
    is_demo_space,
    printed_discount,
)
from kapataz.application.use_cases.invoices.common import customer_of, invoice_view, own_invoice
from kapataz.application.use_cases.invoices.issue_summary import due_date_to_issue, fiscal_date
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import BillingPhase
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Invoice
from kapataz.domain.billing.party import IssuerContact, Party, PartyCopy, SentParties
from kapataz.domain.billing.tax import REVERSE_CHARGE_MENTION, TaxRate
from kapataz.domain.clock import Clock

DRAFT_FILENAME: Final = "borrador-factura.pdf"
REVERSE_CHARGE_NOTE: Final = (
    f"{REVERSE_CHARGE_MENTION}, art. 84.Uno.2.º f) de la Ley 37/1992 del IVA."
)
# RN-F-13: con otra forma de pago, la obra pierde el 10 %.
REDUCED_RATE_PAYMENT_NOTE: Final = (
    "Para aplicar el 10 % de IVA, el pago tiene que hacerse con tarjeta, transferencia, cheque "
    "nominativo o ingreso en cuenta (Real Decreto-ley 29/2026)."
)
_PHASE_LABELS: Final = {
    BillingPhase.ADVANCE: "Anticipo",
    BillingPhase.PROGRESS: "Certificación",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class PrintedParties:
    """Con qué partes se imprime: las copias de una emitida o, en un borrador, las de hoy."""

    recipient: Party | PartyCopy
    issuer: Party | PartyCopy | None
    contact: IssuerContact | None


@dataclass(frozen=True, slots=True)
class InvoicePdf:
    pdf: RenderedPdf
    is_draft: bool


def invoice_document(
    invoice: Invoice,
    *,
    parties: PrintedParties,
    issue_date: date,
    due_date: date | None,
    vat_pending: bool,
    is_demo: bool,
) -> CommercialDocument:
    """``issue_date`` y ``due_date`` son los suyos o, en un borrador, los de emitirlo hoy."""
    totals = invoice.totals
    corrective = invoice if isinstance(invoice, CorrectiveInvoice) else None
    contact = parties.contact
    # Lo que no se cobra (una rectificativa a la baja) no lleva cómo pagarlo.
    payable = totals.collectible.is_positive()
    iban = contact.iban if contact is not None and payable else None
    reduced = payable and not vat_pending and invoice.treatment.rate == TaxRate.reduced()
    return CommercialDocument(
        kind=(
            CommercialDocumentKind.INVOICE
            if corrective is None
            else CommercialDocumentKind.CORRECTIVE_INVOICE
        ),
        number=None if invoice.number is None else str(invoice.number),
        phase=None if invoice.phase_type is None else _PHASE_LABELS.get(invoice.phase_type),
        issue_date=issue_date,
        operation_date=None if invoice.operation_date == issue_date else invoice.operation_date,
        due_date=due_date,
        issuer=None if parties.issuer is None else document_party(parties.issuer, contact),
        recipient=document_party(parties.recipient),
        subject=invoice.description,
        correction=None if corrective is None else _correction(corrective),
        lines=tuple(
            DocumentLine(
                description=line.description,
                quantity=line.quantity,
                unit=line.unit,
                unit_price=line.unit_price,
                discount=printed_discount(line.discount),
                amount=line.base,
            )
            for line in invoice.lines
        ),
        base=totals.base,
        tax_rows=(
            ()
            if vat_pending
            else (DocumentTaxRow(rate=invoice.treatment.rate, base=totals.base, tax=totals.tax),)
        ),
        total=None if vat_pending else totals.total_amount,
        vat_pending=vat_pending,
        withholding=(
            None
            if invoice.withholding_rate is None
            else DocumentWithholding(rate=invoice.withholding_rate, amount=totals.withholding)
        ),
        guarantee=(
            None
            if invoice.guarantee is None
            else DocumentGuarantee(
                rate=invoice.guarantee.rate,
                due_date=invoice.guarantee.due_date,
                amount=totals.guarantee,
            )
        ),
        amount_due=(
            None
            if vat_pending or (invoice.withholding_rate is None and invoice.guarantee is None)
            else totals.amount_due
        ),
        legal_mentions=(REVERSE_CHARGE_NOTE,) if invoice.treatment.is_reverse_charge else (),
        iban=None if iban is None else iban.printed,
        payment_notes=(REDUCED_RATE_PAYMENT_NOTE,) if reduced else (),
        is_draft=not invoice.is_issued,
        is_demo=is_demo,
    )


def _correction(corrective: CorrectiveInvoice) -> DocumentCorrection:
    return DocumentCorrection(
        rectified=tuple((str(item.number), item.issue_date) for item in corrective.rectified),
        reason=corrective.reason,
        replaced=corrective.rectified_totals,
    )


class RenderInvoicePdf:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock, render: PdfRenderPort) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._render = render

    async def execute(self, tenant_id: TenantId, invoice_id: InvoiceId) -> InvoicePdf:
        """El PDF de la factura. Una de otra cuenta no existe (RN-10). No cambia nada."""
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            invoice = await own_invoice(uow, invoice_id)
            is_demo = await is_demo_space(uow, tenant_id)
            document = (
                _issued_document(invoice, is_demo=is_demo)
                if invoice.is_issued
                else await _draft_document(
                    uow, invoice, today=fiscal_date(self._clock.now()), is_demo=is_demo
                )
            )
        # Fuera de la transacción: maquetar no necesita la base de datos.
        content = await self._render.render(document)
        filename = DRAFT_FILENAME if document.number is None else f"{document.number}.pdf"
        return InvoicePdf(RenderedPdf(filename, content), is_draft=not invoice.is_issued)


def _issued_document(invoice: Invoice, *, is_demo: bool) -> CommercialDocument:
    if invoice.recipient is None or invoice.issue_date is None:  # pragma: no cover - las lleva
        msg = "Una emitida lleva sus partes y su fecha."
        raise RuntimeError(msg)
    return invoice_document(
        invoice,
        parties=PrintedParties(
            recipient=invoice.recipient, issuer=invoice.issuer, contact=invoice.issuer_contact
        ),
        issue_date=invoice.issue_date,
        due_date=invoice.due_date,
        vat_pending=False,
        is_demo=is_demo,
    )


async def _draft_document(
    uow: UnitOfWork, draft: Invoice, *, today: date, is_demo: bool
) -> CommercialDocument:
    professional = await uow.professional.get()
    current = SentParties.of(await customer_of(uow, draft), professional)
    view = await invoice_view(uow, draft, today=today)
    return invoice_document(
        draft,
        parties=PrintedParties(
            recipient=current.recipient, issuer=current.issuer, contact=current.issuer_contact
        ),
        issue_date=today,
        due_date=due_date_to_issue(draft, today, professional),
        vat_pending=view.vat_pending,
        is_demo=is_demo,
    )
