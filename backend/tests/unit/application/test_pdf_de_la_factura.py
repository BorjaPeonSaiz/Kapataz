"""Qué se imprime en el PDF de una factura o de su borrador (RF-FA-07, ``docs/08`` §11.1)."""

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from kapataz.application.ports.pdf_render import CommercialDocument, CommercialDocumentKind
from kapataz.application.use_cases.commercial_document import document_party
from kapataz.application.use_cases.invoices.invoice_pdf import (
    DRAFT_FILENAME,
    REDUCED_RATE_PAYMENT_NOTE,
    REVERSE_CHARGE_NOTE,
    InvoicePdf,
    PrintedParties,
    RenderInvoicePdf,
    invoice_document,
)
from kapataz.domain.billing.codes import BillingPhase, CorrectionType, RecipientType
from kapataz.domain.billing.errors import InvoiceNotFoundError
from kapataz.domain.billing.ids import InvoiceId, QuoteVersionId
from kapataz.domain.billing.invoice import Guarantee, Invoice, RectifiedInvoice
from kapataz.domain.billing.numbering import Series
from kapataz.domain.billing.party import IssuerContact
from kapataz.domain.billing.quantity import Percentage
from kapataz.domain.billing.tax import VatTreatment
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.pdf.fake_pdf import FakePdfRender
from tests.billing_support import DirectIssue, add_customer, add_draft, create_account
from tests.demo_support import add_demo_space
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.unit.domain.billing_factories import (
    CUSTOMER,
    GENERAL,
    ISSUER,
    RECIPIENT,
    REDUCED,
    TENANT,
    TODAY,
    corrective,
    draft,
    issue,
    line,
    money,
)

pytestmark = pytest.mark.req("RF-FA-07")

# Las 23:30 UTC del 5 de diciembre ya son el día 6 en España.
NOW = datetime(2026, 12, 5, 23, 30, tzinfo=UTC)
CONTACT = IssuerContact(iban=Iban("ES9121000418450200051332"))


def printed(invoice: Invoice, *, vat_pending: bool = False) -> CommercialDocument:
    return invoice_document(
        invoice,
        parties=PrintedParties(recipient=RECIPIENT, issuer=ISSUER, contact=CONTACT),
        issue_date=TODAY,
        due_date=None,
        vat_pending=vat_pending,
        is_demo=False,
    )


def private(*lines) -> Invoice:
    return draft(
        *lines,
        treatment=REDUCED,
        recipient_type=RecipientType.PRIVATE,
        dwelling_over_two_years=True,
    )


# ------------------------------------------------------------- qué se imprime


@pytest.mark.req("RN-02")
def test_los_importes_son_los_del_dominio():
    invoice = issue(draft(line("100.00", "10"), line("50.00")))
    document = printed(invoice)
    assert [row.amount for row in document.lines] == [money("1000.00"), money("50.00")]
    [tax] = document.tax_rows
    assert (document.base, tax.tax, document.total) == (
        invoice.totals.base,
        invoice.totals.tax,
        invoice.totals.total_amount,
    )
    assert document.amount_due is None, "sin retención ni garantía, es el total"


@pytest.mark.req("RN-F-13")
def test_al_10_se_dicen_las_formas_de_pago_y_al_21_no():
    assert printed(issue(private(line("100.00")))).payment_notes == (REDUCED_RATE_PAYMENT_NOTE,)
    assert printed(issue(draft(line("100.00")))).payment_notes == ()


@pytest.mark.req("RN-F-05")
def test_con_inversion_va_la_mencion_legal_y_la_cuota_a_cero():
    invoice = issue(draft(line("100.00"), treatment=VatTreatment.reverse_charge()))
    document = printed(invoice)
    assert document.legal_mentions == (REVERSE_CHARGE_NOTE,)
    [tax] = document.tax_rows
    assert (tax.rate, tax.tax) == (None, money("0.00"))
    assert printed(issue(draft(line("100.00")))).legal_mentions == ()


