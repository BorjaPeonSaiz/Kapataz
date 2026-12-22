"""El resumen que se confirma y la emisión que solo sale si coincide (``docs/08`` §9)."""

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from kapataz.application.use_cases.invoices.issue_summary import (
    GetIssueSummary,
    IssueConfirmation,
    IssueSummary,
    IssueSummaryOutdatedError,
)
from kapataz.application.use_cases.issue_invoice import IssuedInvoice, IssueInvoice
from kapataz.domain.audit.model import AuditEventType
from kapataz.domain.billing.errors import (
    InvoiceAlreadyIssuedError,
    InvoiceModifiedError,
    MissingIssueDataError,
    SeriesNotAvailableError,
)
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.fiscal.null_submission import NullBillingRecordSubmission
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import (
    ISSUER_TAX_ID,
    SYSTEM,
    DirectIssue,
    account_user,
    add_corrective_draft,
    issuable_drafts,
    use_series,
)
from tests.demo_support import add_demo_space
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = [pytest.mark.req("RF-FA-02")]

NOW = datetime(2026, 12, 16, 10, tzinfo=UTC)


class Scene:
    """Una cuenta con dos borradores listos para emitir."""

    def __init__(self) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.clock = FrozenClock(NOW)
        self.tenant, [self.first, self.second] = asyncio.run(issuable_drafts(self.factory, 2))

    def summary(self, invoice_id: InvoiceId) -> IssueSummary:
        use_case = GetIssueSummary(self.factory, self.clock)
        return asyncio.run(use_case.execute(self.tenant, invoice_id))

    def confirm(self, invoice_id: InvoiceId, seen: IssueSummary) -> IssuedInvoice:
        use_case = IssueInvoice(
            self.factory,
            self.clock,
            FakeSubscriptions(),
            NullBillingRecordSubmission(),
            SYSTEM,
            real_invoicing=True,
        )
        user = asyncio.run(account_user(self.factory, self.tenant))
        confirmed = IssueConfirmation.of(seen)
        return asyncio.run(use_case.execute(self.tenant, user, invoice_id, confirmed))

    def issue_directly(self, invoice_id: InvoiceId) -> IssuedInvoice:
        return asyncio.run(DirectIssue(self.factory, self.clock).execute(self.tenant, invoice_id))

    def nothing_issued(self) -> bool:
        state = self.factory.state
        return not state.counters and not state.billing_records


def _f(sequence: int, year: int = 2026) -> DocumentNumber:
    return DocumentNumber(Series.invoices(), year, sequence)


@pytest.mark.req("RN-F-06")
def test_el_resumen_es_lo_que_despues_se_emite():
    scene = Scene()
    seen = scene.summary(scene.first)

    assert (seen.number, seen.issue_date) == (_f(1), date(2026, 12, 16))
    # El vencimiento sale del plazo de «Mis datos» (30 días).
    assert seen.draft.due_date == date(2027, 1, 15)
    assert (seen.view.missing, seen.clash, seen.is_demo) == ((), None, False)
    assert seen.issuer is not None
    assert seen.issuer.tax_id == ISSUER_TAX_ID
    assert scene.nothing_issued()

    issued = scene.confirm(scene.first, seen).invoice
    assert (issued.number, issued.issue_date, issued.due_date) == (
        seen.number,
        seen.issue_date,
        seen.draft.due_date,
    )
    assert issued.totals == seen.draft.totals
    with pytest.raises(InvoiceAlreadyIssuedError):
        scene.summary(scene.first)


@pytest.mark.req("RN-F-01")
def test_si_otra_se_emite_antes_no_se_emite_con_otro_numero_sin_avisar():
    scene = Scene()
    seen = scene.summary(scene.second)
    scene.issue_directly(scene.first)

    with pytest.raises(IssueSummaryOutdatedError) as error:
        scene.confirm(scene.second, seen)

    fresh = error.value.summary
    assert fresh.number == _f(2)
    assert not scene.factory.state.invoices[scene.second].is_issued
    # Con el resumen nuevo, sí.
    assert scene.confirm(scene.second, fresh).invoice.number == _f(2)


