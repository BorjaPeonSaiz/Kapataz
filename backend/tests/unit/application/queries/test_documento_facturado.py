"""``InvoicedDocument``: lo rectificado va en pareja y su neto es el del dominio (ADR-017)."""

from uuid import uuid4

import pytest

from kapataz.application.ports.billing_queries import InvoicedDocument
from kapataz.domain.billing.codes import CorrectionType
from kapataz.domain.billing.invoiced import NetInvoiced, net_invoiced
from kapataz.domain.customers.model import CustomerId
from tests.unit.application.queries.support import money, ref

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.req("RN-F-03")]


def _document(
    correction: CorrectionType | None, base: str | None = None, tax: str | None = None
) -> InvoicedDocument:
    return InvoicedDocument(
        ref=ref(),
        customer_id=CustomerId(uuid4()),
        customer_name="Cliente",
        base=money("800.00"),
        tax=money("168.00"),
        correction_type=correction,
        rectified_base=None if base is None else money(base),
        rectified_tax=None if tax is None else money(tax),
    )


def test_el_neto_es_el_del_dominio():
    substitution = _document(CorrectionType.SUBSTITUTION, "850.00", "178.50")
    assert substitution.rectified == (money("850.00"), money("178.50"))
    assert substitution.net == NetInvoiced(money("-50.00"), money("-10.50"))
    assert substitution.net == net_invoiced(
        substitution.base, substitution.tax, substitution.rectified
    )
    for plain in (_document(None), _document(CorrectionType.DIFFERENCE)):
        assert plain.rectified is None
        assert plain.net == NetInvoiced(money("800.00"), money("168.00"))


@pytest.mark.parametrize(
    ("correction", "base", "tax"),
    [
        # Media pareja: restaría la base sin la cuota.
        (CorrectionType.SUBSTITUTION, "850.00", None),
        (CorrectionType.SUBSTITUTION, None, "178.50"),
        # La de sustitución siempre trae lo que sustituye.
        (CorrectionType.SUBSTITUTION, None, None),
        # Ni la de diferencias ni una ordinaria restan nada.
        (CorrectionType.DIFFERENCE, "850.00", "178.50"),
        (None, "850.00", "178.50"),
    ],
)
def test_lo_rectificado_solo_en_pareja_y_solo_por_sustitucion(correction, base, tax):
    with pytest.raises(ValueError, match="rectificad"):
        _document(correction, base, tax)
