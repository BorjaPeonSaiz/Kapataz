"""Qué se imprime en el PDF de un presupuesto y qué enseña la hoja de envío (RF-PR-06, RF-PR-08)."""

import asyncio
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from kapataz.application.use_cases.quotes.common import QuoteVersionNotFoundError
from kapataz.application.use_cases.quotes.quote_pdf import (
    BUSINESS_VAT_NOTE,
    TWO_RATES_NOTE,
    GetQuoteSendSummary,
    QuoteSendSummary,
    RenderQuotePdf,
)
from kapataz.domain.accounts.model import Tenant, TenantId
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.errors import MissingQuoteData, QuoteNotFoundError
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.pdf.fake_pdf import FakePdfRender
from tests.billing_support import SEED_AT, add_customer, create_account
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.quote_support import add_quote, draft_version, quote_line

pytestmark = pytest.mark.req("RF-PR-06")

# Las 23:30 UTC del 5 de diciembre ya son el día 6 en España.
NOW = datetime(2026, 12, 5, 23, 30, tzinfo=UTC)
TODAY = date(2026, 12, 6)


class Scene:
    def __init__(self, *, with_professional: bool = True) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.tenant_id = asyncio.run(
            create_account(self.factory, with_professional=with_professional)
        )
        self.customer_id = asyncio.run(add_customer(self.factory, self.tenant_id))
        self.render = FakePdfRender()

    def quote(self, **options):
        return asyncio.run(add_quote(self.factory, self.tenant_id, self.customer_id, **options))

    def pdf(self, quote_id: QuoteId, number: int | None = None, tenant_id: TenantId | None = None):
        use_case = RenderQuotePdf(self.factory, FrozenClock(NOW), self.render)
        return asyncio.run(use_case.execute(tenant_id or self.tenant_id, quote_id, number))

    def document(self, quote_id: QuoteId, number: int | None = None):
        self.pdf(quote_id, number)
        return self.render.documents[-1]

    def summary(self, quote_id: QuoteId) -> QuoteSendSummary:
        use_case = GetQuoteSendSummary(self.factory, FrozenClock(NOW))
        return asyncio.run(use_case.execute(self.tenant_id, quote_id))


def test_un_borrador_lleva_la_marca_y_las_fechas_de_enviarlo_hoy_en_espana():
    scene = Scene()
    quote = scene.quote()
    document = scene.document(quote.id)
    assert document.is_draft
    assert not document.is_demo
    assert document.issue_date == TODAY
    assert document.valid_until == date(2027, 1, 5)
    assert document.number == str(quote.number)


def test_un_enviado_lleva_la_fecha_del_envio_y_ninguna_marca():
    scene = Scene()
    quote = scene.quote(sent_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC))
    document = scene.document(quote.id)
    assert not document.is_draft
    assert document.issue_date == date(2026, 12, 1)
    assert document.valid_until == date(2026, 12, 31)


def test_el_nombre_del_fichero_es_el_numero_y_la_version_sin_datos_del_cliente():
    scene = Scene()
    quote = scene.quote(sent_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC))
    assert scene.pdf(quote.id).filename == f"{quote.number}.pdf"

    async def revise() -> None:
        async with scene.factory() as uow:
            await uow.set_tenant(scene.tenant_id)
            found = await uow.quotes.get(quote.id)
            assert found is not None
            version = draft_version(2, created_at=NOW)
            await uow.quotes.save(found.revise(version))
            await uow.commit()

    asyncio.run(revise())
    assert scene.pdf(quote.id).filename == f"{quote.number}-v2.pdf"
    assert scene.document(quote.id).is_draft
    # La versión 1 sigue siendo la que se envió: sin marca.
    assert scene.pdf(quote.id, 1).filename == f"{quote.number}.pdf"
    assert not scene.document(quote.id, 1).is_draft
    with pytest.raises(QuoteVersionNotFoundError):
        scene.pdf(quote.id, 3)


