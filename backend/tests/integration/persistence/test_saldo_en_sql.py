"""El saldo que calcula el SQL es el del dominio, y no se cobra dos veces a la vez (ADR-037).

``balance_sql`` repite en la base de datos ``domain.billing.balance`` para
listar sin leer las facturas una a una. Aquí se leen las mismas por los dos
caminos, en varias fechas: antes de vencer, con parte vencida y con la garantía
vencida.
"""

import asyncio
from collections import Counter
from collections.abc import Iterable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from kapataz.application.ports.receivables import InvoiceFilter
from kapataz.application.use_cases.invoices.corrections import CreateCorrection
from kapataz.application.use_cases.invoices.movements import (
    MovementInput,
    RegisterMovement,
    VoidMovement,
)
from kapataz.domain.billing.balance import (
    InvoiceBalance,
    PaymentStatus,
    invoice_balance,
    standing_invoices,
    substitutions,
)
from kapataz.domain.billing.codes import CorrectionType, InvoiceType
from kapataz.domain.billing.correction import CorrectionCause, CorrectionRequest, CorrectLine
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.invoice import CorrectiveInvoice, Guarantee, Invoice
from kapataz.domain.billing.line_item import LineItem, RectifiedLine
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.payment import PaymentKind, PaymentMethod
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import (
    DirectIssue,
    add_account_user,
    add_customer,
    corrective_of,
    create_account,
    draft_invoice,
)

pytestmark = pytest.mark.req("RF-FA-06")

START = datetime(2026, 11, 18, 10, tzinfo=UTC)
DUE = date(2026, 12, 18)
LATER = date(2027, 1, 18)
GUARANTEE_DUE = date(2027, 11, 18)
DATES = (date(2026, 11, 20), date(2026, 12, 19), date(2027, 2, 1), date(2028, 1, 1))
MAX_WAIT_S = 20


def _line(price: str, quantity: str = "1") -> LineItem:
    return LineItem(
        description="Trabajo", quantity=Quantity.of(quantity), unit_price=Money.of(price)
    )


class _Account:
    """Una cuenta que factura, cobra y corrige con los casos de uso de verdad."""

    def __init__(self, factory) -> None:
        self.factory = factory
        self.clock = FrozenClock(START)
        self.tenant_id = asyncio.run(create_account(factory))
        self.user_id = asyncio.run(add_account_user(factory, self.tenant_id))
        self.customer_id = asyncio.run(add_customer(factory, self.tenant_id))

    def run(self, work):
        async def execute():
            async with self.factory() as uow:
                await uow.set_tenant(self.tenant_id)
                result = await work(uow)
                await uow.commit()
            return result

        return asyncio.run(execute())

    def draft(self, *lines: LineItem, due: date | None = DUE) -> Invoice:
        draft = draft_invoice(self.tenant_id, self.customer_id, lines=lines or (_line("1000.00"),))
        return draft.with_dates(operation_date=None, due_date=due)

    def issue(self, draft: Invoice) -> Invoice:
        self.run(lambda uow: uow.invoices.add_draft(draft))
        return self.issue_saved(draft.id)

    def issue_saved(self, draft_id: InvoiceId) -> Invoice:
        # Cada una en su minuto: la más antigua del grupo lleva el saldo.
        self.clock.advance(timedelta(minutes=1))
        use_case = DirectIssue(self.factory, self.clock)
        return asyncio.run(use_case.execute(self.tenant_id, draft_id)).invoice

    async def move(
        self,
        invoice: Invoice,
        amount: str,
        kind: PaymentKind = PaymentKind.PAYMENT,
        *,
        factory=None,
    ):
        use_case = RegisterMovement(factory or self.factory, self.clock, FakeSubscriptions())
        return await use_case.execute(
            self.tenant_id,
            self.user_id,
            invoice.id,
            MovementInput(
                kind=kind,
                amount=Money.of(amount),
                paid_at=START.date(),
                method=PaymentMethod.TRANSFER,
            ),
        )

    async def void(self, invoice: Invoice, payment_id):
        use_case = VoidMovement(self.factory, self.clock, FakeSubscriptions())
        return await use_case.execute(self.tenant_id, self.user_id, invoice.id, payment_id)

    async def correct(self, invoice: Invoice, request: CorrectionRequest):
        use_case = CreateCorrection(self.factory, self.clock, FakeSubscriptions())
        return await use_case.execute(self.tenant_id, self.user_id, invoice.id, request)

    def corrected(self, invoice: Invoice, request: CorrectionRequest) -> Invoice:
        return self.issue_saved(asyncio.run(self.correct(invoice, request)).invoice.id)


