"""Aprobar una factura histórica no toca la serie de la app (RN-F-08, ADR-017).

«F-2025-0099» es el número impreso por otro sistema, no la serie F de la app:
el contador no cambia y el siguiente número emitido sigue al anterior.
"""

import asyncio

import pytest

from tests.billing_support import add_customer, add_draft, create_account
from tests.documents_support import approve_numbered
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.conftest import issue_use_case, run_sql

pytestmark = pytest.mark.req("RN-F-08")


def _counters(database, tenant_id) -> list[tuple[object, ...]]:
    return [
        tuple(row)
        for row in run_sql(
            database,
            OWNER_ROLE,
            "SELECT series, year, last_number FROM series_counters WHERE tenant_id = :t "
            "ORDER BY series, year",
            {"t": tenant_id},
        )
    ]


def test_aprobar_f_2025_0099_no_cambia_el_contador_ni_el_siguiente_numero(database, app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    issue = issue_use_case(app_factory)
    first = asyncio.run(
        issue.execute(tenant_id, asyncio.run(add_draft(app_factory, tenant_id, customer_id)))
    )
    before = _counters(database, tenant_id)

    for number in ("F-2025-0099", "F-2026-0099"):
        asyncio.run(approve_numbered(app_factory, tenant_id, customer_id, number))

    assert _counters(database, tenant_id) == before
    second = asyncio.run(
        issue.execute(tenant_id, asyncio.run(add_draft(app_factory, tenant_id, customer_id)))
    )
    assert [str(issued.invoice.number) for issued in (first, second)] == [
        "F-2026-0001",
        "F-2026-0002",
    ]
