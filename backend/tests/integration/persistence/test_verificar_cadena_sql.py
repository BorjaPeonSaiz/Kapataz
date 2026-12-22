"""Verificador de la cadena contra PostgreSQL: una alteración hecha por SQL se detecta (ADR-012).

Criterio de terminado del Bloque 8. Los triggers impiden cambiar o borrar un
registro y una factura emitida (``test_inmutabilidad_sql``); aquí se simula a
quien los salta: el dueño de las tablas los desactiva, cambia la fila y los
vuelve a activar, en una sola transacción. El verificador lee con el rol de la
app, bajo RLS, como ``kapataz-admin``.
"""

import asyncio
import json
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from kapataz.application.use_cases.admin.verify_billing_chain import (
    ChainReport,
    VerifyBillingChain,
)
from kapataz.domain.billing.billing_record import RecordType, canonical_json, compute_record_hash
from kapataz.domain.billing.chain_audit import AnomalyKind
from kapataz.infrastructure.clock import FrozenClock
from tests.billing_support import add_corrective_draft
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.conftest import ISSUE_AT, issue_new, issue_use_case, run_sql

pytestmark = [pytest.mark.req("RN-F-07"), pytest.mark.owasp("A08")]

A = AnomalyKind


def _verify(factory, tenant_id) -> ChainReport:
    use_case = VerifyBillingChain(factory, FrozenClock(ISSUE_AT + timedelta(hours=1)))
    return asyncio.run(use_case.execute(tenant_id))


def _tamper(database, tenant_id, tables: tuple[str, ...], *statements: tuple[str, dict[str, Any]]):
    """Como quien salta los triggers: los desactiva, cambia y los vuelve a activar."""

    async def run() -> None:
        engine = database.engine(OWNER_ROLE)
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
                )
                for table in tables:
                    await conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
                for statement, params in statements:
                    await conn.execute(text(statement), params)
                for table in tables:
                    await conn.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
        finally:
            await engine.dispose()

    asyncio.run(run())


def _content(database, record_id) -> dict[str, Any]:
    [(stored,)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT canonical_json FROM billing_records WHERE id = :id",
        {"id": record_id},
    )
    loaded: dict[str, Any] = json.loads(stored)
    return loaded


def _found(report: ChainReport) -> list[tuple[AnomalyKind, object, object]]:
    return [(a.kind, a.record_id, a.invoice_id) for a in report.anomalies]


def test_una_cadena_con_una_rectificativa_esta_integra(app_factory):
    tenant_id, [first] = issue_new(app_factory, 1)
    draft = asyncio.run(
        add_corrective_draft(app_factory, tenant_id, first.invoice.customer_id, first.invoice)
    )
    asyncio.run(issue_use_case(app_factory).execute(tenant_id, draft))

    report = _verify(app_factory, tenant_id)

    assert report.is_intact
    assert (report.records, report.issued_invoices) == (2, 2)


def test_a08_cadena_alterada_detectada(database, app_factory):
    tenant_id, issued = issue_new(app_factory, 3)
    assert _verify(app_factory, tenant_id).is_intact
    second = issued[1]
    content = _content(database, second.record.id)
    content["ImporteTotal"] = "1.00"

    _tamper(
        database,
        tenant_id,
        ("billing_records",),
        (
            "UPDATE billing_records SET canonical_json = :c WHERE id = :id",
            {"c": canonical_json(content), "id": second.record.id},
        ),
    )

    report = _verify(app_factory, tenant_id)
    assert _found(report) == [
        (A.HASH_MISMATCH, second.record.id, second.invoice.id),
        (A.CONTENT_MISMATCH, second.record.id, second.invoice.id),
    ]
    assert (report.records, report.issued_invoices) == (3, 3)


def test_con_la_huella_recalculada_se_detecta_por_el_enlace_y_la_factura(database, app_factory):
    tenant_id, issued = issue_new(app_factory, 3)
    second, third = issued[1], issued[2]
    content = _content(database, second.record.id)
    content["ImporteTotal"] = "1.00"
    new_hash = compute_record_hash(RecordType.REGISTRATION, content)

    _tamper(
        database,
        tenant_id,
        ("billing_records",),
        (
            "UPDATE billing_records SET canonical_json = :c, hash = :h WHERE id = :id",
            {"c": canonical_json(content), "h": new_hash, "id": second.record.id},
        ),
    )

    assert _found(_verify(app_factory, tenant_id)) == [
        (A.CONTENT_MISMATCH, second.record.id, second.invoice.id),
        (A.PREVIOUS_HASH_MISMATCH, third.record.id, third.invoice.id),
    ]


def test_un_cambio_en_la_factura_que_la_huella_no_ve(database, app_factory):
    tenant_id, issued = issue_new(app_factory, 2)
    first = issued[0]

    _tamper(
        database,
        tenant_id,
        ("invoices",),
        (
            "UPDATE invoices SET recipient_name = 'Otro Cliente' WHERE id = :id",
            {"id": first.invoice.id},
        ),
    )

    assert _found(_verify(app_factory, tenant_id)) == [
        (A.CONTENT_MISMATCH, first.record.id, first.invoice.id)
    ]


def test_el_ultimo_registro_borrado(database, app_factory):
    tenant_id, issued = issue_new(app_factory, 2)
    first, second = issued

    _tamper(
        database,
        tenant_id,
        ("billing_records", "billing_chain_heads"),
        (
            "UPDATE billing_chain_heads SET last_record_id = :first WHERE tenant_id = :t",
            {"first": first.record.id, "t": tenant_id},
        ),
        ("DELETE FROM billing_records WHERE id = :id", {"id": second.record.id}),
    )

    report = _verify(app_factory, tenant_id)
    assert _found(report) == [(A.RECORD_MISSING, None, second.invoice.id)]
    assert (report.records, report.issued_invoices) == (1, 2)


def test_cada_cuenta_verifica_solo_su_cadena(database, app_factory):
    altered, issued = issue_new(app_factory, 1)
    other, _ = issue_new(app_factory, 1)

    _tamper(
        database,
        altered,
        ("invoices",),
        (
            "UPDATE invoices SET recipient_name = 'Otro Cliente' WHERE id = :id",
            {"id": issued[0].invoice.id},
        ),
    )

    assert not _verify(app_factory, altered).is_intact
    report = _verify(app_factory, other)
    assert report.is_intact
    assert (report.records, report.issued_invoices) == (1, 1)
