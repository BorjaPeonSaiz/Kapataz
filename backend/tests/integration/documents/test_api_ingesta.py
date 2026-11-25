"""/api/documents contra PostgreSQL real con el rol de la app (RF-IN-01 a RF-IN-09, RN-10).

Lo mismo que ``tests/e2e_api/test_documents_api.py``, pero con RLS, los
triggers del histórico (KZF08) y el ``NOTIFY`` del progreso de verdad. La cola
se procesa con ``IngestDocument`` y el intérprete doble (sin Claude).
"""

import asyncio
import json
from uuid import UUID

import pytest
from sqlalchemy import text

from kapataz.api.csrf import CSRF_HEADER
from kapataz.application.ports.ingestion import ExtractedDocument
from kapataz.infrastructure.persistence.database import SqlDatabaseProbe
from kapataz.infrastructure.persistence.document_changes import PostgresDocumentChangeFeed
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.documents_api_support import log_in, model_extraction, process, switch_to, upload_one
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.support import harness

NOT_FOUND = "/problemas/documento-no-encontrado"


def _app_harness(database, **kwargs):
    engine = database.engine(APP_ROLE)
    return harness(
        uow_factory=SqlAlchemyUnitOfWorkFactory(engine),
        database_probe=SqlDatabaseProbe(engine),
        **kwargs,
    )


def _owner_scalar(database, sql, **params):
    async def run():
        engine = database.engine(OWNER_ROLE)
        try:
            async with engine.connect() as conn:
                return await conn.scalar(text(sql), params)
        finally:
            await engine.dispose()

    return asyncio.run(run())


@pytest.mark.req("RF-IN-01")
@pytest.mark.req("RF-IN-05")
@pytest.mark.req("RF-IN-06")
@pytest.mark.req("RF-IN-08")
@pytest.mark.req("RF-IN-09")
@pytest.mark.req("RN-08")
def test_subir_procesar_corregir_aprobar_excluir_y_reabrir(database):
    wrong_total = model_extraction(total="1300.00", amount_due=None)
    with _app_harness(database) as h:
        tenant_id = log_in(h, "api-ingesta-flujo@ejemplo.es")
        document_id = upload_one(h, "Factura Ruiz.pdf")
        process(h, tenant_id, document_id, outcome=ExtractedDocument(wrong_total))
        review = h.client.get(f"/api/documents/{document_id}").json()
        values = review["extraction"]["values"]
        values["total"] = values["amount_due"] = "1210.00"
        corrected = h.put(f"/api/documents/{document_id}/extraction", values)
        approved = h.post(f"/api/documents/{document_id}/approve", {})
        historical_after_approve = _owner_scalar(
            database,
            "SELECT count(*) FROM historical_invoices WHERE source_document_id = :d",
            d=UUID(document_id),
        )
        listed = h.client.get("/api/documents", params={"status": "approved"}).json()
        excluded = h.post(f"/api/documents/{document_id}/exclude")
        historical_after_exclude = _owner_scalar(
            database,
            "SELECT count(*) FROM historical_invoices WHERE source_document_id = :d",
            d=UUID(document_id),
        )
        reopened = h.post(f"/api/documents/{document_id}/reopen")
        extractions = _owner_scalar(
            database,
            "SELECT count(*) FROM extractions WHERE source_document_id = :d",
            d=UUID(document_id),
        )

    assert review["status"] == "needs_review"
    assert "total_no_cuadra" in {reason["code"] for reason in review["review_reasons"]}
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["status"] == "ready"
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["customer"]["tax_id"] == "B12345674"
    assert historical_after_approve == 1
    assert [doc["id"] for doc in listed["items"]] == [document_id]
    assert excluded.json()["status"] == "excluded"
    assert historical_after_exclude == 0
    assert reopened.json()["status"] == "ready"
    # La extracción del modelo y la corrección se conservan (ADR-017).
    assert extractions == 2


