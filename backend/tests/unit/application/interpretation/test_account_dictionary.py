"""Diccionario de la cuenta para la seudonimización (capa 1 de ADR-030), en memoria."""

import asyncio

import pytest

from kapataz.application.interpretation.account_dictionary import UnitOfWorkAccountDictionary
from kapataz.application.ports.pseudonymizer import PartyRole
from tests.billing_support import ISSUER_TAX_ID, add_customer, create_account, synthetic_dni
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = pytest.mark.req("RN-11")


def test_lleva_al_profesional_y_a_los_clientes_de_la_cuenta_y_a_nadie_mas():
    factory = MemoryUnitOfWorkFactory()
    mine = asyncio.run(create_account(factory))
    other = asyncio.run(create_account(factory))
    for number in (1, 2):
        asyncio.run(add_customer(factory, mine, tax_id=synthetic_dni(number)))
    asyncio.run(add_customer(factory, other, tax_id=synthetic_dni(3)))

    dictionary = asyncio.run(UnitOfWorkAccountDictionary(factory).for_tenant(mine))

    professional, *customers = dictionary.parties
    assert professional.role is PartyRole.PROFESSIONAL
    assert professional.tax_ids == (str(ISSUER_TAX_ID),)
    # Con la misma fecha de alta, el orden lo decide el id: se comparan como conjunto.
    assert {c.tax_ids for c in customers} == {(str(synthetic_dni(1)),), (str(synthetic_dni(2)),)}
    assert all(c.role is PartyRole.CUSTOMER for c in customers)


def test_sin_datos_del_profesional_solo_van_los_clientes_y_con_tope():
    factory = MemoryUnitOfWorkFactory()
    tenant = asyncio.run(create_account(factory, with_professional=False))
    for number in (1, 2, 3):
        asyncio.run(add_customer(factory, tenant, tax_id=synthetic_dni(number), address=None))

    dictionary = asyncio.run(
        UnitOfWorkAccountDictionary(factory, max_customers=2).for_tenant(tenant)
    )

    assert [party.role for party in dictionary.parties] == [PartyRole.CUSTOMER] * 2
    assert dictionary.parties[0].addresses == ()
