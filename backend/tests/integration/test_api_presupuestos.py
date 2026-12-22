"""/api/quotes contra PostgreSQL real con el rol de la app (RF-PR-01 a RF-PR-08, RN-10).

Lo mismo que ``tests/e2e_api/test_quotes_api.py``, pero con RLS, los triggers
de la versión enviada (``KZQ02``) y el registro de eventos de verdad: los casos
de uso, los repositorios y la API juntos, sin el doble en memoria.
"""

import io
from typing import Any
from uuid import UUID

import pdfplumber
import pytest

from kapataz.infrastructure.persistence.database import SqlDatabaseProbe
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.documents_api_support import log_in, switch_to
from tests.integration.conftest import APP_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.invoices_api_support import save_issuer
from tests.support import Harness, harness


def _app_harness(database, **kwargs):
    engine = database.engine(APP_ROLE)
    return harness(
        uow_factory=SqlAlchemyUnitOfWorkFactory(engine),
        database_probe=SqlDatabaseProbe(engine),
        **kwargs,
    )


def _ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def _change(h: Harness, quote: dict[str, Any], verb: str) -> dict[str, Any]:
    path = f"/api/quotes/{quote['id']}/{verb}"
    changed: dict[str, Any] = _ok(h.post(path, {"lock_version": quote["lock_version"]}))
    return changed


def _draft(h: Harness) -> dict[str, Any]:
    customer = _ok(h.post("/api/customers", {"name": "Comunidad Río Ebro"}), 201)
    item = _ok(
        h.post(
            "/api/catalog-items",
            {"concept": "Alicatado", "unit": "m2", "reference_price": "35.00"},
        ),
        201,
    )
    line = {
        "description": "Alicatado de baño",
        "quantity": "12.5",
        "unit": "m2",
        "unit_price": "35.00",
        "catalog_item_id": item["id"],
    }
    created: dict[str, Any] = _ok(
        h.post(
            "/api/quotes",
            {
                "customer_id": customer["id"],
                "subject": "Reforma de baño",
                "recipient_type": "private",
                "dwelling_over_two_years": True,
                "lines": [line],
            },
        ),
        201,
    )
    return created


@pytest.mark.req("RF-PR-01")
@pytest.mark.req("RF-PR-04")
@pytest.mark.req("RF-PR-05")
@pytest.mark.req("RF-PR-06")
@pytest.mark.req("RN-06")
def test_crear_enviar_modificar_aceptar_y_duplicar(database):
    with _app_harness(database) as h:
        tenant_id = log_in(h, "api-presupuestos-flujo@example.com")
        save_issuer(h)
        draft = _draft(h)
        sent = _change(h, draft, "send")
        revised = _change(h, sent, "revise")
        [line] = revised["current_version"]["lines"]
        edited = _ok(
            h.put(
                f"/api/quotes/{draft['id']}/draft",
                {
                    "lock_version": revised["lock_version"],
                    "recipient_type": "private",
                    "dwelling_over_two_years": True,
                    "lines": [
                        {
                            "id": line["id"],
                            "description": line["description"],
                            "quantity": "12.5",
                            "unit": "m2",
                            "unit_price": "40.00",
                        }
                    ],
                },
            )
        )
        stale = h.post(f"/api/quotes/{draft['id']}/send", {"lock_version": revised["lock_version"]})
        sent_again = _change(h, edited, "send")
        accepted = _change(h, sent_again, "accept")
        first = _ok(h.client.get(f"/api/quotes/{draft['id']}/versions/1"))
        pdf = h.client.get(f"/api/quotes/{draft['id']}/pdf")
        copy = _ok(h.post(f"/api/quotes/{draft['id']}/duplicate", {}), 201)
        listed = _ok(h.client.get("/api/quotes", params={"q": "rio ebro"}))
        reread = _ok(h.client.get(f"/api/quotes/{draft['id']}"))

    # El origen del precio, el número y los importes salen de la base de datos.
    assert draft["number"] == "P-2026-0001"
    assert draft["current_version"]["lines"][0]["price_source"]["kind"] == "catalog"
    # 12,5 m2 a 35,00 y a 40,00, con el 10 % de la vivienda.
    assert sent["current_version"]["totals"]["base"] == "437.50"
    assert sent["current_version"]["totals"]["total"] == "481.25"
    assert accepted["current_version"]["totals"]["total"] == "550.00"
    [repriced] = accepted["current_version"]["lines"]
    assert repriced["price_source"]["kind"] == "manual"
    assert repriced["replaced_proposal"]["unit_price"] == "35.00"

    assert stale.status_code == 409
    assert stale.json()["type"] == "/problemas/presupuesto-modificado"
    assert (accepted["status"], reread) == ("accepted", accepted)
    # La versión 1 no ha cambiado: sustituida, con su precio.
    assert first["state"] == "superseded"
    assert first["totals"]["total"] == "481.25"

    assert pdf.headers["content-type"] == "application/pdf"
    with pdfplumber.open(io.BytesIO(pdf.content)) as document:
        text = "\n".join(page.extract_text() for page in document.pages)
    assert "P-2026-0001" in text
    assert "550,00" in text

    assert (copy["number"], copy["status"]) == ("P-2026-0002", "draft")
    assert {item["number"] for item in listed["items"]} == {"P-2026-0001", "P-2026-0002"}
    assert (listed["counts"]["accepted"], listed["counts"]["draft"]) == (1, 1)

    events = run_sql(
        database,
        APP_ROLE,
        "SELECT event_type FROM audit_events WHERE subject_id = :id",
        {"id": UUID(draft["id"])},
        tenant_id=tenant_id,
    )
    assert sorted(row[0] for row in events) == [
        "quote_accepted",
        "quote_created",
        "quote_sent",
        "quote_sent",
        "quote_version_created",
    ]


