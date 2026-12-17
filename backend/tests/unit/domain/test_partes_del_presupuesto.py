"""Las partes de un presupuesto se copian al enviarlo (D11, ADR-010, RF-PR-06)."""

import pytest

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.billing.errors import InvalidQuoteError
from kapataz.domain.billing.party import IssuerContact, PartyCopy, SentParties
from kapataz.domain.customers.model import Customer
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.settings.professional import Professional
from kapataz.infrastructure.clock import FrozenClock
from tests.quote_support import draft_quote, draft_version
from tests.unit.domain.billing_factories import CUSTOMER, NOW, TENANT

pytestmark = pytest.mark.req("RF-PR-06")

ONLY_NAME = Customer(
    id=CUSTOMER,
    tenant_id=TENANT,
    name="Cliente Ejemplo",
    tax_id=None,
    address=None,
    created_at=NOW,
)
PROFESSIONAL = Professional(
    tenant_id=TENANT,
    name="Reformas Ejemplo",
    tax_id=TaxId("12345678Z"),
    address=None,
    updated_at=NOW,
    email=EmailAddress("taller@example.com"),
)


def test_se_copian_aunque_esten_a_medias():
    parties = SentParties.of(ONLY_NAME, PROFESSIONAL)
    assert parties.recipient == PartyCopy("Cliente Ejemplo")
    assert parties.issuer == PartyCopy("Reformas Ejemplo", TaxId("12345678Z"))
    assert parties.issuer_contact == IssuerContact(email=EmailAddress("taller@example.com"))


def test_sin_mis_datos_no_hay_emisor_ni_contacto():
    parties = SentParties.of(ONLY_NAME, None)
    assert parties.issuer is None
    assert parties.issuer_contact is None


def test_enviar_las_guarda_en_la_version_y_un_borrador_no_las_lleva():
    parties = SentParties.of(ONLY_NAME, PROFESSIONAL)
    sent = draft_quote(TENANT, CUSTOMER).send(clock=FrozenClock(NOW), parties=parties)
    assert sent.current_version.parties == parties
    with pytest.raises(InvalidQuoteError):
        draft_version(parties=parties)


@pytest.mark.parametrize(
    "build",
    [
        lambda: PartyCopy(""),
        lambda: PartyCopy("x" * 121),
        lambda: PartyCopy("Cliente", address=" "),
        lambda: SentParties(
            recipient=PartyCopy("Cliente"),
            issuer_contact=IssuerContact(email=EmailAddress("taller@example.com")),
        ),
    ],
)
def test_partes_no_validas(build):
    with pytest.raises(InvalidQuoteError):
        build()


def test_el_repr_no_muestra_los_datos():
    shown = repr(SentParties.of(ONLY_NAME, PROFESSIONAL))
    for private in ("Cliente Ejemplo", "Reformas Ejemplo", "12345678Z", "taller@"):
        assert private not in shown