@pytest.mark.req("RN-02")
def test_los_importes_son_los_del_dominio_y_con_dos_tipos_se_avisa():
    scene = Scene()
    version = draft_version(
        1,
        quote_line("100.00", discount=Percentage.of("0")),
        quote_line("50.00", outside_works=True),
    )
    document = scene.document(scene.quote(version=version).id)
    assert [row.amount for row in document.lines] == [Money.of("1200"), Money.of("600")]
    assert document.lines[0].discount is None, "un descuento del 0 % no se imprime"
    assert [str(row.rate.percent) for row in document.tax_rows if row.rate] == ["10", "21"]
    assert document.base == Money.of("1800")
    assert document.total == Money.of("2046")
    assert document.totals_notes == (TWO_RATES_NOTE,)


def test_a_una_empresa_se_le_avisa_de_la_inversion_del_sujeto_pasivo():
    scene = Scene()
    version = draft_version(recipient_type=RecipientType.BUSINESS, dwelling_over_two_years=None)
    assert scene.document(scene.quote(version=version).id).totals_notes == (BUSINESS_VAT_NOTE,)


def test_un_borrador_incompleto_se_puede_ver_sin_inventar_el_iva():
    scene = Scene()
    version = draft_version(1, quote_line(None), recipient_type=None, dwelling_over_two_years=None)
    document = scene.document(scene.quote(version=version).id)
    assert document.vat_pending
    assert document.total is None
    assert document.tax_rows == ()
    assert document.lines[0].unit_price is None
    assert document.lines[0].amount is None


def test_sin_los_datos_del_profesional_el_documento_no_lleva_emisor():
    scene = Scene(with_professional=False)
    quote_id = scene.quote().id
    assert scene.document(quote_id).issuer is None
    # Enviado así, el PDF se quedaría sin emisor: la hoja de envío lo pide (docs/07 §6.2).
    assert scene.summary(quote_id).missing == (MissingQuoteData(MissingQuoteData.ISSUER),)
    with_data = Scene()
    assert with_data.summary(with_data.quote().id).missing == ()


@pytest.mark.req("RN-10")
def test_el_presupuesto_de_otra_cuenta_no_existe_y_no_se_genera_nada():
    scene = Scene()
    quote = scene.quote()
    other = asyncio.run(create_account(scene.factory))
    with pytest.raises(QuoteNotFoundError):
        scene.pdf(quote.id, tenant_id=other)
    with pytest.raises(QuoteNotFoundError):
        scene.pdf(QuoteId(uuid4()))
    assert scene.render.documents == []


@pytest.mark.req("RN-13")
def test_en_el_espacio_de_demostracion_el_documento_lleva_su_marca_tambien_enviado():
    scene = Scene()

    async def demo_space() -> TenantId:
        async with scene.factory() as uow:
            await uow.set_tenant(scene.tenant_id)
            parent = await uow.accounts.get_tenant(scene.tenant_id)
            assert parent is not None
            demo = Tenant.demo_of(parent, SEED_AT)
            await uow.accounts.add_tenant(demo)
            await uow.commit()
        return demo.id

    scene.tenant_id = asyncio.run(demo_space())
    scene.customer_id = asyncio.run(add_customer(scene.factory, scene.tenant_id))
    quote = scene.quote(sent_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC))
    assert scene.document(quote.id).is_demo
    assert scene.summary(quote.id).is_demo


@pytest.mark.req("RF-PR-08")
def test_la_hoja_de_envio_ensena_la_validez_desde_hoy_y_lo_que_falta():
    scene = Scene()
    ready = scene.summary(scene.quote().id)
    assert ready.valid_until == date(2027, 1, 5)
    assert ready.missing == ()
    assert not ready.is_demo
    assert ready.totals.total is not None
    incomplete = scene.summary(
        scene.quote(sequence=2, version=draft_version(recipient_type=None)).id
    )
    assert incomplete.missing == (MissingQuoteData(MissingQuoteData.RECIPIENT_TYPE),)
    assert incomplete.totals.total is None
