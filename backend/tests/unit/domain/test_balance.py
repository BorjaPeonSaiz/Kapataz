"""Saldo de una factura con sus rectificativas (``InvoiceBalance``, ADR-037).

RF-FA-06, RF-FA-14 y RN-F-10: los ejemplos del ADR, los topes de cobro y
devolución, las anulaciones y las propiedades de la verificación.
"""

import dataclasses
import random
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.billing.balance import (
    InvoiceBalance,
    PaymentStatus,
    balance_once_issued,
    check_payment,
    check_refund,
    check_void,
    invoice_balance,
    standing_invoices,
    substitutions,
)
from kapataz.domain.billing.codes import CorrectionType
from kapataz.domain.billing.errors import (
    InvoiceNotIssuedError,
    PaymentAlreadyVoidedError,
    PaymentExceedsPendingError,
    RefundExceedsOverpaidError,
    VoidNotAllowedError,
)
from kapataz.domain.billing.ids import PaymentId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Guarantee, Invoice, RectifiedInvoice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.payment import Payment, PaymentKind, PaymentMethod
from kapataz.domain.billing.quantity import Percentage
from tests.unit.domain.billing_factories import (
    NOW,
    TENANT,
    TODAY,
    corrective,
    draft,
    issue_at,
    line,
    money,
)

DUE = TODAY + timedelta(days=30)
AFTER = DUE + timedelta(days=1)


def issued(base: str, sequence: int = 1, *, due: date | None = DUE) -> Invoice:
    return issue_at(draft(line(base)), sequence, due=due)


def difference(
    base: str, *rectified: Invoice, sequence: int = 10, due: date | None = None
) -> CorrectiveInvoice:
    cited = tuple(_cite(item) for item in rectified)
    return issue_at(corrective(line(base), rectified=cited), sequence, due=due)


def substitution(
    base: str, *rectified: Invoice, sequence: int = 10, due: date | None = DUE
) -> CorrectiveInvoice:
    cited = tuple(_cite(item, replaced=True) for item in rectified)
    invoice = corrective(line(base), rectified=cited, correction_type=CorrectionType.SUBSTITUTION)
    return issue_at(invoice, sequence, due=due)


def _cite(invoice: Invoice, *, replaced: bool = False) -> RectifiedInvoice:
    assert invoice.number is not None
    assert invoice.issue_date is not None
    return RectifiedInvoice(
        invoice_id=invoice.id,
        number=invoice.number,
        issue_date=invoice.issue_date,
        rectified_base=invoice.totals.base if replaced else None,
        rectified_tax=invoice.totals.tax if replaced else None,
    )


def movement(
    invoice: Invoice,
    amount: str | Money,
    kind: PaymentKind = PaymentKind.PAYMENT,
    *,
    voided_at: datetime | None = None,
) -> Payment:
    return Payment(
        id=PaymentId(uuid4()),
        tenant_id=TENANT,
        invoice_id=invoice.id,
        amount=money(amount) if isinstance(amount, str) else amount,
        paid_at=TODAY,
        method=PaymentMethod.TRANSFER,
        created_at=NOW,
        kind=kind,
        voided_at=voided_at,
    )


def refund(invoice: Invoice, amount: str) -> Payment:
    return movement(invoice, amount, PaymentKind.REFUND)


def figures(balance: InvoiceBalance) -> tuple[str, str, str]:
    return (
        str(balance.collectible.amount),
        str(balance.paid.amount),
        str(balance.pending.amount),
    )


# ------------------------------------------------------------ los ejemplos del ADR-037


@pytest.mark.req("RN-F-10")
@pytest.mark.req("RF-FA-06")
def test_cobrada_y_rectificada_a_la_baja_hay_que_devolver():
    invoice = issued("1000.00")
    group = [invoice, difference("-100.00", invoice)]
    paid = movement(invoice, "1210.00")

    balance = invoice_balance(group, [paid], TODAY)

    assert figures(balance) == ("1089.00", "1210.00", "-121.00")
    assert balance.status is PaymentStatus.REFUND_DUE
    assert balance.refundable == money("121.00")
    assert (balance.overdue, balance.due_now, balance.next_due) == (
        Money.zero(),
        Money.zero(),
        None,
    )


