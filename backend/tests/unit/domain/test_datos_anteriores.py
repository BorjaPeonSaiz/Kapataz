"""Qué deja de estar en una ficha al corregirla y cómo se reconoce (S10-54)."""

from dataclasses import replace
from uuid import uuid4

import pytest

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.former_data import FormerDataKind, FormerDatum, replaced_data
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId
from tests.billing_support import SEED_AT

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
    ],
)
def test_se_reconoce_como_lo_escriba_quien_pide_quitarlo(datum, text, same):
    assert datum.is_written_as(text) is same


def test_no_se_ve_en_un_repr():
    assert "Perez" not in repr(NAME)