@pytest.mark.req("RN-10")
@pytest.mark.req("RNF-13")
@pytest.mark.owasp("A01")
def test_otra_cuenta_no_ve_ni_cambia_el_presupuesto_ni_el_catalogo_ni_el_cliente(database):
    owner = "api-presupuestos-ana@example.com"
    with _app_harness(database) as h:
        log_in(h, owner)
        quote = _draft(h)
        path = f"/api/quotes/{quote['id']}"
        [line] = quote["current_version"]["lines"]
        item_path = (
            f"/api/catalog-items/{_ok(h.client.get('/api/catalog-items'))['items'][0]['id']}"
        )

        switch_to(h, "api-presupuestos-luis@example.com")
        lock = {"lock_version": quote["lock_version"]}
        quote_responses = [
            h.client.get(path),
            h.client.get(f"{path}/pdf"),
            h.client.get(f"{path}/send-summary"),
            h.put(f"{path}/draft", {**lock, "lines": []}),
            *(
                h.post(f"{path}/{verb}", lock)
                for verb in ("send", "revise", "accept", "reject", "discard-version")
            ),
            h.post(f"{path}/duplicate", {}),
        ]
        version = h.client.get(f"{path}/versions/1")
        item_responses = [
            h.put(item_path, {"concept": "Robado", "unit": "m2", "reference_price": "1.00"}),
            h.post(f"{item_path}/archive"),
            h.post(f"{item_path}/restore"),
        ]
        foreign_customer = h.post("/api/quotes", {"customer_id": quote["customer"]["id"]})
        listings = [
            _ok(h.client.get("/api/quotes"))["items"],
            _ok(h.client.get("/api/catalog-items"))["items"],
            _ok(h.client.get("/api/customers", params={"q": "ebro"}))["items"],
        ]
        # Su numeración empieza en 1: la de la otra cuenta no cuenta.
        own = _draft(h)

        assert h.post("/api/auth/logout").status_code == 204
        assert h.log_in(owner).status_code == 204
        untouched = _ok(h.client.get(path))

    assert {(r.status_code, r.json()["type"]) for r in quote_responses} == {
        (404, "/problemas/presupuesto-no-encontrado")
    }
    assert (version.status_code, version.json()["type"]) == (
        404,
        "/problemas/version-no-encontrada",
    )
    assert {(r.status_code, r.json()["type"]) for r in item_responses} == {
        (404, "/problemas/concepto-no-encontrado")
    }
    assert foreign_customer.status_code == 422
    assert foreign_customer.json()["type"] == "/problemas/cliente-no-encontrado"
    assert listings == [[], [], []]
    assert own["number"] == "P-2026-0001"
    assert untouched == quote
    assert untouched["current_version"]["lines"] == [line]