@pytest.mark.req("RF-FA-05", "RF-FA-15")
def test_la_retencion_y_la_garantia_dejan_lo_que_se_paga_ahora():
    invoice = draft(line("1000.00")).with_withholding(Percentage(Decimal(15)))
    invoice = invoice.with_guarantee(
        Guarantee(rate=Percentage(Decimal(5)), due_date=date(2027, 12, 16))
    )
    document = printed(invoice)
    assert document.withholding is not None
    assert document.withholding.amount == money("150.00")
    assert document.guarantee is not None
    assert document.guarantee.due_date == date(2027, 12, 16)
    assert document.amount_due == invoice.totals.amount_due
    assert document.total == money("1210.00")


@pytest.mark.req("RF-FA-10")
def test_solo_un_anticipo_o_una_certificacion_dicen_su_fase():
    version = QuoteVersionId(uuid4())
    advance = Invoice.advance(
        id=InvoiceId(uuid4()),
        tenant_id=TENANT,
        customer_id=CUSTOMER,
        quote_version_id=version,
        series=Series.invoices(),
        treatment=GENERAL,
        gross_amount=money("500.00"),
        line_description="Anticipo",
        created_at=NOW,
    )
    progress = draft(line("100.00"), phase_type=BillingPhase.PROGRESS, quote_version_id=version)
    assert printed(advance).phase == "Anticipo"
    assert printed(progress).phase == "Certificación"
    assert printed(draft(line("100.00"))).phase is None


def _rectified(correction_type: CorrectionType) -> RectifiedInvoice:
    original = issue(draft(line("1000.00")), 9)
    assert original.number is not None
    assert original.issue_date is not None
    substitution = correction_type is CorrectionType.SUBSTITUTION
    return RectifiedInvoice(
        invoice_id=original.id,
        number=original.number,
        issue_date=original.issue_date,
        rectified_base=original.totals.base if substitution else None,
        rectified_tax=original.totals.tax if substitution else None,
    )


@pytest.mark.req("RF-FA-04", "RN-F-03")
def test_una_rectificativa_dice_que_rectifica_por_que_y_como():
    kind = CorrectionType.SUBSTITUTION
    document = printed(
        corrective(line("800.00"), rectified=(_rectified(kind),), correction_type=kind)
    )
    assert document.kind is CommercialDocumentKind.CORRECTIVE_INVOICE
    assert document.correction is not None
    assert document.correction.rectified == (("F-2026-0009", TODAY),)
    assert document.correction.reason == "Trabajos no realizados"
    assert document.correction.replaced == (money("1000.00"), money("210.00"))
    assert document.iban == "ES91 2100 0418 4502 0005 1332"


@pytest.mark.req("RF-FA-04", "RN-F-03")
def test_una_rectificativa_a_la_baja_no_dice_como_pagarla():
    document = printed(
        corrective(line("-100.00"), rectified=(_rectified(CorrectionType.DIFFERENCE),))
    )
    assert document.correction is not None
    assert document.correction.replaced is None
    assert document.iban is None
    assert document.payment_notes == ()


def test_con_el_iva_pendiente_no_se_inventa_el_total():
    document = printed(private(line("100.00")), vat_pending=True)
    assert document.tax_rows == ()
    assert (document.total, document.amount_due) == (None, None)
    assert document.payment_notes == ()


def test_la_fecha_de_operacion_solo_sale_si_es_otra():
    other = draft(line("100.00")).with_dates(operation_date=date(2026, 11, 2), due_date=None)
    assert printed(other).operation_date == date(2026, 11, 2)
    same = draft(line("100.00")).with_dates(operation_date=TODAY, due_date=None)
    assert printed(same).operation_date is None


@pytest.mark.parametrize(
    ("stored", "shown"), [("+34612345678", "612 345 678"), ("+351912345678", "+351912345678")]
)
def test_el_contacto_se_imprime_con_el_telefono_legible(stored, shown):
    contact = IssuerContact(trade_name="Reformas E.", phone=PhoneNumber(stored))
    party = document_party(ISSUER, contact)
    assert (party.trade_name, party.phone, party.email) == ("Reformas E.", shown, None)