@pytest.mark.req("RN-F-04")
def test_si_ha_cambiado_el_dia_se_vuelve_a_confirmar():
    scene = Scene()
    seen = scene.summary(scene.first)
    scene.clock.advance(timedelta(days=1))

    with pytest.raises(IssueSummaryOutdatedError) as error:
        scene.confirm(scene.first, seen)

    assert error.value.summary.issue_date == date(2026, 12, 17)
    assert scene.nothing_issued()


def test_si_el_borrador_ha_cambiado_desde_la_hoja_no_se_emite():
    scene = Scene()
    seen = scene.summary(scene.first)
    draft = scene.factory.state.invoices[scene.first]
    scene.factory.state.invoices[scene.first] = replace(draft, lock_version=1)

    with pytest.raises(InvoiceModifiedError):
        scene.confirm(scene.first, seen)
    assert scene.nothing_issued()


@pytest.mark.req("RN-F-02")
def test_un_toque_doble_emite_una_sola_vez():
    scene = Scene()
    seen = scene.summary(scene.first)
    scene.confirm(scene.first, seen)

    with pytest.raises(InvoiceAlreadyIssuedError):
        scene.confirm(scene.first, seen)
    assert len(scene.factory.state.billing_records) == 1


@pytest.mark.req("RN-F-01")
def test_con_una_serie_que_choca_con_las_importadas_no_se_emite():
    # Decisión de Borja (16/12/2026): guardar «Mis datos» avisa; emitir se impide.
    scene = Scene()
    scene.factory.billing_queries.printed_numbers = ("F-2026/12",)
    seen = scene.summary(scene.first)
    assert seen.clash is not None
    assert (seen.clash.example, seen.clash.proposed) == ("F-2026/12", Series("FK"))

    with pytest.raises(SeriesNotAvailableError):
        scene.confirm(scene.first, seen)
    assert scene.nothing_issued()

    # Con otra serie en «Mis datos», el mismo borrador sale.
    asyncio.run(use_series(scene.factory, scene.tenant, Series("FK")))
    issued = scene.confirm(scene.first, scene.summary(scene.first)).invoice
    assert str(issued.number) == "FK-2026-0001"


@pytest.mark.req("RN-F-03")
def test_una_rectificativa_va_en_su_serie_aunque_la_de_las_facturas_choque():
    scene = Scene()
    original = scene.issue_directly(scene.first).invoice
    corrective = asyncio.run(
        add_corrective_draft(scene.factory, scene.tenant, original.customer_id, original)
    )
    scene.factory.billing_queries.printed_numbers = ("F-2026/12",)
    asyncio.run(use_series(scene.factory, scene.tenant, Series("FK")))

    seen = scene.summary(corrective)
    # Esta sube lo facturado, así que se cobra y tiene plazo.
    assert (str(seen.number), seen.clash) == ("R-2026-0001", None)
    assert seen.draft.due_date == date(2027, 1, 15)
    issued = scene.confirm(corrective, seen).invoice
    assert str(issued.number) == "R-2026-0001"
    event = list(scene.factory.state.audit_events.values())[-1]
    assert event.event_type is AuditEventType.CORRECTIVE_ISSUED
    assert dict(event.details) == {"correction_type": "difference"}


@pytest.mark.req("RN-F-06")
def test_un_vencimiento_puesto_a_mano_que_ya_paso_hay_que_cambiarlo():
    scene = Scene()
    draft = scene.factory.state.invoices[scene.first]
    scene.factory.state.invoices[scene.first] = draft.with_dates(
        operation_date=None, due_date=date(2026, 12, 15)
    )
    seen = scene.summary(scene.first)

    assert seen.view.missing == ("due_date",)
    with pytest.raises(MissingIssueDataError) as error:
        scene.confirm(scene.first, seen)
    assert error.value.missing == ("due_date",)


