"""Las partes de un presupuesto enviado, de ida y vuelta por PostgreSQL (D11, ADR-010)."""

import asyncio
from dataclasses import replace

import pytest
from sqlalchemy.exc import DBAPIError

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.billing.party import SentParties
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.infrastructure.clock import FrozenClock
from tests.billing_support import SEED_AT, add_customer, create_account
from tests.integration.conftest import APP_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.quote_support import add_quote, draft_version
from tests.unit.domain.billing_factories import SENT_PARTIES

pytestmark = pytest.mark.req("RF-PR-06")


def _run(factory, tenant_id, work):
    async def execute():
        async with factory() as uow:
            await uow.set_tenant(tenant_id)
            result = await work(uow)
            await uow.commit()
        return result

    return asyncio.run(execute())


@pytest.mark.parametrize("contact", [True, False])
def test_se_guardan_al_enviar_y_se_leen_igual(app_factory, contact):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id, tax_id=None))
    quote = asyncio.run(add_quote(app_factory, tenant_id, customer_id))

    async def send(uow):
        professional = await uow.professional.get()
        if contact:
            professional = replace(
                professional,
                trade_name="Reformas E.",
                phone=PhoneNumber("+34612345678"),
                email=EmailAddress("taller@example.com"),
                iban=Iban("ES9121000418450200051332"),
            )
        customer = await uow.customers.get(customer_id)
        parties = SentParties.of(customer, professional)
        found = await uow.quotes.get(quote.id)
        await uow.quotes.save(found.send(clock=FrozenClock(SEED_AT), parties=parties))
        return parties

    parties = _run(app_factory, tenant_id, send)
    found = _run(app_factory, tenant_id, lambda uow: uow.quotes.get(quote.id))
    assert found.current_version.parties == parties
    assert parties.issuer is not None


def test_una_enviada_sin_emisor_se_lee_igual(app_factory):
    """Hasta la fase 4c del Bloque 8 se enviaba sin «Mis datos»: esas siguen leyéndose."""
    tenant_id = asyncio.run(create_account(app_factory, with_professional=False))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id, tax_id=None))
    quote = asyncio.run(add_quote(app_factory, tenant_id, customer_id))

    async def send_before_the_rule(uow):
        parties = SentParties.of(await uow.customers.get(customer_id), None)
        sent = (await uow.quotes.get(quote.id)).send(
            clock=FrozenClock(SEED_AT), parties=SENT_PARTIES
        )
        legacy = replace(sent.current_version, parties=parties)
        await uow.quotes.save(replace(sent, versions=(legacy,)))
        return parties

    parties = _run(app_factory, tenant_id, send_before_the_rule)
    found = _run(app_factory, tenant_id, lambda uow: uow.quotes.get(quote.id))
    assert found.current_version.parties == parties
    assert parties.issuer is None


def test_una_version_nueva_no_hereda_las_de_la_enviada(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    quote = asyncio.run(add_quote(app_factory, tenant_id, customer_id))

    async def send_and_revise(uow):
        parties = SentParties.of(await uow.customers.get(customer_id), await uow.professional.get())
        found = await uow.quotes.get(quote.id)
        sent = await uow.quotes.save(found.send(clock=FrozenClock(SEED_AT), parties=parties))
        await uow.quotes.save(sent.revise(draft_version(2)))
        return parties

    parties = _run(app_factory, tenant_id, send_and_revise)
    found = _run(app_factory, tenant_id, lambda uow: uow.quotes.get(quote.id))
    first, second = found.versions
    assert (first.parties, second.parties) == (parties, None)


@pytest.mark.req("RF-PR-04")
def test_las_de_una_enviada_no_cambian_por_sql(app_factory, database):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    quote = asyncio.run(add_quote(app_factory, tenant_id, customer_id, sent_at=SEED_AT))
    with pytest.raises(DBAPIError, match="ADR-034"):
        run_sql(
            database,
            APP_ROLE,
            "UPDATE quote_versions SET recipient_name = 'Otra' WHERE id = :id",
            {"id": quote.current_version.id},
            tenant_id=tenant_id,
        )
