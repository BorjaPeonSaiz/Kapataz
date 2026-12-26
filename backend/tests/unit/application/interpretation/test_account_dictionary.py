"""Diccionario de la cuenta para la seudonimización (capa 1 de ADR-030), en memoria."""

import asyncio
from uuid import uuid4

import pytest

from kapataz.application.interpretation.account_dictionary import UnitOfWorkAccountDictionary
from kapataz.application.ports.pseudonymizer import AliasTable, PartyRole
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.settings.professional import Professional
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.billing_support import (
    ISSUER_TAX_ID,
    SEED_AT,
    add_customer,
    create_account,
    synthetic_dni,
)
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = pytest.mark.req("RN-11")

# IBAN de ejemplo con el control correcto (el de la documentación de ISO 13616).
IBAN = "ES9121000418450200051332"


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


def _add_suppliers(factory, tenant, *suppliers):
    async def add():
        async with factory() as uow:
            await uow.set_tenant(tenant)
            for name, tax_id in suppliers:
                await uow.suppliers.add(
                    Supplier(
                        id=SupplierId(uuid4()),
                        tenant_id=tenant,
                        name=name,
                        tax_id=None if tax_id is None else SupplierTaxId(tax_id),
                        address="Polígono Raos 7, 39011 Santander",
                        created_at=SEED_AT,
                    )
                )
            await uow.commit()

    asyncio.run(add())


@pytest.mark.req("RNF-17")
def test_lleva_a_los_proveedores_de_la_cuenta_con_su_tope_y_a_ninguno_de_otra():
    factory = MemoryUnitOfWorkFactory()
    mine, other = (asyncio.run(create_account(factory, with_professional=False)) for _ in range(2))
    _add_suppliers(factory, mine, ("Suministros Pérez", "A58818501"), ("Sin NIF", None))
    _add_suppliers(factory, other, ("Almacén ajeno", "B12345674"))

    suppliers = asyncio.run(UnitOfWorkAccountDictionary(factory).for_tenant(mine)).parties
    [_] = asyncio.run(
        UnitOfWorkAccountDictionary(factory, max_suppliers=1).for_tenant(mine)
    ).parties

    assert {(p.role, p.names, p.tax_ids) for p in suppliers} == {
        (PartyRole.SUPPLIER, ("Suministros Pérez",), ("A58818501",)),
        (PartyRole.SUPPLIER, ("Sin NIF",), ()),
    }
    assert suppliers[0].addresses == ("Polígono Raos 7, 39011 Santander",)


@pytest.mark.req("RNF-17")
def test_quien_es_cliente_y_proveedor_no_deja_su_nombre_ni_su_nif_en_el_texto():
    factory = MemoryUnitOfWorkFactory()
    tenant = asyncio.run(create_account(factory, with_professional=False))
    tax_id = synthetic_dni(1)
    asyncio.run(add_customer(factory, tenant, tax_id=tax_id))
    _add_suppliers(factory, tenant, ("Cliente Ejemplo", str(tax_id)))
    dictionary = asyncio.run(UnitOfWorkAccountDictionary(factory).for_tenant(tenant))
    assert [p.role for p in dictionary.parties] == [PartyRole.CUSTOMER, PartyRole.SUPPLIER]

    aliases = AliasTable()
    text = f"Vendedor: Cliente Ejemplo, NIF {tax_id}"
    output = asyncio.run(
        FakePseudonymizer().pseudonymize(text, dictionary=dictionary, aliases=aliases)
    ).text

    assert "Cliente Ejemplo" not in output
    assert str(tax_id) not in output
    assert aliases.restore(output) == text


async def _professional_with_contact(factory, tenant):
    async with factory() as uow:
        await uow.set_tenant(tenant)
        await uow.professional.save(
            Professional(
                tenant_id=tenant,
                name="Marta Ejemplo Prueba",
                tax_id=ISSUER_TAX_ID,
                address="Calle Falsa 123, 39001 Santander",
                updated_at=SEED_AT,
                trade_name="Electricidad Ejemplo",
                phone=PhoneNumber.parse("612 34 56 78"),
                email=EmailAddress.parse("taller@correo.example"),
                iban=Iban.parse(IBAN),
            )
        )
        await uow.commit()


@pytest.mark.req("RF-CF-01")
def test_el_profesional_lleva_nombre_comercial_telefono_email_e_iban():
    factory = MemoryUnitOfWorkFactory()
    tenant = asyncio.run(create_account(factory, with_professional=False))
    asyncio.run(_professional_with_contact(factory, tenant))

    [professional] = asyncio.run(UnitOfWorkAccountDictionary(factory).for_tenant(tenant)).parties

    assert professional.names == ("Marta Ejemplo Prueba", "Electricidad Ejemplo")
    assert professional.phones == ("+34612345678",)
    assert professional.emails == ("taller@correo.example",)
    assert professional.ibans == (IBAN,)


@pytest.mark.req("RNF-17")
def test_sus_datos_de_contacto_se_sustituyen_como_se_imprimen():
    factory = MemoryUnitOfWorkFactory()
    tenant = asyncio.run(create_account(factory, with_professional=False))
    asyncio.run(_professional_with_contact(factory, tenant))
    dictionary = asyncio.run(UnitOfWorkAccountDictionary(factory).for_tenant(tenant))
    printed = (
        "ELECTRICIDAD EJEMPLO · Tel. 612 34 56 78 · taller@correo.example\n"
        "Pago por transferencia a ES91 2100 0418 4502 0005 1332"
    )

    output = asyncio.run(
        FakePseudonymizer().pseudonymize(printed, dictionary=dictionary, aliases=AliasTable())
    ).text

    for value in ("ELECTRICIDAD", "612 34 56 78", "taller@", "ES91 2100"):
        assert value not in output
    assert "[PROFESIONAL_1]" in output
    assert "[TELEFONO_1]" in output
    assert "[IBAN_1]" in output


def test_sin_nombre_comercial_ni_contacto_solo_lleva_lo_que_hay():
    factory = MemoryUnitOfWorkFactory()
    tenant = asyncio.run(create_account(factory))

    [professional] = asyncio.run(UnitOfWorkAccountDictionary(factory).for_tenant(tenant)).parties

    assert professional.names == ("Reformas Ejemplo",)
    assert (professional.phones, professional.emails, professional.ibans) == ((), (), ())
