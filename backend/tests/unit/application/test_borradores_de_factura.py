"""Borradores de factura: sueltos, desde un presupuesto, edición y borrado (``docs/08`` §8)."""

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

import pytest

from kapataz.application.use_cases.documents.common import CustomerNotFoundError
from kapataz.application.use_cases.invoices.common import InvoiceView
from kapataz.application.use_cases.invoices.create_invoice_drafts import (
    CreateInvoiceDraft,
    InvoiceQuote,
    PhaseRequest,
)
from kapataz.application.use_cases.invoices.delete_invoice_draft import DeleteInvoiceDraft
from kapataz.application.use_cases.invoices.get_invoice import GetInvoice
from kapataz.application.use_cases.invoices.update_invoice_draft import (
    InvoiceDraftInput,
    InvoiceLineInput,
    UpdateInvoiceDraft,
)
from kapataz.application.use_cases.quotes.common import QuoteLineNotFoundError
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.codes import BillingPhase, LineOrigin, RecipientType
from kapataz.domain.billing.errors import (
    InvalidInvoiceError,
    InvalidTaxRateError,
    InvoiceAlreadyIssuedError,
    InvoiceModifiedError,
    InvoiceNotFoundError,
    MixedVatLinesError,
    PhaseNotAvailableError,
    QuoteNotFoundError,
)
from kapataz.domain.billing.ids import InvoiceId, QuoteId, QuoteLineId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.quote import Quote, QuoteLine, QuoteStatus
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from kapataz.domain.customers.model import CustomerId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import DirectIssue, account_user, add_customer, create_account
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.quote_support import add_quote, draft_version, quote_line

pytestmark = [pytest.mark.req("RF-FA-01")]

NOW = datetime(2026, 12, 16, 10, tzinfo=UTC)
SENT = datetime(2026, 12, 1, 10, tzinfo=UTC)
GENERAL = VatTreatment.taxed(TaxRate.general())
REDUCED = VatTreatment.taxed(TaxRate.reduced())


class Scene:
    def __init__(self) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.clock = FrozenClock(NOW)
        self.subscriptions = FakeSubscriptions()
        self.tenant = asyncio.run(create_account(self.factory))
        self.user = asyncio.run(account_user(self.factory, self.tenant))
        self.customer = asyncio.run(add_customer(self.factory, self.tenant))

    def create(self, customer: CustomerId | None = None) -> InvoiceView:
        use_case = CreateInvoiceDraft(self.factory, self.clock, self.subscriptions)
        return asyncio.run(
            use_case.execute(self.tenant, self.user, customer or self.customer, "Cambiar un grifo")
        )

    def accepted_quote(self, *lines: QuoteLine, **changes: Any) -> Quote:
        version = draft_version(1, *lines, subject="Reforma de baño", **changes)
        quote = asyncio.run(
            add_quote(self.factory, self.tenant, self.customer, sent_at=SENT, version=version)
        )
        accepted = quote.accept()
        self.factory.state.quotes[quote.id] = accepted
        return accepted

    def invoice(self, quote_id: QuoteId, *, reverse_charge: bool = False) -> list[InvoiceView]:
        use_case = InvoiceQuote(self.factory, self.clock, self.subscriptions)
        request = PhaseRequest(phase=BillingPhase.FULL, reverse_charge=reverse_charge)
        return list(asyncio.run(use_case.execute(self.tenant, self.user, quote_id, request)))

    def update(self, view: InvoiceView, **changes: Any) -> InvoiceView:
        data = replace(_content(view), **changes)
        use_case = UpdateInvoiceDraft(self.factory, self.clock, self.subscriptions)
        return asyncio.run(
            use_case.execute(self.tenant, view.invoice.id, view.invoice.lock_version, data)
        )

    def read(self, invoice_id: InvoiceId) -> InvoiceView:
        return asyncio.run(GetInvoice(self.factory, self.clock).execute(self.tenant, invoice_id))

    def delete(self, view: InvoiceView) -> None:
        use_case = DeleteInvoiceDraft(self.factory, self.clock, self.subscriptions)
        asyncio.run(
            use_case.execute(self.tenant, self.user, view.invoice.id, view.invoice.lock_version)
        )

    def issue(self, view: InvoiceView) -> None:
        direct = DirectIssue(self.factory, self.clock)
        asyncio.run(direct.execute(self.tenant, view.invoice.id))

    def status(self, quote: Quote) -> QuoteStatus:
        return self.factory.state.quotes[quote.id].status

    def events(self) -> list[tuple[AuditEventType, dict[str, Any]]]:
        return [
            (event.event_type, dict(event.details))
            for event in self.factory.state.audit_events.values()
        ]