def _price(price: str) -> CorrectionRequest:
    line = CorrectLine(position=1, quantity=Quantity.one(), unit_price=Money.of(price))
    return CorrectionRequest(cause=CorrectionCause.WRONG_AMOUNT, lines=(line,))


WRONG_DATA = CorrectionRequest(cause=CorrectionCause.WRONG_DATA)


@pytest.fixture
def account(app_factory) -> _Account:
    return _Account(app_factory)


def _fill(account: _Account) -> None:
    """Cada forma de cobrar y corregir que cambia un saldo."""
    pay = lambda *args, **kwargs: asyncio.run(account.move(*args, **kwargs))  # noqa: E731
    account.issue(account.draft())
    account.issue(account.draft(due=LATER))
    pay(account.issue(account.draft()), "500.00")
    pay(account.issue(account.draft()), "1210.00")

    # Cobrada y rectificada a la baja dos veces; se devuelve una parte.
    lowered = account.issue(account.draft())
    pay(lowered, "1210.00")
    account.corrected(lowered, _price("900.00"))
    account.corrected(lowered, _price("800.00"))
    pay(lowered, "42.00", kind=PaymentKind.REFUND)

    # Sustituida con un cobro a cuenta; la nueva se corrige por diferencias.
    substituted = account.issue(account.draft())
    pay(substituted, "210.00")
    new = account.corrected(substituted, WRONG_DATA)
    account.corrected(new, _price("700.00"))
    pay(new, "100.00")

    # Rectificada entera: no hay nada que cobrar.
    gone = account.issue(account.draft())
    account.corrected(gone, CorrectionRequest(cause=CorrectionCause.NOT_DUE))

    # Con un cobro anulado.
    voided = account.issue(account.draft())
    [movement] = pay(voided, "300.00").settlement.movements
    asyncio.run(account.void(voided, movement.id))

    # IRPF, y garantía con su propia fecha, cobrada a medias y rebajada.
    pay(account.issue(account.draft().with_withholding(Percentage.of("15"))), "1060.00")
    guarantee = Guarantee(rate=Percentage.of("5"), due_date=GUARANTEE_DUE)
    held = account.issue(account.draft().with_guarantee(guarantee))
    pay(held, "1000.00")
    account.corrected(held, _price("950.00"))

    # Dos facturas que corrige una sola rectificativa, como en una obra por fases.
    first = account.issue(account.draft(_line("300.00"), due=DUE))
    second = account.issue(account.draft(_line("200.00"), due=LATER))
    both = corrective_of(account.tenant_id, account.customer_id, first)
    cited = corrective_of(account.tenant_id, account.customer_id, second).rectified
    account.issue(replace(both, lines=(_line("-250.00"),), rectified=(*both.rectified, *cited)))
    pay(second, "50.00")

    account.run(lambda uow: uow.invoices.add_draft(account.draft()))


async def _expected(uow, invoices: Iterable[Invoice], today: date):
    """Lo que dice el dominio de cada una: su saldo, quién lo lleva y quién la sustituye."""
    expected: dict[InvoiceId, tuple[InvoiceBalance | None, InvoiceId | None, InvoiceId | None]] = {}
    for invoice in invoices:
        if not invoice.is_issued:
            expected[invoice.id] = (None, None, None)
            continue
        group = await uow.invoices.list_group([invoice.id])
        substitute = substitutions(group).get(invoice.id)
        if substitute is not None:
            expected[invoice.id] = (None, None, substitute)
            continue
        payments = await uow.payments.list_for([item.id for item in group])
        carrier = standing_invoices(group)[0].id
        balance = invoice_balance(group, payments, today)
        expected[invoice.id] = (balance, None if carrier == invoice.id else carrier, None)
    return expected