@pytest.mark.req("RN-F-10")
def test_lo_mismo_ya_devuelto_esta_cobrada():
    invoice = issued("1000.00")
    group = [invoice, difference("-100.00", invoice)]
    movements = [movement(invoice, "1210.00"), refund(group[1], "121.00")]

    balance = invoice_balance(group, movements, TODAY)

    assert figures(balance) == ("1089.00", "1089.00", "0.00")
    assert balance.status is PaymentStatus.PAID
    assert balance.refundable.is_zero()


@pytest.mark.req("RN-F-10")
def test_los_cobros_de_una_sustituida_cuentan_en_la_nueva():
    invoice = issued("1000.00")
    new = substitution("800.00", invoice)

    balance = invoice_balance([new, invoice], [movement(invoice, "500.00")], TODAY)

    assert figures(balance) == ("968.00", "500.00", "468.00")
    assert balance.status is PaymentStatus.PARTIALLY_PAID
    assert substitutions([invoice, new]) == {invoice.id: new.id}
    assert standing_invoices([new, invoice]) == (new,)


@pytest.mark.req("RN-F-10")
def test_una_rectificativa_de_dos_fases_las_junta():
    advance, progress = issued("3000.00", 1), issued("4000.00", 2)
    common = difference("-5000.00", advance, progress)

    balance = invoice_balance([common, progress, advance], [], TODAY)

    assert figures(balance) == ("2420.00", "0.00", "2420.00")
    assert balance.status is PaymentStatus.PENDING
    # El saldo lo lleva la más antigua.
    assert standing_invoices([common, progress, advance]) == (advance, progress, common)


@pytest.mark.req("RF-FA-06")
def test_una_factura_rectificada_entera_no_tiene_nada_que_cobrar():
    invoice = issued("1000.00")
    balance = invoice_balance([invoice, difference("-1000.00", invoice)], [], TODAY)
    assert balance.status is PaymentStatus.NOTHING_DUE
    assert balance.next_due is None


@pytest.mark.req("RN-F-02")
def test_un_borrador_no_tiene_saldo():
    with pytest.raises(InvoiceNotIssuedError):
        invoice_balance([draft(line("1.00"))], [], TODAY)


@pytest.mark.req("RF-FA-04")
def test_un_borrador_de_sustitucion_no_sustituye_a_nadie():
    invoice = issued("1000.00")
    pending = corrective(
        line("1.00"),
        rectified=(_cite(invoice, replaced=True),),
        correction_type=CorrectionType.SUBSTITUTION,
    )
    assert substitutions([invoice, pending]) == {}


# ------------------------------------------------------------ topes y anulaciones


@pytest.mark.req("RN-F-10")
def test_cobro_superior_al_pendiente():
    invoice = issued("500.00")
    balance = invoice_balance([invoice], [movement(invoice, "485.00")], TODAY)

    with pytest.raises(PaymentExceedsPendingError) as error:
        check_payment(balance, money("120.01"))

    assert error.value.pending == money("120.00")
    assert "Quedan 120.00 € por cobrar" in str(error.value)
    check_payment(balance, money("120.00"))


@pytest.mark.req("RN-F-10")
def test_si_hay_que_devolver_no_queda_nada_por_cobrar():
    invoice = issued("100.00")
    group = [invoice, difference("-50.00", invoice)]
    balance = invoice_balance(group, [movement(invoice, "121.00")], TODAY)

    with pytest.raises(PaymentExceedsPendingError) as error:
        check_payment(balance, money("0.01"))

    assert error.value.pending == Money.zero()


@pytest.mark.req("RN-F-10")
def test_devolucion_superior_a_lo_cobrado_de_mas():
    invoice = issued("1000.00")
    group = [invoice, difference("-100.00", invoice)]
    balance = invoice_balance(group, [movement(invoice, "1210.00")], TODAY)

    with pytest.raises(RefundExceedsOverpaidError) as error:
        check_refund(balance, money("121.01"))

    assert error.value.refundable == money("121.00")
    check_refund(balance, money("121.00"))


