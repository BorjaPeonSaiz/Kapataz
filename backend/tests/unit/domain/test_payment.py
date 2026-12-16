"""Cobros y devoluciones: qué es un movimiento válido y el aviso del 10 %.

RF-FA-06 y RN-F-13. Cuánto queda por cobrar está en ``test_balance``.
"""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.calculation import collectible_amount
from kapataz.domain.billing.errors import InvalidPaymentError
from kapataz.domain.billing.ids import InvoiceId, PaymentId
from kapataz.domain.billing.payment import (
    Payment,
    PaymentKind,
    PaymentMethod,
    check_paid_at,
    warns_payment_on_reduced_works,
)
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from tests.unit.domain.billing_factories import GENERAL, REDUCED, money

NOW = datetime(2026, 11, 18, tzinfo=UTC)
NAIVE = datetime(2026, 1, 1)  # noqa: DTZ001


def payment(
    amount: str = "1.00", *, created_at: datetime = NOW, voided_at: datetime | None = None
) -> Payment:
    return Payment(
        id=PaymentId(uuid4()),
        tenant_id=TenantId(uuid4()),
        invoice_id=InvoiceId(uuid4()),
        amount=money(amount),
        paid_at=date(2026, 11, 18),
        method=PaymentMethod.TRANSFER,
        created_at=created_at,
        voided_at=voided_at,
    )


@pytest.mark.req("RF-FA-06")
def test_cobros_no_validos():
    for amount in ("0.00", "-1.00"):
        with pytest.raises(InvalidPaymentError, match="mayor que cero"):
            payment(amount)
    with pytest.raises(InvalidPaymentError, match="zona horaria"):
        payment(created_at=NAIVE)
    with pytest.raises(InvalidPaymentError, match="zona horaria"):
        payment(voided_at=NAIVE)


@pytest.mark.req("RF-FA-06")
def test_un_movimiento_nace_como_cobro_sin_anular():
    plain = payment()
    assert (plain.kind, plain.is_refund, plain.is_voided) == (PaymentKind.PAYMENT, False, False)
    assert payment(voided_at=NOW).is_voided


@pytest.mark.req("RF-FA-06")
def test_la_fecha_de_un_cobro_no_es_futura():
    today = date(2026, 11, 18)
    check_paid_at(today, today)
    # El anticipo se cobra antes de facturarlo (RN-F-12).
    check_paid_at(today - timedelta(days=40), today)
    with pytest.raises(InvalidPaymentError, match="futura"):
        check_paid_at(today + timedelta(days=1), today)


@pytest.mark.req("RN-F-13")
@pytest.mark.parametrize("method", [PaymentMethod.CASH, PaymentMethod.BIZUM])
def test_aviso_al_cobrar_una_obra_al_10(method):
    assert warns_payment_on_reduced_works(REDUCED, method)


@pytest.mark.req("RN-F-13")
@pytest.mark.parametrize(
    ("treatment", "method"),
    [
        (REDUCED, PaymentMethod.CARD),
        (REDUCED, PaymentMethod.TRANSFER),
        (REDUCED, PaymentMethod.CHEQUE),
        (REDUCED, PaymentMethod.DEPOSIT),
        (GENERAL, PaymentMethod.CASH),
        (GENERAL, PaymentMethod.BIZUM),
        (VatTreatment.taxed(TaxRate.super_reduced()), PaymentMethod.CASH),
        (VatTreatment.reverse_charge(), PaymentMethod.CASH),
    ],
)
def test_sin_aviso_con_pago_bancario_o_a_otro_tipo(treatment, method):
    assert not warns_payment_on_reduced_works(treatment, method)


@pytest.mark.req("RF-FA-06")
def test_lo_cobrable_descuenta_la_retencion_y_no_la_garantia():
    # 1.000 € de base al 21 % con un 15 % de IRPF: el cliente paga 1.060 €.
    assert collectible_amount(money("1210.00"), money("150.00")) == money("1060.00")