@pytest.mark.req("RF-FA-14")
@pytest.mark.parametrize("today", DATES)
def test_el_saldo_en_sql_es_el_del_dominio(account, today):
    _fill(account)

    async def compare(uow):
        rows = await uow.receivables.page(
            wanted=InvoiceFilter.ALL, search=None, after=None, limit=100, today=today
        )
        invoices = [await uow.invoices.get(row.id) for row in rows]
        counts = await uow.receivables.counts(search=None, today=today)
        listed = {
            wanted: await uow.receivables.page(
                wanted=wanted, search=None, after=None, limit=100, today=today
            )
            for wanted in InvoiceFilter
        }
        overdue = await uow.receivables.overdue(today=today)
        unpaid = await uow.billing_queries.unpaid_invoices(customer_id=None, limit=100, today=today)
        return (
            rows,
            await _expected(uow, invoices, today),
            counts,
            listed,
            overdue,
            unpaid,
            {
                item.invoice_id
                for invoice in invoices
                if isinstance(invoice, CorrectiveInvoice)
                and invoice.is_issued
                and invoice.correction_type is CorrectionType.DIFFERENCE
                for item in invoice.rectified
            },
        )

    rows, expected, counts, listed, overdue, unpaid, rectified = account.run(compare)

    assert len(rows) == 20
    for row in rows:
        balance, carrier, substitute = expected[row.id]
        assert row.balance == balance, row.number
        assert (None if row.balance_of is None else row.balance_of.id) == carrier
        assert (None if row.substituted_by is None else row.substituted_by.id) == substitute
        assert row.rectified == (row.id in rectified), row.number
    assert len(rectified) == 6

    # Cada saldo cuenta una vez, en la factura que lo lleva.
    carried = {
        invoice_id: balance
        for invoice_id, (balance, carrier, _) in expected.items()
        if balance is not None and carrier is None
    }
    by_filter = {
        InvoiceFilter.ALL: set(expected),
        InvoiceFilter.DRAFT: {i for i, found in expected.items() if found == (None, None, None)},
        InvoiceFilter.UNPAID: {i for i, b in carried.items() if b.pending.is_positive()},
        InvoiceFilter.OVERDUE: {i for i, b in carried.items() if b.is_overdue},
        InvoiceFilter.PAID: {i for i, b in carried.items() if b.status is PaymentStatus.PAID},
        InvoiceFilter.REFUND_DUE: {
            i for i, b in carried.items() if b.status is PaymentStatus.REFUND_DUE
        },
    }
    assert {wanted: {row.id for row in found} for wanted, found in listed.items()} == by_filter
    assert dict(counts) == {wanted: len(ids) for wanted, ids in by_filter.items()}
    late = [carried[i].overdue for i in by_filter[InvoiceFilter.OVERDUE]]
    assert (overdue.count, overdue.amount) == (len(late), sum(late, Money.zero()))
    assert {InvoiceId(row.ref.id): row.balance for row in unpaid} == {
        i: carried[i] for i in by_filter[InvoiceFilter.UNPAID]
    }


def test_el_listado_se_pagina_y_se_busca_en_sql(account):
    issued = [account.issue(account.draft()) for _ in range(3)]
    draft = account.draft()
    account.run(lambda uow: uow.invoices.add_draft(draft))

    async def pages(uow):
        seen: list[InvoiceId] = []
        after = None
        while True:
            page = await uow.receivables.page(
                wanted=InvoiceFilter.ALL, search=None, after=after, limit=1, today=DATES[0]
            )
            if not page:
                return seen
            seen.append(page[0].id)
            after = page[0].cursor

    assert account.run(pages) == [draft.id, *(invoice.id for invoice in reversed(issued))]

    def found(search: str):
        return account.run(
            lambda uow: uow.receivables.page(
                wanted=InvoiceFilter.ALL, search=search, after=None, limit=10, today=DATES[0]
            )
        )

    assert [row.id for row in found("f-2026-0002")] == [issued[1].id]
    assert len(found("CLIENTE éjemplo")) == 4
    # Los comodines de LIKE se buscan tal cual.
    assert found("%") == found("_") == ()


@pytest.mark.req("RF-FA-04")
@pytest.mark.req("RN-F-03")
def test_la_linea_que_corrige_se_guarda_y_se_lee(account):
    invoice = account.issue(account.draft())
    first = account.corrected(invoice, _price("900.00"))
    second = account.corrected(invoice, _price("850.00"))

    loaded = account.run(lambda uow: uow.invoices.get(second.id))

    assert isinstance(loaded, CorrectiveInvoice)
    assert loaded.lines[0].rectifies == RectifiedLine(invoice.id, 1)
    # Sobre lo que dejó la primera, no sobre la factura.
    assert (first.totals.base, loaded.totals.base) == (Money.of("-100.00"), Money.of("-50.00"))
    assert (loaded.correction_type, loaded.invoice_type) == (
        CorrectionType.DIFFERENCE,
        InvoiceType.R4,
    )


