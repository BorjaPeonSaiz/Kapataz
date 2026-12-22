"""Texto para reclamar una factura vencida (RF-FA-14, ``docs/08`` §10.3)."""

from datetime import date

import pytest

from kapataz.domain.billing.claim import claim_text
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.professional import Professional
from tests.unit.domain.billing_factories import NOW, TENANT, money

# IBAN de ejemplo del Banco de España, sin titular.
IBAN = Iban("ES9121000418450200051332")


def text(**data) -> str:
    return claim_text(
        number=DocumentNumber(Series.invoices(), 2026, 12),
        issue_date=date(2026, 11, 11),
        due_date=date(2026, 12, 11),
        overdue=money("12480.50"),
        professional=Professional(
            tenant_id=TENANT, name="Ana Ejemplo", tax_id=None, address=None, updated_at=NOW, **data
        ),
    )


@pytest.mark.req("RF-FA-14")
def test_dice_que_factura_cuanto_y_donde_pagar():
    assert text(iban=IBAN, trade_name="Reformas Ejemplo") == (
        "Hola: te escribo por la factura F-2026-0012, del 11/11/2026, que venció el "
        "11/12/2026. Quedan 12.480,50 € por pagar. Puedes hacer la transferencia a la cuenta "
        "ES91 2100 0418 4502 0005 1332. Si ya lo has pagado, no tengas en cuenta este mensaje. "
        "Gracias. Reformas Ejemplo"
    )


@pytest.mark.req("RF-FA-14")
def test_sin_iban_no_dice_donde_pagar_y_sin_nombre_comercial_firma_el_nombre():
    message = text()
    assert "transferencia" not in message
    assert "por pagar. Si ya lo has pagado" in message
    assert message.endswith("Gracias. Ana Ejemplo")