def _content(view: InvoiceView) -> InvoiceDraftInput:
    """El contenido tal como lo devolvería la pantalla sin cambiar nada."""
    invoice = view.invoice
    return InvoiceDraftInput(
        customer_id=invoice.customer_id,
        description=invoice.description,
        lines=tuple(
            InvoiceLineInput(
                description=line.description,
                quantity=line.quantity,
                unit=line.unit,
                unit_price=line.unit_price,
                discount=line.discount,
                is_material=line.is_material,
                outside_works=line.outside_works,
                quote_line_id=line.quote_line_id,
            )
            for line in invoice.lines
        ),
        recipient_type=view.recipient_type,
        dwelling_over_two_years=view.dwelling_over_two_years,
        reverse_charge=invoice.treatment.is_reverse_charge,
        withholding_rate=invoice.withholding_rate,
        guarantee=invoice.guarantee,
        operation_date=invoice.operation_date,
        due_date=invoice.due_date,
    )


def _line(price: str = "100.00", **changes: Any) -> InvoiceLineInput:
    values: dict[str, Any] = {
        "description": "Mano de obra",
        "quantity": Quantity.one(),
        "unit": "h",
        "unit_price": Money.of(price),
    }
    return InvoiceLineInput(**{**values, **changes})


# ------------------------------------------------------------------ factura suelta


def test_una_suelta_nace_sin_numero_y_dice_lo_que_le_falta():
    scene = Scene()
    view = scene.create()

    assert view.invoice.number is None
    assert view.quote is None
    assert view.vat_pending
    assert view.missing == ("lines", "recipient_type")
    assert scene.read(view.invoice.id) == view
    assert scene.factory.state.counters == {}


@pytest.mark.req("RF-FA-08")
def test_crear_y_borrar_quedan_en_el_registro_y_editar_no():
    scene = Scene()
    view = scene.update(scene.create(), lines=(_line(),))
    scene.delete(view)

    assert scene.events() == [
        (AuditEventType.INVOICE_DRAFT_CREATED, {}),
        (AuditEventType.INVOICE_DRAFT_DELETED, {}),
    ]
    with pytest.raises(InvoiceNotFoundError):
        scene.read(view.invoice.id)


@pytest.mark.req("RN-10")
def test_el_cliente_tiene_que_ser_de_la_cuenta():
    scene = Scene()
    with pytest.raises(CustomerNotFoundError):
        scene.create(CustomerId(uuid4()))
    view = scene.create()
    with pytest.raises(CustomerNotFoundError):
        scene.update(view, customer_id=CustomerId(uuid4()))


@pytest.mark.req("RN-F-13")
def test_el_iva_sale_de_los_datos_de_la_obra_y_no_se_elige():
    scene = Scene()
    view = scene.update(scene.create(), lines=(_line(),))
    assert (view.invoice.treatment, view.vat_pending) == (GENERAL, True)

    reduced = scene.update(view, recipient_type=RecipientType.PRIVATE, dwelling_over_two_years=True)
    assert (reduced.invoice.treatment, reduced.vat_pending) == (REDUCED, False)
    assert reduced.missing == ()
    assert [warning.value for warning in reduced.warnings] == ["bank_payment_required"]

    # Con demasiado material, la obra entera vuelve al 21 %.
    material = scene.update(reduced, lines=(_line(), _line("90.00", is_material=True)))
    assert material.invoice.treatment == GENERAL
    assert [warning.value for warning in material.warnings] == ["material_over_limit"]


@pytest.mark.req("RF-FA-05")
def test_la_inversion_del_sujeto_pasivo_solo_cabe_con_una_empresa():
    scene = Scene()
    view = scene.create()
    with pytest.raises(InvalidTaxRateError):
        scene.update(view, lines=(_line(),), reverse_charge=True)
    business = scene.update(
        view, lines=(_line(),), recipient_type=RecipientType.BUSINESS, reverse_charge=True
    )
    assert business.invoice.treatment == VatTreatment.reverse_charge()
    assert business.invoice.totals.tax == Money.zero()


