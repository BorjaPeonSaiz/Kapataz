"""Aprobar una factura histórica no genera ningún registro de facturación (RN-F-08, ADR-017).

El histórico no entra en la cadena de ``BillingRecord`` (RN-F-07): ni registro
nuevo ni cambio de la cabeza de la cadena.
"""

import asyncio

import pytest

from tests.billing_support import add_customer, add_draft, create_account
from tests.documents_support import approve_numbered
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.conftest import issue_use_case, run_sql

pytestmark = pytest.mark.req("RN-F-08")


def _chain(database, tenant_id) -> tuple[object, ...]:
    [row] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT (SELECT count(*) FROM billing_records r WHERE r.tenant_id = :t), "
        "(SELECT h.last_record_id FROM billing_chain_heads h WHERE h.tenant_id = :t)",
        {"t": tenant_id},
    )
    return tuple(row)


def test_aprobar_una_factura_historica_no_crea_registros(database, app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    issued = asyncio.run(
        issue_use_case(app_factory).execute(
            tenant_id, asyncio.run(add_draft(app_factory, tenant_id, customer_id))
        )
    )
    before = _chain(database, tenant_id)
    assert before == (1, issued.record.id)

    asyncio.run(approve_numbered(app_factory, tenant_id, customer_id, "F-2025-0099"))

    assert _chain(database, tenant_id) == before