# ------------------------------------------------------------- el caso de uso


class Scene:
    def __init__(self, *, with_professional: bool = True) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.clock = FrozenClock(NOW)
        self.tenant_id = asyncio.run(
            create_account(self.factory, with_professional=with_professional)
        )
        self.customer_id = asyncio.run(add_customer(self.factory, self.tenant_id))
        self.render = FakePdfRender()

    def draft(self) -> InvoiceId:
        return asyncio.run(add_draft(self.factory, self.tenant_id, self.customer_id))

    def issue(self, invoice_id: InvoiceId) -> Invoice:
        use_case = DirectIssue(self.factory, self.clock)
        return asyncio.run(use_case.execute(self.tenant_id, invoice_id)).invoice

    def pdf(self, invoice_id: InvoiceId) -> InvoicePdf:
        use_case = RenderInvoicePdf(self.factory, self.clock, self.render)
        return asyncio.run(use_case.execute(self.tenant_id, invoice_id))


def test_un_borrador_no_lleva_numero_y_usa_lo_que_tendria_hoy_en_espana():
    scene = Scene()
    found = scene.pdf(scene.draft())
    document = scene.render.documents[-1]
    assert found.is_draft
    assert found.pdf.filename == DRAFT_FILENAME
    assert document.is_draft
    assert document.number is None
    assert document.issue_date == date(2026, 12, 6)
    assert document.due_date == date(2027, 1, 5)
    assert document.issuer is not None


def test_un_borrador_se_ve_sin_mis_datos():
    scene = Scene(with_professional=False)
    scene.pdf(scene.draft())
    assert scene.render.documents[-1].issuer is None


def test_una_emitida_lleva_su_numero_y_ninguna_marca():
    scene = Scene()
    invoice = scene.issue(scene.draft())
    found = scene.pdf(invoice.id)
    document = scene.render.documents[-1]
    assert not found.is_draft
    assert found.pdf.filename == "F-2026-0001.pdf"
    assert (document.number, document.is_draft, document.is_demo) == ("F-2026-0001", False, False)
    assert document.issue_date == invoice.issue_date


@pytest.mark.req("RN-F-02")
def test_el_de_una_emitida_no_cambia_con_los_datos_de_hoy():
    scene = Scene()
    invoice = scene.issue(scene.draft())
    scene.pdf(invoice.id)

    async def rename() -> None:
        async with scene.factory() as uow:
            await uow.set_tenant(scene.tenant_id)
            professional = await uow.professional.get()
            customer = await uow.customers.get(scene.customer_id)
            assert professional is not None
            assert customer is not None
            await uow.professional.save(
                replace(professional, name="Otro nombre", iban=CONTACT.iban)
            )
            await uow.customers.save(replace(customer, name="Otra clienta", address=None))
            await uow.commit()

    asyncio.run(rename())
    scene.pdf(invoice.id)
    before, after = scene.render.documents
    assert before == after


@pytest.mark.req("RN-10")
def test_la_factura_de_otra_cuenta_no_existe_y_no_se_genera_nada():
    scene = Scene()
    invoice_id = scene.draft()
    scene.tenant_id = asyncio.run(create_account(scene.factory))
    for missing in (invoice_id, InvoiceId(uuid4())):
        with pytest.raises(InvoiceNotFoundError):
            scene.pdf(missing)
    assert scene.render.documents == []


@pytest.mark.req("RN-13", "RN-F-09")
def test_en_la_demostracion_lleva_su_marca():
    scene = Scene()
    scene.tenant_id = asyncio.run(add_demo_space(scene.factory, scene.tenant_id))
    scene.customer_id = asyncio.run(add_customer(scene.factory, scene.tenant_id))
    scene.pdf(scene.draft())
    assert scene.render.documents[-1].is_demo