@pytest.mark.req("RN-F-13")
def test_al_diez_por_ciento_lo_que_no_es_obra_no_cabe_en_la_misma_factura():
    scene = Scene()
    with pytest.raises(MixedVatLinesError):
        scene.update(
            scene.create(),
            lines=(_line(), _line("300.00", outside_works=True)),
            recipient_type=RecipientType.PRIVATE,
            dwelling_over_two_years=True,
        )


def test_otra_pestana_que_guardo_antes_no_se_pisa():
    scene = Scene()
    opened = scene.create()
    scene.update(opened, description="Cambiar dos grifos")

    with pytest.raises(InvoiceModifiedError):
        scene.update(opened, description="Otra cosa")
    with pytest.raises(InvoiceModifiedError):
        scene.delete(opened)
    assert scene.read(opened.invoice.id).invoice.description == "Cambiar dos grifos"


@pytest.mark.req("RN-F-02")
def test_una_emitida_ni_se_edita_ni_se_borra():
    scene = Scene()
    view = scene.update(scene.create(), lines=(_line(),), recipient_type=RecipientType.BUSINESS)
    scene.issue(view)
    issued = scene.read(view.invoice.id)

    assert issued.invoice.is_issued
    assert issued.missing == ()
    with pytest.raises(InvoiceAlreadyIssuedError):
        scene.update(issued, description="Otra")
    with pytest.raises(InvoiceAlreadyIssuedError):
        scene.delete(issued)


# ------------------------------------------------------------ desde un presupuesto


@pytest.mark.req("RF-PR-07")
@pytest.mark.req("RF-FA-08")
def test_todo_de_una_vez_copia_el_presupuesto():
    scene = Scene()
    quote = scene.accepted_quote(quote_line("24.50"))
    [view] = scene.invoice(quote.id)

    [line] = view.invoice.lines
    [source] = quote.current_version.lines
    assert (line.description, line.unit, line.unit_price) == ("Alicatado", "m2", source.unit_price)
    assert (line.origin, line.quote_line_id) == (LineOrigin.QUOTE, source.id)
    assert view.invoice.description == "Reforma de baño"
    assert view.invoice.treatment == REDUCED
    assert view.quote is not None
    assert view.quote.number == quote.number
    # El destinatario y la vivienda se enseñan, pero están en el presupuesto.
    assert (view.recipient_type, view.dwelling_over_two_years) == (RecipientType.PRIVATE, True)
    assert view.invoice.recipient_type is None
    assert scene.events() == [(AuditEventType.INVOICE_DRAFT_CREATED, {"source_quote_id": quote.id})]


@pytest.mark.req("RN-F-13")
@pytest.mark.req("RF-PR-04")
def test_con_dos_tipos_de_iva_salen_dos_borradores_y_se_factura_en_dos_pasos():
    scene = Scene()
    quote = scene.accepted_quote(
        quote_line("500.00"), quote_line("300.00", description="Lavadora", outside_works=True)
    )
    works, outside = scene.invoice(quote.id)

    assert (works.invoice.treatment, outside.invoice.treatment) == (REDUCED, GENERAL)
    assert [line.description for line in outside.invoice.lines] == ["Lavadora"]
    assert not outside.vat_pending
    # El de la obra va primero también al listarlos, que ordena por la fecha (R8-B-09).
    assert works.invoice.created_at < outside.invoice.created_at
    scene.issue(works)
    assert scene.status(quote) is QuoteStatus.PARTIALLY_INVOICED
    scene.issue(outside)
    assert scene.status(quote) is QuoteStatus.INVOICED
    with pytest.raises(PhaseNotAvailableError) as error:
        scene.invoice(quote.id)
    assert error.value.reason == PhaseNotAvailableError.QUOTE_INVOICED


@pytest.mark.req("RF-FA-10")
def test_no_se_prepara_dos_veces_y_al_borrar_el_borrador_vuelve_a_poderse():
    scene = Scene()
    quote = scene.accepted_quote()
    [view] = scene.invoice(quote.id)
    with pytest.raises(PhaseNotAvailableError) as error:
        scene.invoice(quote.id)
    assert error.value.reason == PhaseNotAvailableError.ALREADY_PREPARED

    scene.delete(view)
    assert len(scene.invoice(quote.id)) == 1