@pytest.mark.req("RN-F-10")
def test_sin_nada_cobrado_de_mas_no_se_devuelve():
    invoice = issued("100.00")
    balance = invoice_balance([invoice], [movement(invoice, "121.00")], TODAY)
    with pytest.raises(RefundExceedsOverpaidError) as error:
        check_refund(balance, money("0.01"))
    assert error.value.refundable == Money.zero()


@pytest.mark.req("RN-F-10")
def test_un_movimiento_se_anula_una_vez():
    invoice = issued("100.00")
    voided = movement(invoice, "50.00", voided_at=NOW)
    balance = invoice_balance([invoice], [voided], TODAY)
    assert balance.paid == Money.zero()
    with pytest.raises(PaymentAlreadyVoidedError):
        check_void(voided, balance)


@pytest.mark.req("RN-F-10")
def test_no_se_anula_un_cobro_si_lo_devuelto_pasaria_de_lo_cobrado():
    invoice = issued("1000.00")
    group = [invoice, difference("-100.00", invoice)]
    paid, back = movement(invoice, "1210.00"), refund(invoice, "121.00")
    balance = invoice_balance(group, [paid, back], TODAY)

    with pytest.raises(VoidNotAllowedError):
        check_void(paid, balance)
    # La devolución sí, y con ella anulada, también el cobro.
    check_void(back, balance)
    check_void(paid, invoice_balance(group, [paid], TODAY))


# ------------------------------------------------------------ lo vencido


@pytest.mark.req("RF-FA-14")
def test_vence_al_dia_siguiente_del_vencimiento():
    invoice = issued("100.00")

    on_time = invoice_balance([invoice], [], DUE)
    late = invoice_balance([invoice], [movement(invoice, "21.00")], AFTER + timedelta(days=4))

    assert (on_time.is_overdue, on_time.days_overdue(DUE), on_time.next_due) == (False, None, DUE)
    assert late.overdue == money("100.00")
    assert late.days_overdue(AFTER + timedelta(days=4)) == 5


@pytest.mark.req("RF-FA-14")
def test_sin_vencimiento_nunca_vence():
    invoice = issued("100.00", due=None)
    balance = invoice_balance([invoice], [], date(2030, 1, 1))
    assert not balance.is_overdue
    assert balance.next_due is None
    assert balance.due_now == money("121.00")


@pytest.mark.req("RF-FA-14")
def test_una_cobrada_no_vence():
    invoice = issued("100.00")
    balance = invoice_balance([invoice], [movement(invoice, "121.00")], AFTER)
    assert not balance.is_overdue
    assert balance.days_overdue(AFTER) is None


@pytest.mark.req("RF-FA-14")
@pytest.mark.req("RF-FA-05")
def test_la_garantia_vence_en_su_fecha():
    release = date(2027, 12, 16)
    with_guarantee = draft(line("1000.00")).with_guarantee(
        Guarantee(rate=Percentage.of("5"), due_date=release)
    )
    invoice = issue_at(with_guarantee, 1, due=DUE)
    held = invoice.totals.guarantee
    now_due = invoice.totals.amount_due
    assert held.is_positive()

    before = invoice_balance([invoice], [], AFTER)
    assert (before.overdue, before.due_now) == (now_due, now_due)
    assert before.pending == now_due + held

    # Cobrado lo de ahora, queda la garantía, que aún no toca.
    paid = [movement(invoice, now_due)]
    waiting = invoice_balance([invoice], paid, AFTER)
    assert (waiting.overdue, waiting.due_now) == (Money.zero(), Money.zero())
    assert (waiting.pending, waiting.next_due) == (held, release)

    released = invoice_balance([invoice], paid, release + timedelta(days=1))
    assert (released.overdue, released.due_now) == (held, held)


@pytest.mark.req("RF-FA-14")
def test_lo_cobrado_y_lo_rectificado_cubren_antes_lo_que_vence_antes():
    first, second = issued("100.00", 1), issued("100.00", 2, due=DUE + timedelta(days=30))
    common = difference("-50.00", first, second)

    balance = invoice_balance([first, second, common], [movement(second, "10.50")], AFTER)

    # De los 121,00 € del primero quedan 121 - 60,50 - 10,50.
    assert balance.overdue == money("50.00")
    assert balance.next_due == DUE
    assert balance.pending == money("171.00")


