"""El ``repr`` de los objetos de valor con datos personales oculta parte del valor.

Una sola política (``domain.redaction``) para NIF, email, teléfono e IBAN; el
valor entero sigue en ``value`` y en ``str``.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.redaction import ELLIPSIS, redacted
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.settings.professional import Professional

NOW = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
# IBAN de ejemplo publicado (ISO 13616), no una cuenta de nadie.
IBAN = "ES9121000418450200051332"


@pytest.mark.req("RNF-01")
@pytest.mark.parametrize(
    ("value", "expected", "hidden"),
    [
        (TaxId("12345678Z"), "TaxId('1...8Z')", "12345678Z"),
        (TaxId("B39145198"), "TaxId('B...98')", "B39145198"),
        (EmailAddress("ana.perez@reformas.example"), "EmailAddress('a...@...example')", "perez"),
        (EmailAddress("a@b.es"), "EmailAddress('...@...es')", "a@b"),
        (PhoneNumber("+34612345678"), "PhoneNumber('+34...78')", "612345678"),
        (Iban(IBAN), "Iban('ES...1332')", IBAN),
    ],
)
def test_el_repr_oculta_parte_del_valor(value: object, expected: str, hidden: str) -> None:
    assert repr(value) == expected
    assert hidden not in repr(value)
    # El valor completo sigue disponible para quien lo necesita.
    assert hidden in str(value)


@pytest.mark.req("RNF-01")
def test_las_entidades_no_muestran_los_datos_en_su_repr() -> None:
    tenant = TenantId(uuid4())
    professional = Professional(
        tenant_id=tenant,
        name="Reformas Ejemplo",
        tax_id=TaxId("12345678Z"),
        address="Calle Mayor 1, 39001 Santander",
        updated_at=NOW,
        phone=PhoneNumber("+34612345678"),
        email=EmailAddress("ana@reformas.example"),
        iban=Iban(IBAN),
    )
    customer = Customer(
        id=CustomerId(uuid4()),
        tenant_id=tenant,
        name="Marta",
        tax_id=TaxId("00000000T"),
        address=None,
        created_at=NOW,
    )
    shown = repr(professional) + repr(customer)
    for value in ("12345678Z", "612345678", "ana@reformas", IBAN, "00000000T"):
        assert value not in shown


@pytest.mark.req("RNF-01")
@given(
    value=st.text(max_size=40),
    head=st.integers(min_value=0, max_value=6),
    tail=st.integers(min_value=0, max_value=6),
)
def test_redacted_nunca_deja_ver_mas_de_la_mitad(value: str, head: int, tail: int) -> None:
    shown = redacted(value, head=head, tail=tail)
    visible = len(shown) - len(ELLIPSIS)
    assert visible <= head + tail
    assert 2 * visible <= len(value)
    assert shown.startswith(value[: min(head, visible)])


@pytest.mark.req("RNF-01")
def test_redacted_rechaza_longitudes_negativas() -> None:
    with pytest.raises(ValueError, match="negativos"):
        redacted("12345678Z", head=-1, tail=2)
