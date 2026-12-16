"""Una obra por fases contra PostgreSQL: restas, lo pendiente y cerrar la obra (RF-FA-10)."""

import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from kapataz.application.use_cases.invoices.create_invoice_drafts import (
    InvoiceQuote,
    PhaseRequest,
)
from kapataz.application.use_cases.invoices.quote_billing import (
    CloseQuoteBilling,
    GetQuoteBilling,
)
from kapataz.domain.billing.codes import BillingPhase, LineOrigin, RecipientType
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import (
    DirectIssue,
    add_accepted_quote,
    add_account_user,
    add_customer,
    create_account,
)
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.conftest import run_sql

pytestmark = [pytest.mark.req("RF-FA-10"), pytest.mark.req("RN-F-12")]

AT = datetime(2026, 11, 20, 10, tzinfo=UTC)
MAX_WAIT_S = 20


class _Scene:
    """Un presupuesto aceptado de 1.000 € de una empresa."""

    def __init__(self, database, factory) -> None:
        self.factory = factory
        self.clock = FrozenClock(AT)
        self.subscriptions = FakeSubscriptions()
        self.tenant_id = asyncio.run(create_account(factory))
        self.user_id = asyncio.run(add_account_user(factory, self.tenant_id))
        customer_id = asyncio.run(add_customer(factory, self.tenant_id))
        version = asyncio.run(
            add_accepted_quote(
                factory,
                self.tenant_id,
                customer_id,
                recipient_type=RecipientType.BUSINESS,
                dwelling_over_two_years=None,
                subject="Reforma de baño",
            )
        )
        self.line_id = version.lines[0].id
        [(self.quote_id,)] = run_sql(
            database,
            OWNER_ROLE,
            "SELECT quote_id FROM quote_versions WHERE id = :id",
            {"id": version.id},
        )

    def prepare(self, phase, **changes):
        # Con la misma hora de creación, el orden de las facturas sería el del UUID.
        self.clock.advance(timedelta(minutes=1))
        use_case = InvoiceQuote(self.factory, self.clock, self.subscriptions)
        request = PhaseRequest(phase=phase, **changes)
        [view] = asyncio.run(use_case.execute(self.tenant_id, self.user_id, self.quote_id, request))
        return view

    def issue(self, view):
        direct = DirectIssue(self.factory, self.clock)
        return asyncio.run(direct.execute(self.tenant_id, view.invoice.id)).invoice

    def billing(self):
        return asyncio.run(GetQuoteBilling(self.factory).execute(self.tenant_id, self.quote_id))

    async def close(self, view):
        use_case = CloseQuoteBilling(self.factory, self.clock, self.subscriptions)
        return await use_case.execute(
            self.tenant_id,
            self.user_id,
            self.quote_id,
            view.invoice.id,
            view.invoice.lock_version,
        )


def test_la_final_guarda_y_vuelve_a_leer_las_restas_que_cita(database, app_factory):
    scene = _Scene(database, app_factory)
    advance = scene.issue(scene.prepare(BillingPhase.ADVANCE, gross_amount=Money.of("363.00")))
    final = scene.issue(scene.prepare(BillingPhase.FINAL))
    billing = scene.billing()

    [works, deduction] = final.lines
    assert works.origin is LineOrigin.QUOTE
    assert (deduction.prior_invoice_id, deduction.base) == (advance.id, Money.of("-300.00"))
    assert final.totals.base == Money.of("700.00")
    assert billing.quote.status is QuoteStatus.INVOICED
    assert billing.summary.difference.is_zero()
    assert [invoice.id for invoice in billing.invoices] == [advance.id, final.id]


@pytest.mark.req("RF-FA-08")
@pytest.mark.req("RF-PR-04")
def test_dos_pestanas_cierran_la_obra_una_sola_vez(database, app_factory):
    scene = _Scene(database, app_factory)
    scene.issue(scene.prepare(BillingPhase.PROGRESS, done={scene.line_id: Quantity.one()}))
    settled = scene.prepare(BillingPhase.FINAL)
    assert settled.invoice.totals.base.is_zero()

    async def race():
        async with asyncio.timeout(MAX_WAIT_S):
            return await asyncio.gather(
                *(scene.close(settled) for _ in range(3)), return_exceptions=True
            )

    results = Counter(
        type(result).__name__ if isinstance(result, Exception) else "ok"
        for result in asyncio.run(race())
    )

    assert results == {"ok": 1, "InvoiceNotFoundError": 2}
    billing = scene.billing()
    assert billing.quote.status is QuoteStatus.INVOICED
    assert [invoice.phase_type for invoice in billing.invoices] == [BillingPhase.PROGRESS]
    events = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM audit_events WHERE tenant_id = :t "
        "AND event_type = 'quote_billing_closed'",
        {"t": scene.tenant_id},
    )
    assert [tuple(row) for row in events] == [(1,)]