@pytest.mark.req("RF-IN-07")
def test_el_mismo_pdf_en_la_misma_cuenta_es_duplicado_y_en_otra_no(database):
    content = b"%PDF-1.7\n% mismo contenido en dos cuentas\n%%EOF\n"
    with _app_harness(database) as h:
        log_in(h, "api-ingesta-dup-a@ejemplo.es")
        first = upload_one(h, "A.pdf", content)
        again = h.upload(("B.pdf", content)).json()["items"]
        switch_to(h, "api-ingesta-dup-b@ejemplo.es")
        elsewhere = h.upload(("C.pdf", content)).json()["items"]

    assert [(i["outcome"], i.get("existing_document_id")) for i in again] == [("duplicate", first)]
    # En otra cuenta no se revela que exista: entra como uno nuevo.
    assert [i["outcome"] for i in elsewhere] == ["imported"]
    assert elsewhere[0]["document"]["id"] != first


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_un_documento_de_otra_cuenta_responde_404_con_rls(database):
    with _app_harness(database) as h:
        tenant_id = log_in(h, "api-ingesta-propia@ejemplo.es")
        document_id = upload_one(h)
        process(h, tenant_id, document_id)
        switch_to(h, "api-ingesta-ajena@ejemplo.es")
        token = h.csrf_token()
        responses = [
            h.client.request(method, path, json=body, headers={CSRF_HEADER: token})
            for method, path, body in (
                ("GET", f"/api/documents/{document_id}", None),
                ("GET", f"/api/documents/{document_id}/file", None),
                ("GET", f"/api/documents/{document_id}/customer-candidates", None),
                ("POST", f"/api/documents/{document_id}/approve", {}),
                ("POST", f"/api/documents/{document_id}/exclude", None),
            )
        ]
        listed = h.client.get("/api/documents").json()["items"]

    assert [r.status_code for r in responses] == [404] * len(responses)
    assert {r.json()["type"] for r in responses} == {NOT_FOUND}
    assert listed == []
    status = _owner_scalar(
        database, "SELECT status FROM source_documents WHERE id = :d", d=UUID(document_id)
    )
    assert status == "ready"


def _next_event(lines):
    block: dict[str, str] = {}
    for line in lines:
        if line.startswith(":"):
            continue
        if line == "":
            if "event" in block:
                return block["event"], json.loads(block["data"])
            block = {}
            continue
        name, _, value = line.partition(": ")
        block[name] = value
    return None


@pytest.mark.req("RF-IN-01")
@pytest.mark.req("RN-10")
def test_el_progreso_llega_por_sse_desde_el_notify_de_postgresql(database):
    feed_engine = database.engine(APP_ROLE)
    feed = PostgresDocumentChangeFeed(feed_engine)
    with _app_harness(database, document_changes=feed, on_shutdown=feed.aclose) as h:
        other_tenant = log_in(h, "api-ingesta-sse-otra@ejemplo.es")
        foreign_id = upload_one(h)
        tenant_id = switch_to(h, "api-ingesta-sse@ejemplo.es")
        document_id = upload_one(h, "Factura Construcciones Ruiz.pdf")
        with h.client.stream("GET", "/api/documents/events") as response:
            lines = response.iter_lines()
            ready = _next_event(lines)
            # Primero cambia un documento de otra cuenta; después, el propio.
            process(h, other_tenant, foreign_id)
            process(h, tenant_id, document_id)
            # Leído y extraído son dos cambios; pueden llegar juntos en un solo evento.
            events = []
            while not any(
                name == "document" and data["id"] == document_id and data["status"] == "ready"
                for name, data in events
            ):
                event = _next_event(lines)
                assert event is not None
                events.append(event)
    asyncio.run(feed_engine.dispose())

    assert ready == ("ready", {})
    own = [data for name, data in events if name == "document"]
    assert {data["id"] for data in own} == {document_id}
    assert own[-1]["status"] == "ready"
    assert foreign_id not in json.dumps(events)
    assert "Ruiz" not in json.dumps(events)
