"""Lo facturado: importe neto de cada factura y su suma (ADR-017, RF-CO-04, RN-F-03).

La regla del neto la usan el agregado (``Invoice.net_invoiced``) y las
consultas de lectura (``InvoicedDocument.net``): estas pruebas fijan la
regla; ``tests/integration/queries/test_reglas_del_dominio_en_sql.py``
comprueba que lo que suma el SQL coincide con ella.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.billing.codes import CorrectionType, InvoiceType
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import RectifiedInvoice
from kapataz.domain.billing.invoiced import (
    InvoicedAmounts,
    NetInvoiced,
    add_up_invoiced,
    net_invoiced,
)
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.numbering import DocumentNumber
from tests.unit.domain.billing_factories import corrective, draft, issue, line, money

pytestmark = pytest.mark.req("RF-CO-04")

# Importes de hasta un millón de euros: la suma de 40 sigue lejos del tope de Money.
_MONEY = st.integers(min_value=-100_000_000, max_value=100_000_000).map(
    lambda cents: Money(Decimal(cents) / 100)
)
_NETS = st.lists(st.builds(NetInvoiced, _MONEY, _MONEY), max_size=40)


def _rectified(number: str, base: str | None = None, tax: str | None = None) -> RectifiedInvoice:
    return RectifiedInvoice(
        invoice_id=InvoiceId(uuid4()),
        number=DocumentNumber.parse(number),
        issue_date=date(2026, 3, 1),
        rectified_base=None if base is None else money(base),
        rectified_tax=None if tax is None else money(tax),
    )


@given(_MONEY, _MONEY)
def test_sin_nada_que_sustituir_aporta_su_base_y_su_cuota(base, tax):
    assert net_invoiced(base, tax, None) == NetInvoiced(base, tax)


@given(_MONEY, _MONEY, _MONEY, _MONEY)
@pytest.mark.req("RN-F-03")
def test_la_sustitucion_resta_exactamente_lo_que_sustituye(base, tax, old_base, old_tax):
    net = net_invoiced(base, tax, (old_base, old_tax))
    assert net.base + old_base == base
    assert net.tax + old_tax == tax
    assert net.total == net.base + net.tax


def test_factura_ordinaria_aporta_sus_totales():
    invoice = issue(draft(line("1250.00")))
    assert invoice.net_invoiced == NetInvoiced(money("1250.00"), money("262.50"))


@pytest.mark.req("RN-F-03")
def test_por_diferencias_aporta_la_diferencia():
    invoice = issue(corrective(line("-250.00"), rectified=(_rectified("F-2026-0001"),)))
    assert invoice.net_invoiced == NetInvoiced(money("-250.00"), money("-52.50"))


@pytest.mark.req("RN-F-03")
def test_por_sustitucion_de_varias_resta_la_suma_de_lo_sustituido():
    invoice = issue(
        corrective(
            line("900.00"),
            rectified=(
                _rectified("F-2026-0001", "1000.00", "210.00"),
                _rectified("F-2026-0002", "50.00", "10.50"),
            ),
            correction_type=CorrectionType.SUBSTITUTION,
            invoice_type=InvoiceType.R4,
        )
    )
    # 900,00 y 189,00 de la nueva, menos 1050,00 y 220,50 de las dos sustituidas.
    assert invoice.net_invoiced == NetInvoiced(money("-150.00"), money("-31.50"))


def test_la_suma_vacia_es_cero():
    assert add_up_invoiced([]) == InvoicedAmounts.zero()
    assert InvoicedAmounts.zero().total == Money.zero()


@given(_NETS)
def test_la_suma_es_exacta_y_cuenta_los_documentos(nets):
    amounts = add_up_invoiced(nets)
    assert amounts.base == sum_money(net.base for net in nets)
    assert amounts.tax == sum_money(net.tax for net in nets)
    assert amounts.total == sum_money(net.total for net in nets)
    assert amounts.document_count == len(nets)


@given(_NETS, _NETS)
def test_sumar_por_partes_da_lo_mismo_que_sumar_todo(first, second):
    # Lo que permite repartir por origen, cliente o periodo sin perder un céntimo.
    whole = add_up_invoiced([*first, *second])
    left, right = add_up_invoiced(first), add_up_invoiced(second)
    assert whole.base == left.base + right.base
    assert whole.tax == left.tax + right.tax
    assert whole.document_count == left.document_count + right.document_count
    assert add_up_invoiced(reversed([*first, *second])) == whole


def test_no_hay_sumas_de_un_numero_negativo_de_documentos():
    with pytest.raises(ValueError, match="negativo"):
        InvoicedAmounts(Money.zero(), Money.zero(), -1)
