"""El doble en memoria se comporta como los repositorios SQL (M-08).

Las pruebas de los casos de uso corren con ``MemoryUnitOfWorkFactory``. Si el
doble se aparta de PostgreSQL, una prueba unitaria puede pasar con un código
que en producción falla. Cada prueba de este módulo corre dos veces, con el
doble y con PostgreSQL real, y exige lo mismo a los dos: errores y mensajes,
lo que guarda ``mark_issued``, el orden de los cobros, las rectificadas que
admite ``add_draft`` y, en los presupuestos (Bloque 7), el bloqueo optimista,
las reglas KZQ01 y KZQ02, la numeración, el listado y sus búsquedas, el
catálogo, el buscador de clientes y el registro de eventos.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from kapataz.application.errors import (
    BillingRuleError,
    QuoteIdentityImmutableError,
    SentQuoteVersionImmutableError,
)
from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.application.ports.repositories import QuoteCursor
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.audit.model import AuditActor, AuditEvent, AuditEventId, AuditEventType
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.errors import (
    InvoiceAlreadyIssuedError,
    InvoiceModifiedError,
    InvoiceNotFoundError,
    QuoteModifiedError,
)
from kapataz.domain.billing.ids import InvoiceId, PaymentId, QuoteId
from kapataz.domain.billing.invoice import Invoice, RectifiedInvoice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.payment import Payment, PaymentMethod
from kapataz.domain.billing.quantity import Percentage
from kapataz.domain.billing.quote import Quote, QuoteStatus
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from kapataz.domain.catalog.concepts import DismissedSuggestion
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId, CatalogItemOrigin
from kapataz.domain.customers.errors import DuplicateCustomerTaxIdError
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.errors import DataModifiedError
from kapataz.infrastructure.clock import FrozenClock
from tests.billing_support import (
    SEED_AT,
    add_accepted_quote,
    add_customer,
    add_draft_from_quote,
    corrective_of,
    create_account,
    draft_invoice,
)
from tests.documents_support import add_approved
from tests.fakes.memory_uow import MemoryIntegrityError, MemoryUnitOfWorkFactory
from tests.integration.persistence.conftest import ISSUE_AT, issue_new, issue_use_case
from tests.quote_support import add_named_customer, add_quote, draft_version, quote_line

IMMUTABLE = (
    "^" + re.escape("Una factura emitida no se modifica; se corrige con una rectificativa.") + "$"
)
NOT_FOUND = "^" + re.escape("La factura no existe.") + "$"
QUOTE_MODIFIED = "^" + re.escape("El presupuesto ha cambiado desde que lo abriste.") + "$"


@pytest.fixture(params=["memoria", "postgresql"])
def factory(request: pytest.FixtureRequest) -> UnitOfWorkFactory:
    if request.param == "memoria":
        return MemoryUnitOfWorkFactory()
    app_factory: UnitOfWorkFactory = request.getfixturevalue("app_factory")
    return app_factory


def _in_tenant[T](
    factory: UnitOfWorkFactory, tenant_id: TenantId, action: Callable[[UnitOfWork], Awaitable[T]]
) -> T:
    async def run() -> T:
        async with factory() as uow:
            await uow.set_tenant(tenant_id)
            result = await action(uow)
            await uow.commit()
            return result

    return asyncio.run(run())


async def _add_payment(payment: Payment, uow: UnitOfWork) -> None:
    await uow.payments.add(payment)


async def _add_draft(invoice: Invoice, uow: UnitOfWork) -> None:
    await uow.invoices.add_draft(invoice)


@pytest.mark.req("RN-F-02")
def test_una_emitida_da_los_mismos_errores_en_los_dos(factory: Any) -> None:
    tenant_id, [issued] = issue_new(factory)
    invoice = issued.invoice

    with pytest.raises(InvoiceAlreadyIssuedError, match=IMMUTABLE):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.add_draft(invoice))
    with pytest.raises(InvoiceAlreadyIssuedError, match=IMMUTABLE):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.save_draft(invoice))
    with pytest.raises(InvoiceAlreadyIssuedError, match=IMMUTABLE):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.delete_draft(invoice.id))
    with pytest.raises(InvoiceAlreadyIssuedError, match=IMMUTABLE):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.mark_issued(invoice))


@pytest.mark.req("RF-FA-01")
def test_un_borrador_que_no_existe_da_el_mismo_error_en_los_dos(factory: Any) -> None:
    tenant_id, [issued] = issue_new(factory)
    missing = InvoiceId(uuid4())
    ghost = replace(draft_invoice(tenant_id, issued.invoice.customer_id), id=missing)

    with pytest.raises(InvoiceNotFoundError, match=NOT_FOUND):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.save_draft(ghost))
    with pytest.raises(InvoiceNotFoundError, match=NOT_FOUND):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.delete_draft(missing))


@pytest.mark.req("RF-FA-01")
def test_el_bloqueo_optimista_de_una_factura_es_el_mismo_en_los_dos(factory: Any) -> None:
    tenant_id = asyncio.run(create_account(factory))
    customer_id = asyncio.run(add_named_customer(factory, tenant_id, "Cliente Ejemplo"))
    draft = draft_invoice(tenant_id, customer_id)
    _in_tenant(factory, tenant_id, partial(_add_draft, draft))
    edited = draft.with_description("Reforma de cocina")

    saved = _in_tenant(factory, tenant_id, lambda uow: uow.invoices.save_draft(edited))

    assert saved == replace(edited, lock_version=1)
    assert _in_tenant(factory, tenant_id, lambda uow: uow.invoices.get(draft.id)) == saved
    with pytest.raises(InvoiceModifiedError):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.save_draft(edited))


@pytest.mark.req("RF-PR-04")
@pytest.mark.req("RN-10")
def test_las_facturas_de_un_presupuesto_son_las_mismas_en_los_dos(factory: Any) -> None:
    tenant_id = asyncio.run(create_account(factory))
    customer_id = asyncio.run(add_named_customer(factory, tenant_id, "Cliente Ejemplo"))
    version = asyncio.run(
        add_accepted_quote(
            factory,
            tenant_id,
            customer_id,
            recipient_type=RecipientType.PRIVATE,
            dwelling_over_two_years=True,
        )
    )
    treatment = VatTreatment.taxed(TaxRate.reduced())
    ids = {
        asyncio.run(
            add_draft_from_quote(factory, tenant_id, customer_id, version, treatment=treatment)
        )
        for _ in range(2)
    }
    # Una suelta no es de ningún presupuesto.
    _in_tenant(factory, tenant_id, partial(_add_draft, draft_invoice(tenant_id, customer_id)))
    quote_id = _in_tenant(factory, tenant_id, lambda uow: uow.quotes.quote_id_of(version.id))
    assert quote_id is not None

    found = _in_tenant(factory, tenant_id, lambda uow: uow.invoices.list_for_quote(quote_id))
    locked = _in_tenant(factory, tenant_id, lambda uow: uow.quotes.get_for_update(quote_id))

    assert {invoice.id for invoice in found} == ids
    assert all(invoice.lines[0].quote_line_id == version.lines[0].id for invoice in found)
    assert locked == _in_tenant(factory, tenant_id, lambda uow: uow.quotes.get(quote_id))
    other = asyncio.run(create_account(factory))
    assert _in_tenant(factory, other, lambda uow: uow.invoices.list_for_quote(quote_id)) == ()
    assert _in_tenant(factory, other, lambda uow: uow.quotes.quote_id_of(version.id)) is None
    assert _in_tenant(factory, other, lambda uow: uow.quotes.get_for_update(quote_id)) is None


@pytest.mark.req("RN-F-02")
@pytest.mark.req("RF-FA-02")
def test_mark_issued_deja_las_lineas_del_borrador(factory: Any) -> None:
    tenant_id, [issued] = issue_new(factory)

    stored = _in_tenant(factory, tenant_id, lambda uow: uow.invoices.get(issued.invoice.id))

    assert stored is not None
    assert stored.is_issued
    assert stored.lines == issued.invoice.lines
    assert stored.number == issued.invoice.number


@pytest.mark.req("RF-FA-06")
def test_los_cobros_salen_por_fecha_de_cobro_de_registro_e_id(factory: Any) -> None:
    tenant_id, [issued] = issue_new(factory)

    def payment(paid_at: date, created_at: datetime) -> Payment:
        return Payment(
            id=PaymentId(uuid4()),
            tenant_id=tenant_id,
            invoice_id=issued.invoice.id,
            amount=Money.of("10.00"),
            paid_at=paid_at,
            method=PaymentMethod.TRANSFER,
            created_at=created_at,
        )

    late = payment(date(2026, 11, 25), datetime(2026, 11, 25, 9, tzinfo=UTC))
    early_registered_late = payment(date(2026, 11, 20), datetime(2026, 11, 26, 9, tzinfo=UTC))
    early = payment(date(2026, 11, 20), datetime(2026, 11, 20, 9, tzinfo=UTC))
    # Se guardan en desorden, cada uno en su transacción.
    for item in (late, early_registered_late, early):
        _in_tenant(factory, tenant_id, partial(_add_payment, item))

    loaded = _in_tenant(factory, tenant_id, lambda uow: uow.payments.list_for([issued.invoice.id]))

    assert loaded == (early, early_registered_late, late)


@pytest.mark.req("RN-F-03")
def test_una_rectificativa_solo_cita_facturas_emitidas_de_su_cuenta(factory: Any) -> None:
    tenant_id, [issued] = issue_new(factory)
    customer_id = issued.invoice.customer_id
    draft = draft_invoice(tenant_id, customer_id)
    _in_tenant(factory, tenant_id, lambda uow: uow.invoices.add_draft(draft))
    corrective = corrective_of(tenant_id, customer_id, issued.invoice)
    # Un borrador citado como si estuviera emitido (el dominio solo ve el número).
    of_a_draft = replace(
        corrective,
        id=InvoiceId(uuid4()),
        rectified=(
            RectifiedInvoice(
                invoice_id=draft.id,
                number=DocumentNumber(Series.invoices(), 2026, 99),
                issue_date=date(2026, 11, 18),
            ),
        ),
    )
    of_nothing = replace(
        of_a_draft,
        id=InvoiceId(uuid4()),
        rectified=(replace(of_a_draft.rectified[0], invoice_id=InvoiceId(uuid4())),),
    )

    for wrong in (of_a_draft, of_nothing):
        with pytest.raises((MemoryIntegrityError, DBAPIError, BillingRuleError)):
            _in_tenant(factory, tenant_id, partial(_add_draft, wrong))
    # La de una emitida sí entra.
    _in_tenant(factory, tenant_id, lambda uow: uow.invoices.add_draft(corrective))


# ------------------------------------------------------------- presupuestos


def _account_with_customer(factory: Any, name: str = "Cliente Ejemplo") -> tuple[TenantId, Any]:
    tenant_id = asyncio.run(create_account(factory))
    return tenant_id, asyncio.run(add_named_customer(factory, tenant_id, name))


@pytest.mark.req("RF-PR-04")
def test_el_bloqueo_optimista_es_el_mismo_en_los_dos(factory: Any) -> None:
    tenant_id, customer_id = _account_with_customer(factory)
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id))
    revised = quote.revise(draft_version(1, quote_line("30.00")))

    saved = _in_tenant(factory, tenant_id, lambda uow: uow.quotes.save(revised))
    assert saved.lock_version == 1
    assert _in_tenant(factory, tenant_id, lambda uow: uow.quotes.get(quote.id)) == saved
    # Otra pestaña guarda sobre la copia que leyó antes: 409 en los dos.
    with pytest.raises(QuoteModifiedError, match=QUOTE_MODIFIED):
        _in_tenant(factory, tenant_id, lambda uow: uow.quotes.save(revised))
    # Un presupuesto que no existe en la cuenta, igual.
    other_tenant, other_customer = _account_with_customer(factory)
    foreign = asyncio.run(add_quote(factory, other_tenant, other_customer))
    with pytest.raises(QuoteModifiedError, match=QUOTE_MODIFIED):
        _in_tenant(
            factory, tenant_id, lambda uow: uow.quotes.save(replace(foreign, tenant_id=tenant_id))
        )


@pytest.mark.req("RF-PR-04")
def test_el_numero_y_el_cliente_no_cambian_en_los_dos(factory: Any) -> None:
    tenant_id, customer_id = _account_with_customer(factory)
    other_customer = asyncio.run(add_named_customer(factory, tenant_id, "Otra Clienta"))
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id))

    for changed in (
        replace(quote, customer_id=other_customer),
        replace(quote, number=DocumentNumber(Series.quotes(), 2026, 99)),
    ):
        with pytest.raises(QuoteIdentityImmutableError):
            _in_tenant(factory, tenant_id, partial(_save_quote, changed))
    assert _in_tenant(factory, tenant_id, lambda uow: uow.quotes.get(quote.id)) == quote


@pytest.mark.req("RF-PR-04")
def test_una_version_enviada_no_se_borra_en_los_dos(factory: Any) -> None:
    tenant_id, customer_id = _account_with_customer(factory)
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id, sent_at=SEED_AT))
    # La enviada sustituida por otra versión 1 sin enviar: sería borrarla.
    rewritten = replace(quote, status=QuoteStatus.DRAFT, versions=(draft_version(1),))

    with pytest.raises(SentQuoteVersionImmutableError):
        _in_tenant(factory, tenant_id, partial(_save_quote, rewritten))

    # Una versión nueva sin enviar sí se descarta, y vuelve la enviada.
    revised = quote.revise(draft_version(2, quote_line("31.00")))
    revised = _in_tenant(factory, tenant_id, partial(_save_quote, revised))
    discarded = _in_tenant(factory, tenant_id, partial(_save_quote, revised.discard_new_version()))
    assert _in_tenant(factory, tenant_id, lambda uow: uow.quotes.get(quote.id)) == discarded
    assert discarded.versions == quote.versions


@pytest.mark.req("RF-PR-05")
def test_el_numero_siguiente_es_el_mismo_en_los_dos(factory: Any) -> None:
    tenant_id, customer_id = _account_with_customer(factory)
    other_tenant, other_customer = _account_with_customer(factory)
    asyncio.run(add_quote(factory, tenant_id, customer_id, sequence=7))
    asyncio.run(add_quote(factory, tenant_id, customer_id, sequence=3))
    asyncio.run(add_quote(factory, other_tenant, other_customer, sequence=40))
    series = Series.quotes()

    def next_of(year: int) -> DocumentNumber:
        return _in_tenant(factory, tenant_id, lambda uow: uow.quotes.next_number(series, year))

    assert next_of(2026) == DocumentNumber(series, 2026, 8)
    assert next_of(2027) == DocumentNumber(series, 2027, 1)


@pytest.mark.req("RF-PR-04")
def test_el_listado_y_sus_cuentas_son_los_mismos_en_los_dos(factory: Any) -> None:
    tenant_id, maria = _account_with_customer(factory, "María Núñez")
    jose = asyncio.run(add_named_customer(factory, tenant_id, "José Pérez"))
    other_tenant, other_customer = _account_with_customer(factory, "María Otra")
    first = asyncio.run(add_quote(factory, tenant_id, maria, sequence=1))
    second = asyncio.run(
        add_quote(
            factory,
            tenant_id,
            jose,
            sequence=2,
            created_at=SEED_AT + timedelta(hours=1),
            version=draft_version(created_at=SEED_AT + timedelta(hours=1), subject="Baño 50%"),
        )
    )
    third = asyncio.run(
        add_quote(
            factory,
            tenant_id,
            maria,
            sequence=3,
            created_at=SEED_AT + timedelta(hours=2),
            sent_at=SEED_AT + timedelta(hours=3),
        )
    )
    asyncio.run(add_quote(factory, other_tenant, other_customer, sequence=1))

    def page(**query: Any) -> list[tuple[Any, str]]:
        query = {"statuses": None, "search": None, "after": None, "limit": 10} | query
        items = _in_tenant(factory, tenant_id, lambda uow: uow.quotes.list_page(**query))
        return [(item.quote.id, item.customer_name) for item in items]

    assert page() == [
        (third.id, "María Núñez"),
        (second.id, "José Pérez"),
        (first.id, "María Núñez"),
    ]
    # Sin acentos ni mayúsculas, en el cliente, el número o el asunto.
    assert [quote_id for quote_id, _ in page(search="maria nunez")] == [third.id, first.id]
    assert [quote_id for quote_id, _ in page(search="p-2026-0002")] == [second.id]
    assert [quote_id for quote_id, _ in page(search="BANO")] == [second.id]
    # Un % de la búsqueda es una letra, no un comodín.
    assert [quote_id for quote_id, _ in page(search="50%")] == [second.id]
    assert page(search="5%0") == []
    assert [quote_id for quote_id, _ in page(statuses={QuoteStatus.SENT})] == [third.id]
    cursor = QuoteCursor(created_at=second.created_at, id=second.id)
    assert [quote_id for quote_id, _ in page(after=cursor)] == [first.id]
    assert [quote_id for quote_id, _ in page(limit=1)] == [third.id]

    counts = _in_tenant(factory, tenant_id, lambda uow: uow.quotes.count_by_status(search=None))
    assert counts == {QuoteStatus.DRAFT: 2, QuoteStatus.SENT: 1}
    numbers = _in_tenant(
        factory, tenant_id, lambda uow: uow.quotes.numbers_of({first.id, QuoteId(uuid4())})
    )
    assert numbers == {first.id: first.number}


@pytest.mark.req("RF-PR-04")
def test_los_caducables_son_los_mismos_en_los_dos(factory: Any) -> None:
    tenant_id, customer_id = _account_with_customer(factory)
    sent = asyncio.run(add_quote(factory, tenant_id, customer_id, sent_at=SEED_AT))
    asyncio.run(add_quote(factory, tenant_id, customer_id, sequence=2))
    valid_until = sent.current_version.valid_until
    assert valid_until is not None

    def expirable(today: date) -> tuple[QuoteId, ...]:
        return _in_tenant(factory, tenant_id, lambda uow: uow.quotes.expirable(today))

    assert expirable(valid_until) == ()
    assert expirable(valid_until + timedelta(days=1)) == (sent.id,)


@pytest.mark.req("RF-CF-02")
def test_el_catalogo_y_el_buscador_de_clientes_son_los_mismos_en_los_dos(factory: Any) -> None:
    tenant_id, _ = _account_with_customer(factory, "Ángela Ruiz")
    asyncio.run(add_named_customer(factory, tenant_id, "Bruno Gil"))
    light = _catalog_item(tenant_id, "Punto de luz")
    tile = _catalog_item(tenant_id, "Alicatado")

    async def add_items(uow: UnitOfWork) -> None:
        await uow.catalog.add(light)
        await uow.catalog.add(tile)

    _in_tenant(factory, tenant_id, add_items)
    archived = light.archive(clock=FrozenClock(SEED_AT))
    _in_tenant(factory, tenant_id, lambda uow: uow.catalog.save(archived))

    def items(**query: Any) -> tuple[Any, ...]:
        query = {"archived": False, "search": None, "limit": 10} | query
        return _in_tenant(factory, tenant_id, lambda uow: uow.catalog.list_items(**query))

    assert items() == (tile,)
    assert items(archived=True) == (archived,)
    assert items(search="ALICA") == (tile,)
    assert _in_tenant(
        factory, tenant_id, lambda uow: uow.catalog.active_with_concept("alicatado")
    ) == (tile,)
    assert (
        _in_tenant(factory, tenant_id, lambda uow: uow.catalog.active_with_concept("punto de luz"))
        == ()
    )

    def names(text: str | None) -> list[str]:
        found = _in_tenant(factory, tenant_id, lambda uow: uow.customers.search(text, limit=10))
        return [customer.name for customer in found]

    assert names(None) == ["Ángela Ruiz", "Bruno Gil"]
    assert names("angela") == ["Ángela Ruiz"]
    assert names("_") == []


@pytest.mark.req("RF-CF-02")
@pytest.mark.req("RN-10")
def test_las_sugerencias_descartadas_son_las_mismas_en_los_dos(factory: Any) -> None:
    tenant_id, _ = _account_with_customer(factory)
    other_tenant, _ = _account_with_customer(factory)
    light = DismissedSuggestion.of("Punto de luz", "ud")
    any_unit = DismissedSuggestion.of("Alicatado", None)

    async def dismiss(uow: UnitOfWork) -> None:
        await uow.catalog.dismiss_suggestion(tenant_id, light, at=SEED_AT)
        await uow.catalog.dismiss_suggestion(tenant_id, any_unit, at=SEED_AT + timedelta(minutes=1))
        # Repetirla no la duplica ni le cambia la hora.
        await uow.catalog.dismiss_suggestion(tenant_id, light, at=SEED_AT + timedelta(minutes=2))

    _in_tenant(factory, tenant_id, dismiss)

    def dismissed(tenant: TenantId, limit: int = 10) -> tuple[DismissedSuggestion, ...]:
        return _in_tenant(
            factory, tenant, lambda uow: uow.catalog.dismissed_suggestions(limit=limit)
        )

    assert dismissed(tenant_id) == (any_unit, light)
    assert dismissed(tenant_id, limit=1) == (any_unit,)
    assert dismissed(other_tenant) == ()


@pytest.mark.req("RF-FA-08")
def test_el_registro_de_eventos_es_el_mismo_en_los_dos(factory: Any) -> None:
    tenant_id, customer_id = _account_with_customer(factory)
    quote = asyncio.run(add_quote(factory, tenant_id, customer_id))
    clock = FrozenClock(SEED_AT)
    events = []
    for _ in range(2):
        events.append(
            AuditEvent.record(
                id=AuditEventId(uuid4()),
                tenant_id=tenant_id,
                actor=AuditActor.SYSTEM,
                user_id=None,
                event_type=AuditEventType.QUOTE_EXPIRED,
                subject_id=quote.id,
                details={"version": 1},
                clock=clock,
            )
        )
        clock.advance(timedelta(minutes=1))

    async def add_all(uow: UnitOfWork) -> None:
        # Al revés: la lectura los ordena por la hora.
        for event in reversed(events):
            await uow.audit_events.add(event)

    _in_tenant(factory, tenant_id, add_all)
    listed = _in_tenant(factory, tenant_id, lambda uow: uow.audit_events.list_for_subject(quote.id))
    assert listed == tuple(events)
    other_tenant, _ = _account_with_customer(factory)
    assert (
        _in_tenant(factory, other_tenant, lambda uow: uow.audit_events.list_for_subject(quote.id))
        == ()
    )


async def _save_quote(quote: Quote, uow: UnitOfWork) -> Quote:
    return await uow.quotes.save(quote)


def _catalog_item(tenant_id: TenantId, concept: str) -> CatalogItem:
    return CatalogItem(
        id=CatalogItemId(uuid4()),
        tenant_id=tenant_id,
        concept=concept,
        unit="ud",
        reference_price=Money.of("45.00"),
        origin=CatalogItemOrigin.MANUAL,
        is_material=False,
        created_at=SEED_AT,
    )


# ------------------------------------------------------------------ Mis datos y clientes (Bloque 8)


@pytest.mark.req("RF-CF-01")
def test_mis_datos_llevan_el_mismo_bloqueo_optimista_en_los_dos(factory: Any) -> None:
    tenant_id = asyncio.run(create_account(factory))
    stored = _in_tenant(factory, tenant_id, lambda uow: uow.professional.get())
    assert stored is not None
    changed = replace(stored, name="Otro Nombre", payment_days=0, invoice_series=Series("FK"))

    saved = _in_tenant(factory, tenant_id, lambda uow: uow.professional.save(changed))
    with pytest.raises(DataModifiedError):
        _in_tenant(factory, tenant_id, lambda uow: uow.professional.save(stored))

    assert saved == replace(changed, lock_version=stored.lock_version + 1)
    assert _in_tenant(factory, tenant_id, lambda uow: uow.professional.get()) == saved


@pytest.mark.req("RN-F-06")
def test_un_cliente_se_guarda_igual_en_los_dos(factory: Any) -> None:
    tenant_id = asyncio.run(create_account(factory))
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    other_id = asyncio.run(add_named_customer(factory, tenant_id, "Beatriz Sanz"))
    stored = _in_tenant(factory, tenant_id, lambda uow: uow.customers.get(customer_id))
    other = _in_tenant(factory, tenant_id, lambda uow: uow.customers.get(other_id))
    assert stored is not None
    assert other is not None
    changed = replace(stored, name="Cliente Renombrado", address=None)

    saved = _in_tenant(factory, tenant_id, lambda uow: uow.customers.save(changed))
    with pytest.raises(DataModifiedError):
        _in_tenant(factory, tenant_id, lambda uow: uow.customers.save(stored))
    taken = replace(other, tax_id=stored.tax_id)
    with pytest.raises(DuplicateCustomerTaxIdError, match=r"^Ya hay un cliente con ese NIF\.$"):
        _in_tenant(factory, tenant_id, lambda uow: uow.customers.save(taken))
    # Quitar el NIF deja libre el hueco, y el propio no choca consigo mismo.
    without_tax_id = replace(saved, tax_id=None)
    free = _in_tenant(factory, tenant_id, lambda uow: uow.customers.save(without_tax_id))

    assert saved == replace(changed, lock_version=stored.lock_version + 1)
    assert _in_tenant(factory, tenant_id, lambda uow: uow.customers.get(customer_id)) == free
    assert _in_tenant(factory, tenant_id, lambda uow: uow.customers.get(other_id)) == other


@pytest.mark.req("RF-CF-01")
@pytest.mark.req("RN-F-01")
def test_el_contador_se_lee_sin_crearlo_y_lo_emitido_se_ve_en_los_dos(factory: Any) -> None:
    empty_id = asyncio.run(create_account(factory))
    tenant_id, [issued] = issue_new(factory)
    number = issued.invoice.number
    assert number is not None

    def look(tenant: TenantId) -> tuple[bool, DocumentNumber | None]:
        async def run(uow: UnitOfWork) -> tuple[bool, DocumentNumber | None]:
            counter = await uow.series_counters.get(number.series, number.year)
            return await uow.invoices.has_issued(), counter.last_number

        return _in_tenant(factory, tenant, run)

    assert look(tenant_id) == (True, number)
    assert look(empty_id) == (False, None)


@pytest.mark.req("RF-CO-04")
def test_lo_indexable_de_un_cliente_es_lo_mismo_en_los_dos(factory: Any) -> None:
    tenant_id = asyncio.run(create_account(factory))
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    other_id = asyncio.run(add_named_customer(factory, tenant_id, "Beatriz Sanz"))
    document, _ = asyncio.run(add_approved(factory, tenant_id, customer_id))
    other_document, _ = asyncio.run(add_approved(factory, tenant_id, other_id))
    sent = asyncio.run(add_quote(factory, tenant_id, customer_id, sent_at=SEED_AT))
    asyncio.run(add_quote(factory, tenant_id, customer_id, sequence=2))
    other = asyncio.run(add_quote(factory, tenant_id, other_id, sequence=3, sent_at=SEED_AT))

    def indexable(customer: CustomerId | None) -> tuple[set[Any], set[Any]]:
        async def run(uow: UnitOfWork) -> tuple[set[Any], set[Any]]:
            return (
                set(await uow.search_index.indexable_documents(customer)),
                set(await uow.search_index.indexable_quotes(customer)),
            )

        return _in_tenant(factory, tenant_id, run)

    assert indexable(customer_id) == ({document.id}, {sent.id})
    assert indexable(other_id) == ({other_document.id}, {other.id})
    assert indexable(None) == ({document.id, other_document.id}, {sent.id, other.id})


@pytest.mark.req("RF-FA-02")
def test_la_unidad_de_una_linea_se_guarda_en_los_dos(factory: Any) -> None:
    tenant_id = asyncio.run(create_account(factory))
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    [first, second] = draft_invoice(tenant_id, customer_id).lines
    draft = draft_invoice(tenant_id, customer_id, lines=(replace(first, unit="h"), second))
    _in_tenant(factory, tenant_id, partial(_add_draft, draft))

    stored = _in_tenant(factory, tenant_id, lambda uow: uow.invoices.get(draft.id))

    assert stored is not None
    assert [line.unit for line in stored.lines] == ["h", None]


@pytest.mark.req("RF-FA-02")
def test_la_ultima_retencion_a_una_empresa_es_la_misma_en_los_dos(factory: Any) -> None:
    tenant_id = asyncio.run(create_account(factory))
    customer_id = asyncio.run(add_customer(factory, tenant_id))

    def last() -> Percentage | None:
        return _in_tenant(factory, tenant_id, lambda uow: uow.invoices.last_business_withholding())

    def issue(minutes: int, **changes: Any) -> None:
        draft = replace(draft_invoice(tenant_id, customer_id), **changes)
        _in_tenant(factory, tenant_id, partial(_add_draft, draft))
        use_case = issue_use_case(factory, ISSUE_AT + timedelta(minutes=minutes))
        asyncio.run(use_case.execute(tenant_id, draft.id))

    assert last() is None
    issue(1)
    assert last() is None
    issue(2, withholding_rate=Percentage.of(15))
    # Un borrador no cuenta, ni una factura a un particular, aunque sea posterior.
    _in_tenant(
        factory,
        tenant_id,
        partial(
            _add_draft,
            replace(draft_invoice(tenant_id, customer_id), withholding_rate=Percentage.of(7)),
        ),
    )
    issue(
        3,
        recipient_type=RecipientType.PRIVATE,
        dwelling_over_two_years=False,
        withholding_rate=Percentage.of(19),
    )
    assert last() == Percentage.of(15)
