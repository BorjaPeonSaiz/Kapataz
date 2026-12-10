"""Cobros: estado de cobro, lo pendiente, el vencimiento y el aviso del efectivo.

RF-FA-06, RF-FA-14, RN-F-10 y RN-F-13.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.calculation import collectible_amount
from kapataz.domain.billing.errors import InvalidPaymentError, PaymentExceedsPendingError
from kapataz.domain.billing.ids import InvoiceId, PaymentId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.payment import (
    Payment,
    PaymentMethod,
    PaymentStatus,
    check_payment,
    days_overdue,
    is_outstanding,
    payment_status,
    pending_amount,
    pending_balance,
    warns_cash_on_reduced_works,
)
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from tests.unit.domain.billing_factories import GENERAL, REDUCED, money

NOW = datetime(2026, 11, 18, tzinfo=UTC)


def payment(amount: str, method: PaymentMethod = PaymentMethod.TRANSFER) -> Payment:
    return Payment(
        id=PaymentId(uuid4()),
        tenant_id=TenantId(uuid4()),
        invoice_id=InvoiceId(uuid4()),
        amount=money(amount),
        paid_at=date(2026, 11, 18),
        method=method,
        created_at=NOW,
    )


@pytest.mark.req("RN-F-10")
def test_cobro_superior_al_pendiente():
    with pytest.raises(PaymentExceedsPendingError) as error:
        check_payment(money("500.00"), [payment("380.00")], money("200.00"))
    assert error.value.pending == money("120.00")
    assert "Quedan 120.00 € por cobrar" in str(error.value)


@pytest.mark.req("RN-F-10")
def test_cobro_igual_al_pendiente():
    check_payment(money("500.00"), [payment("380.00")], money("120.00"))
    assert pending_amount(money("500.00"), [payment("380.00"), payment("120.00")]).is_zero()


@pytest.mark.req("RF-FA-06")
def test_estado_de_cobro():
    total = money("500.00")
    assert payment_status(total, []) is PaymentStatus.PENDING
    assert payment_status(total, [payment("100.00")]) is PaymentStatus.PARTIALLY_PAID
    assert payment_status(total, [payment("400.00"), payment("100.00")]) is PaymentStatus.PAID


@pytest.mark.req("RF-FA-06")
def test_cobros_no_validos():
    with pytest.raises(InvalidPaymentError):
        payment("0.00")
    with pytest.raises(InvalidPaymentError):
        payment("-1.00")
    with pytest.raises(InvalidPaymentError):
        Payment(
            id=PaymentId(uuid4()),
            tenant_id=TenantId(uuid4()),
            invoice_id=InvoiceId(uuid4()),
            amount=Money.of("1.00"),
            paid_at=date(2026, 1, 1),
            method=PaymentMethod.CARD,
            created_at=datetime(2026, 1, 1),  # noqa: DTZ001
        )


@pytest.mark.req("RN-F-13")
def test_cobro_en_efectivo_de_una_obra_al_10():
    assert warns_cash_on_reduced_works(REDUCED, PaymentMethod.CASH)


@pytest.mark.req("RN-F-13")
@pytest.mark.parametrize(
    ("treatment", "method"),
    [
        (REDUCED, PaymentMethod.CARD),
        (REDUCED, PaymentMethod.TRANSFER),
        (REDUCED, PaymentMethod.CHEQUE),
        (REDUCED, PaymentMethod.DEPOSIT),
        (GENERAL, PaymentMethod.CASH),
        (VatTreatment.taxed(TaxRate.super_reduced()), PaymentMethod.CASH),
        (VatTreatment.reverse_charge(), PaymentMethod.CASH),
    ],
)
def test_sin_aviso_fuera_del_efectivo_al_10(treatment, method):
    assert not warns_cash_on_reduced_works(treatment, method)


_CENTS = st.integers(min_value=1, max_value=100_000_000)


@pytest.mark.req("RF-FA-06")
@given(_CENTS, st.lists(_CENTS, max_size=10))
def test_lo_pendiente_con_los_cobros_sumados_es_lo_mismo(collectible_cents, paid_cents):
    # Las consultas reciben los cobros ya sumados por la base de datos.
    collectible = Money(Decimal(collectible_cents) / 100)
    payments = [payment(str(Decimal(cents) / 100)) for cents in paid_cents]
    paid = Money(Decimal(sum(paid_cents)) / 100)
    assert pending_balance(collectible, paid) == pending_amount(collectible, payments)


@pytest.mark.req("RF-FA-06")
def test_lo_cobrable_descuenta_la_retencion_y_no_la_garantia():
    # 1.000 € de base al 21 % con un 15 % de IRPF: el cliente paga 1.060 €.
    assert collectible_amount(money("1210.00"), money("150.00")) == money("1060.00")
    assert pending_balance(money("1060.00"), money("1060.00")).is_zero()


@pytest.mark.req("RF-FA-06")
@pytest.mark.parametrize(
    ("pending", "substituted", "expected"),
    [
        ("120.00", False, True),
        ("0.01", False, True),
        ("0.00", False, False),
        # Cobrada de más: no se reclama.
        ("-5.00", False, False),
        # La sustituida no sale aunque le falte por cobrar: se cobra la rectificativa.
        ("120.00", True, False),
    ],
)
def test_que_factura_sale_entre_las_pendientes(pending, substituted, expected):
    assert is_outstanding(money(pending), substituted=substituted) is expected


@pytest.mark.req("RF-FA-14")
def test_dias_vencida():
    today = date(2026, 12, 4)
    assert days_overdue(None, today) is None
    assert days_overdue(today, today) is None
    assert days_overdue(today + timedelta(days=1), today) is None
    assert days_overdue(today - timedelta(days=1), today) == 1
    assert days_overdue(date(2026, 11, 28), today) == 6