@pytest.mark.req("RF-FA-08")
def test_la_emision_queda_en_el_registro_con_quien_y_que_fase():
    scene = Scene()
    scene.confirm(scene.first, scene.summary(scene.first))

    [event] = scene.factory.state.audit_events.values()
    assert event.event_type is AuditEventType.INVOICE_ISSUED
    assert (event.subject_id, event.user_id) == (
        scene.first,
        asyncio.run(account_user(scene.factory, scene.tenant)),
    )
    assert dict(event.details) == {"phase_type": "full"}


@pytest.mark.req("RN-F-02")
def test_la_emitida_copia_el_contacto_de_mis_datos_y_ya_no_cambia_con_el():
    scene = Scene()

    async def save_phone(phone: str) -> None:
        async with scene.factory() as uow:
            await uow.set_tenant(scene.tenant)
            professional = await uow.professional.get()
            assert professional is not None
            changed = replace(professional, phone=PhoneNumber.parse(phone))
            await uow.professional.save(changed)
            await uow.commit()

    asyncio.run(save_phone("600000001"))
    scene.confirm(scene.first, scene.summary(scene.first))
    asyncio.run(save_phone("600000002"))

    contact = scene.factory.state.invoices[scene.first].issuer_contact
    assert contact is not None
    assert contact.phone == PhoneNumber.parse("600000001")


@pytest.mark.req("RF-CF-04")
def test_en_la_demostracion_el_resumen_dice_que_lleva_la_marca():
    scene = Scene()
    demo = asyncio.run(add_demo_space(scene.factory, scene.tenant))
    draft = replace(scene.factory.state.invoices[scene.first], tenant_id=demo)
    scene.factory.state.invoices[scene.first] = draft
    customer = scene.factory.state.customers[draft.customer_id]
    scene.factory.state.customers[draft.customer_id] = replace(customer, tenant_id=demo)
    scene.tenant = demo

    seen = scene.summary(scene.first)
    assert seen.is_demo
    assert seen.issuer is None
    assert seen.view.missing == ("issuer_name", "issuer_tax_id", "issuer_address")


async def _change_professional(scene: Scene, **changes) -> None:
    async with scene.factory() as uow:
        await uow.set_tenant(scene.tenant)
        professional = await uow.professional.get()
        assert professional is not None
        await uow.professional.save(replace(professional, **changes))
        await uow.commit()


async def _change_customer(scene: Scene, invoice_id: InvoiceId, **changes) -> None:
    async with scene.factory() as uow:
        await uow.set_tenant(scene.tenant)
        invoice = await uow.invoices.get(invoice_id)
        assert invoice is not None
        customer = await uow.customers.get(invoice.customer_id)
        assert customer is not None
        await uow.customers.save(replace(customer, **changes))
        await uow.commit()


@pytest.mark.req("RN-F-06")
@pytest.mark.parametrize(
    "change",
    [
        # Otro plazo de cobro: vencería otro día.
        lambda scene: _change_professional(scene, payment_days=60),
        # Otro nombre del emisor.
        lambda scene: _change_professional(scene, name="Reformas Nuevas"),
        # Otro domicilio del cliente.
        lambda scene: _change_customer(scene, scene.first, address="Calle Nueva 2, Madrid"),
    ],
    ids=["vencimiento", "emisor", "destinatario"],
)
def test_si_otra_pestana_cambia_mis_datos_o_el_cliente_no_se_emite(change):
    """R8-B-10: no sale con un vencimiento o unas partes que no se vieron en la hoja."""
    scene = Scene()
    seen = scene.summary(scene.first)
    asyncio.run(change(scene))

    with pytest.raises(IssueSummaryOutdatedError) as error:
        scene.confirm(scene.first, seen)

    assert scene.nothing_issued()
    assert scene.confirm(scene.first, error.value.summary).invoice.is_issued