# ------------------------------------------------------------ antes de emitirla


@pytest.mark.req("RF-FA-04")
def test_el_saldo_que_dejaria_una_rectificativa():
    invoice = issued("1000.00")
    paid = [movement(invoice, "1210.00")]
    lower = corrective(line("-100.00"), rectified=(_cite(invoice),))
    replacement = corrective(
        line("1200.00"),
        rectified=(_cite(invoice, replaced=True),),
        correction_type=CorrectionType.SUBSTITUTION,
    )

    assert balance_once_issued(lower, [invoice], paid, TODAY).refundable == money("121.00")
    assert balance_once_issued(replacement, [invoice], paid, TODAY).pending == money("242.00")


# ------------------------------------------------------------ propiedades

_CENTS = st.integers(min_value=1, max_value=2_000_000)


def _money(cents: int) -> Money:
    return Money(Decimal(cents) / 100)


@st.composite
def settlements(
    data: st.DrawFn,
) -> tuple[list[Invoice], list[Payment], date]:
    """Un grupo con facturas, rectificativas por diferencias y movimientos cualesquiera."""
    draw = data
    count = draw(st.integers(min_value=1, max_value=3))
    group: list[Invoice] = [
        issued(
            str(_money(draw(_CENTS)).amount),
            number,
            due=draw(st.none() | st.integers(0, 90).map(lambda n: TODAY + timedelta(days=n))),
        )
        for number in range(1, count + 1)
    ]
    if draw(st.booleans()):
        total = sum(int(i.totals.base.amount * 100) for i in group)
        lowered = draw(st.integers(min_value=1, max_value=total))
        group.append(difference(f"-{_money(lowered).amount}", *group))
    movements = [
        movement(
            group[0],
            _money(draw(_CENTS)),
            draw(st.sampled_from(PaymentKind)),
            voided_at=draw(st.sampled_from([None, NOW])),
        )
        for _ in range(draw(st.integers(min_value=0, max_value=5)))
    ]
    return group, movements, TODAY + timedelta(days=draw(st.integers(0, 120)))


@pytest.mark.req("RF-FA-14")
@given(settlements())
def test_lo_vencido_nunca_supera_lo_pendiente(settlement):
    balance = invoice_balance(*settlement)
    pending = max(balance.pending, Money.zero())
    assert Money.zero() <= balance.overdue <= balance.due_now <= pending
    assert balance.is_overdue == (balance.days_overdue(settlement[2]) is not None)


@pytest.mark.req("RN-F-10")
@given(settlements(), st.randoms(use_true_random=False))
def test_el_orden_no_cambia_el_saldo(settlement, shuffler: random.Random):
    group, movements, today = settlement
    expected = invoice_balance(group, movements, today)
    shuffled_group, shuffled = list(group), list(movements)
    shuffler.shuffle(shuffled_group)
    shuffler.shuffle(shuffled)
    assert invoice_balance(shuffled_group, shuffled, today) == expected


@pytest.mark.req("RN-F-10")
@given(settlements(), _CENTS, st.sampled_from(PaymentKind))
def test_anular_es_como_si_no_hubiera_existido(settlement, cents, kind):
    group, movements, today = settlement
    extra = movement(group[0], _money(cents), kind)
    voided = dataclasses.replace(extra, voided_at=NOW)
    assert invoice_balance(group, [*movements, voided], today) == invoice_balance(
        group, movements, today
    )
    assert (
        invoice_balance(group, [*movements, extra], today).paid
        != invoice_balance(group, movements, today).paid
    )


@pytest.mark.req("RF-FA-06")
@given(_CENTS, st.lists(_CENTS, max_size=6))
def test_sin_rectificativas_es_lo_cobrable_menos_lo_cobrado(base, paid):
    invoice = issued(str(_money(base).amount))
    balance = invoice_balance([invoice], [movement(invoice, _money(c)) for c in paid], TODAY)
    assert balance.pending == invoice.totals.collectible - _money(sum(paid))