@pytest.mark.req("RF-PR-04")
def test_al_borrar_el_borrador_que_quedaba_el_presupuesto_queda_facturado():
    scene = Scene()
    quote = scene.accepted_quote(quote_line("500.00"), quote_line("300.00", outside_works=True))
    works, outside = scene.invoice(quote.id)
    scene.issue(works)
    assert scene.status(quote) is QuoteStatus.PARTIALLY_INVOICED
    scene.delete(outside)

    # La obra está facturada y no queda ningún borrador (ADR-033).
    assert scene.status(quote) is QuoteStatus.INVOICED


@pytest.mark.req("RF-FA-10")
@pytest.mark.req("RN-10")
def test_solo_se_factura_un_presupuesto_aceptado_de_la_cuenta():
    scene = Scene()
    sent = asyncio.run(
        add_quote(scene.factory, scene.tenant, scene.customer, sent_at=SENT, sequence=7)
    )
    with pytest.raises(PhaseNotAvailableError) as error:
        scene.invoice(sent.id)
    assert error.value.reason == PhaseNotAvailableError.QUOTE_NOT_ACCEPTED

    foreign = scene.accepted_quote()
    scene.tenant = asyncio.run(create_account(scene.factory))
    with pytest.raises(QuoteNotFoundError):
        scene.invoice(foreign.id)


@pytest.mark.req("RF-FA-12")
def test_una_linea_anadida_es_trabajo_adicional_y_la_del_presupuesto_lo_sigue_siendo():
    scene = Scene()
    [view] = scene.invoice(scene.accepted_quote().id)
    [line] = _content(view).lines
    edited = scene.update(
        view, lines=(replace(line, quantity=Quantity.one()), _line(description="Otro enchufe"))
    )

    assert [line.origin for line in edited.invoice.lines] == [
        LineOrigin.QUOTE,
        LineOrigin.ADDITIONAL,
    ]
    assert edited.invoice.treatment == REDUCED


def test_las_lineas_del_presupuesto_se_citan_una_vez_y_existen():
    scene = Scene()
    [view] = scene.invoice(scene.accepted_quote().id)
    [line] = _content(view).lines
    with pytest.raises(InvalidInvoiceError):
        scene.update(view, lines=(line, line))
    unknown = replace(line, quote_line_id=QuoteLineId(uuid4()))
    with pytest.raises(QuoteLineNotFoundError):
        scene.update(view, lines=(unknown,))
    # Una suelta no cita ninguna.
    with pytest.raises(QuoteLineNotFoundError):
        scene.update(scene.create(), lines=(line,))


@pytest.mark.req("RN-F-13")
def test_el_cliente_y_el_destinatario_son_los_del_presupuesto():
    scene = Scene()
    other = asyncio.run(add_customer(scene.factory, scene.tenant, tax_id=None))
    [view] = scene.invoice(scene.accepted_quote().id)
    with pytest.raises(InvalidInvoiceError):
        scene.update(view, customer_id=other)
    with pytest.raises(InvalidInvoiceError):
        scene.update(view, recipient_type=RecipientType.BUSINESS, dwelling_over_two_years=None)


def test_la_retencion_el_vencimiento_y_la_descripcion_se_guardan():
    scene = Scene()
    view = scene.update(
        scene.create(),
        lines=(_line(),),
        recipient_type=RecipientType.BUSINESS,
        withholding_rate=Percentage.of(15),
        due_date=date(2027, 1, 31),
        description=None,
    )
    assert view.invoice.totals.withholding == Money.of("15.00")
    assert view.invoice.due_date == date(2027, 1, 31)
    assert view.missing == ("description",)


def test_se_ofrece_la_retencion_de_la_ultima_factura_a_una_empresa_sin_aplicarla():
    scene = Scene()
    assert scene.create().last_withholding is None
    first = scene.update(
        scene.create(),
        lines=(_line(),),
        recipient_type=RecipientType.BUSINESS,
        withholding_rate=Percentage.of(15),
    )
    scene.issue(first)

    view = scene.read(scene.create().invoice.id)

    assert view.last_withholding == Percentage.of(15)
    assert view.invoice.withholding_rate is None
    assert view.invoice.totals.withholding == Money.zero()
    # Una emitida no lo lleva: ya no se edita.
    assert scene.read(first.invoice.id).last_withholding is None
