"""Dos pestañas a la vez sobre el mismo presupuesto o borrador, contra PostgreSQL (RF-FA-03)."""

import asyncio
from collections import Counter
from datetime import UTC, datetime

import pytest

from kapataz.application.use_cases.invoices.create_invoice_drafts import (
    InvoiceQuote,
    PhaseRequest,
)
from kapataz.application.use_cases.invoices.delete_invoice_draft import DeleteInvoiceDraft
from kapataz.domain.billing.codes import BillingPhase, RecipientType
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

pytestmark = pytest.mark.req("RF-FA-03")

AT = datetime(2026, 11, 20, 10, tzinfo=UTC)
MAX_WAIT_S = 20


class _Scenario:
    def __init__(self, database, factory) -> None:
        self.database = database
        self.factory = factory
        self.tenant_id = asyncio.run(create_account(factory))
        self.user_id = asyncio.run(add_account_user(factory, self.tenant_id))
        customer_id = asyncio.run(add_customer(factory, self.tenant_id))
        version = asyncio.run(
            add_accepted_quote(
                factory,
                self.tenant_id,
                customer_id,
                recipient_type=RecipientType.PRIVATE,
                dwelling_over_two_years=True,
                subject="Reforma de baño",
            )
        )
        [(self.quote_id,)] = run_sql(
            database,
            OWNER_ROLE,
            "SELECT quote_id FROM quote_versions WHERE id = :id",
            {"id": version.id},
        )

    async def prepare(self):
        use_case = InvoiceQuote(self.factory, FrozenClock(AT), FakeSubscriptions())
        return await use_case.execute(
            self.tenant_id, self.user_id, self.quote_id, PhaseRequest(phase=BillingPhase.FULL)
        )

    def query(self, statement):
        return [
            tuple(row)
            for row in run_sql(self.database, OWNER_ROLE, statement, {"t": self.tenant_id})
        ]


def _race(*calls):
    async def run():
        async with asyncio.timeout(MAX_WAIT_S):
            return await asyncio.gather(*calls, return_exceptions=True)

    return Counter(
        type(result).__name__ if isinstance(result, Exception) else "ok"
        for result in asyncio.run(run())
    )


def test_dos_pestanas_no_preparan_dos_veces_el_mismo_presupuesto(database, app_factory):
    scene = _Scenario(database, app_factory)

    results = _race(*(scene.prepare() for _ in range(4)))

    assert results == {"ok": 1, "PhaseNotAvailableError": 3}
    assert scene.query("SELECT count(*) FROM invoices WHERE tenant_id = :t") == [(1,)]


@pytest.mark.req("RN-F-01")
@pytest.mark.req("RF-PR-04")
@pytest.mark.req("RF-FA-08")
def test_emitir_y_borrar_a_la_vez_no_deja_las_cosas_a_medias(database, app_factory):
    scene = _Scenario(database, app_factory)
    [view] = asyncio.run(scene.prepare())
    issue = DirectIssue(app_factory, FrozenClock(AT))
    delete = DeleteInvoiceDraft(app_factory, FrozenClock(AT), FakeSubscriptions())

    results = _race(
        issue.execute(scene.tenant_id, view.invoice.id),
        delete.execute(scene.tenant_id, scene.user_id, view.invoice.id, view.invoice.lock_version),
    )

    assert results["ok"] == 1
    issued = scene.query(
        "SELECT i.series || '-' || i.number, q.status, v.unit FROM invoices i "
        "JOIN quote_versions qv ON qv.id = i.quote_version_id JOIN quotes q ON q.id = qv.quote_id "
        "JOIN invoice_lines v ON v.invoice_id = i.id WHERE i.tenant_id = :t"
    )
    events = [
        row[0]
        for row in scene.query(
            "SELECT event_type FROM audit_events WHERE tenant_id = :t ORDER BY event_type"
        )
    ]
    if results["InvoiceAlreadyIssuedError"]:
        assert [row[:2] for row in issued] == [("F-1", "invoiced")]
        assert events == ["invoice_draft_created", "invoice_issued"]
    else:
        # Ganó el borrado: no se gastó ningún número y el presupuesto sigue aceptado.
        assert results["InvoiceNotFoundError"] == 1
        assert issued == []
        assert scene.query("SELECT status FROM quotes WHERE tenant_id = :t") == [("accepted",)]
        assert events == ["invoice_draft_created", "invoice_draft_deleted"]