def _race(*calls) -> Counter[str]:
    async def run():
        async with asyncio.timeout(MAX_WAIT_S):
            return await asyncio.gather(*calls, return_exceptions=True)

    return Counter(
        type(result).__name__ if isinstance(result, Exception) else "ok"
        for result in asyncio.run(run())
    )


@pytest.mark.req("RN-F-10")
def test_dos_cobros_a_la_vez_no_pasan_de_lo_pendiente(account):
    invoice = account.issue(account.draft())

    results = _race(*(account.move(invoice, "700.00") for _ in range(4)))

    assert results == {"ok": 1, "PaymentExceedsPendingError": 3}
    [paid] = account.run(lambda uow: uow.payments.list_for([invoice.id]))
    voids = _race(*(account.void(invoice, paid.id) for _ in range(3)))
    assert voids == {"ok": 1, "PaymentAlreadyVoidedError": 2}


@pytest.mark.req("RF-FA-04")
def test_dos_pestanas_no_preparan_dos_rectificativas(account):
    invoice = account.issue(account.draft())

    results = _race(*(account.correct(invoice, _price("900.00")) for _ in range(4)))

    assert results == {"ok": 1, "CorrectionNotAvailableError": 3}


@pytest.mark.req("RN-10")
def test_otra_cuenta_no_ve_ni_cuenta_estas_facturas(account, app_factory):
    invoice = account.issue(account.draft())
    other = _Account(app_factory)

    async def look(uow):
        page = await uow.receivables.page(
            wanted=InvoiceFilter.ALL, search=None, after=None, limit=10, today=DATES[-1]
        )
        counts = await uow.receivables.counts(search=None, today=DATES[-1])
        overdue = await uow.receivables.overdue(today=DATES[-1])
        group = await uow.invoices.list_group([invoice.id, InvoiceId(uuid4())])
        return page, set(counts.values()), overdue.count, group

    assert other.run(look) == ((), {0}, 0, ())


def _telling_when_locked(factory, locked: asyncio.Event):
    """Las mismas unidades de trabajo, que avisan al tener bloqueada la cabeza de la cadena."""

    @asynccontextmanager
    async def open_unit_of_work():
        async with factory() as uow:
            chain = uow.billing_chain
            lock = chain.lock_head

            async def lock_and_tell():
                head = await lock()
                locked.set()
                return head

            chain.lock_head = lock_and_tell
            yield uow

    return open_unit_of_work


@pytest.mark.req("RN-F-10")
@pytest.mark.parametrize(
    ("first", "results", "pending"),
    [
        # Se cobra todo y después se rebaja: hay que devolver la rebaja.
        ("cobro", ["ok", "ok"], "-121.00"),
        # Rebajada, ya solo quedan 1.089,00 €: el cobro de 1.210,00 € no cabe.
        ("rectificativa", ["ok", "PaymentExceedsPendingError"], "1089.00"),
    ],
)
def test_cobrar_y_rectificar_a_la_vez_se_esperan(account, first, results, pending):
    """R8-B-02: el segundo arranca con la cabeza ya bloqueada; le espera y ve lo que hizo."""
    invoice = account.issue(account.draft())
    draft = asyncio.run(account.correct(invoice, _price("900.00"))).invoice
    account.clock.advance(timedelta(minutes=1))

    def pay(factory):
        return account.move(invoice, "1210.00", factory=factory)

    def issue(factory):
        return DirectIssue(factory, account.clock).execute(account.tenant_id, draft.id)

    async def race():
        locked = asyncio.Event()
        start, then = (pay, issue) if first == "cobro" else (issue, pay)

        async def after_the_lock():
            await locked.wait()
            return await then(account.factory)

        async with asyncio.timeout(MAX_WAIT_S):
            done = await asyncio.gather(
                start(_telling_when_locked(account.factory, locked)),
                after_the_lock(),
                return_exceptions=True,
            )
        return [type(item).__name__ if isinstance(item, Exception) else "ok" for item in done]

    async def balance(uow):
        group = await uow.invoices.list_group([invoice.id])
        payments = await uow.payments.list_for([item.id for item in group])
        return invoice_balance(group, payments, DATES[0]).pending

    assert asyncio.run(race()) == results
    assert account.run(balance) == Money.of(pending)
