"""Qué deja de estar registrado al corregirlo y cómo se reconoce (S10-54)."""

from dataclasses import replace
from uuid import uuid4

import pytest

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.former_data import (
    FormerDataKind,
    FormerDatum,
    replaced_data,
    replaced_professional_data,
)
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.settings.professional import Professional
from tests.billing_support import ISSUER_TAX_ID, SEED_AT

pytestmark = pytest.mark.req("RN-11")

SUPPLIER = Supplier(
    id=SupplierId(uuid4()),
    tenant_id=TenantId(uuid4()),
    name="Suministros Perez",
    tax_id=SupplierTaxId("B12345674"),
    address=None,
    created_at=SEED_AT,
)
NAME = FormerDatum(FormerDataKind.NAME, "Suministros Perez")
TAX_ID = FormerDatum(FormerDataKind.TAX_ID, "B12345674")
OLD_ADDRESS = FormerDatum(FormerDataKind.ADDRESS, "Calle Vieja 1")

PROFESSIONAL = Professional(
    tenant_id=TenantId(uuid4()),
    name="Marta Ejemplo Prueba",
    tax_id=ISSUER_TAX_ID,
    address="Calle Vieja 1",
    updated_at=SEED_AT,
    trade_name="Electricidad Ejemplo",
    phone=PhoneNumber.parse("612 34 56 78"),
    email=EmailAddress.parse("taller@correo.example"),
    iban=Iban.parse("ES9121000418450200051332"),
)
PHONE = FormerDatum(FormerDataKind.PHONE, "+34612345678")
EMAIL = FormerDatum(FormerDataKind.EMAIL, "taller@correo.example")
IBAN = FormerDatum(FormerDataKind.IBAN, "ES9121000418450200051332")
OWN_NAME = FormerDatum(FormerDataKind.NAME, "Marta Ejemplo Prueba")
TRADE_NAME = FormerDatum(FormerDataKind.NAME, "Electricidad Ejemplo")


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, ()),
        ({"address": "Calle Mayor 1"}, ()),  # antes no había domicilio
        ({"name": "SUMINISTROS  Pérez"}, ()),  # el de ahora ya lo tapa
        ({"name": "Suministros Paz"}, (NAME,)),
        ({"name": "Otro", "tax_id": None}, (NAME, TAX_ID)),
    ],
)
def test_solo_es_anterior_lo_que_ya_no_esta_en_la_ficha(changes, expected):
    assert replaced_data(SUPPLIER, replace(SUPPLIER, **changes)) == expected


def test_los_de_antes_se_suman_una_vez_y_sin_lo_que_sigue_en_la_ficha():
    kept = replace(SUPPLIER, name="Otro")
    earlier = (OLD_ADDRESS, NAME, TAX_ID)

    assert replaced_data(SUPPLIER, kept, earlier=earlier) == (OLD_ADDRESS, NAME)


@pytest.mark.parametrize("filler", ["-", "x", "s/n", "N/A"])
def test_un_relleno_no_se_guarda(filler):
    before = replace(SUPPLIER, address=filler)

    assert replaced_data(before, replace(before, address="Calle Mayor 1")) == ()


@pytest.mark.parametrize(
    ("datum", "text", "same"),
    [
        (NAME, " suministros  PÉREZ ", True),
        (NAME, "Suministros", False),
        (TAX_ID, "b-12.345.674", True),
        (TAX_ID, "ES B12345674", True),
        (TAX_ID, "", False),
        (OLD_ADDRESS, "CALLE VIEJA 1", True),
        (PHONE, "612-34-56-78", True),
        (PHONE, "0034 612 345 678", True),
        (PHONE, "612 34 56 79", False),
        (PHONE, "Marta", False),
        (EMAIL, " Taller@Correo.example ", True),
        (EMAIL, "correo.example", False),
        (IBAN, "es91 2100-0418 4502 0005 1332", True),
        (IBAN, "ES91 2100", False),
    ],
)
def test_se_reconoce_como_lo_escriba_quien_pide_quitarlo(datum, text, same):
    assert datum.is_written_as(text) is same


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, ()),
        ({"payment_days": 15}, ()),
        ({"trade_name": "ELECTRICIDAD  ejemplo"}, ()),
        ({"trade_name": None}, (TRADE_NAME,)),
        # Se cambian entre sí: los dos siguen registrados.
        ({"name": "Electricidad Ejemplo", "trade_name": "Marta Ejemplo Prueba"}, ()),
        ({"name": "Electricidad Ejemplo", "trade_name": None}, (OWN_NAME,)),
        ({"tax_id": TaxId("00000000T")}, (FormerDatum(FormerDataKind.TAX_ID, str(ISSUER_TAX_ID)),)),
        ({"address": "Calle Mayor 1"}, (OLD_ADDRESS,)),
        ({"phone": None, "email": None, "iban": None}, (PHONE, EMAIL, IBAN)),
        ({"phone": PhoneNumber.parse("698 76 54 32")}, (PHONE,)),
    ],
)
def test_lo_que_el_profesional_deja_de_tener_en_mis_datos(changes, expected):
    after = replace(PROFESSIONAL, **changes)

    assert replaced_professional_data(PROFESSIONAL, after) == expected


def test_no_se_ve_en_un_repr():
    assert "Perez" not in repr(NAME)
