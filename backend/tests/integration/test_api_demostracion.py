"""Trabajar dentro de la demostración contra PostgreSQL, con el rol de la app (D1, ``docs/08`` §6).

Allí el usuario es de la cuenta padre. Antes de la migración 0021, las claves
foráneas de las conversaciones y de las propuestas exigían un usuario de la
misma cuenta y el chat habría fallado. Con RLS de verdad se ve también que nada
pasa de un espacio a otro.
"""

import asyncio
import json
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest

from kapataz.infrastructure.llm.fake_llm import FakeLlm, FakeReply, FakeToolCall
from kapataz.infrastructure.persistence.agent_store import PostgresAgentStore
from kapataz.infrastructure.persistence.database import SqlDatabaseProbe
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.demo_support import enter_demo
from tests.documents_api_support import log_in, switch_to, upload_one
from tests.documents_support import approve_numbered
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.quote_support import add_named_customer
from tests.support import START, harness, parse_sse

pytestmark = [pytest.mark.req("RF-CF-04"), pytest.mark.req("RN-10"), pytest.mark.req("RNF-13")]

CUSTOMER = "Comunidad Inventada"


def _app_harness(database, **kwargs):
    engine = database.engine(APP_ROLE)
    return harness(
        uow_factory=SqlAlchemyUnitOfWorkFactory(engine),
        database_probe=SqlDatabaseProbe(engine),
        agent_store=PostgresAgentStore(engine),
        **kwargs,
    )


def _ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def _proposing() -> FakeLlm:
    line = {"concepto": "Punto de luz", "cantidad": "3", "unidad": "ud"}
    return FakeLlm(
        script=[
            FakeReply(text="", tool_calls=(FakeToolCall("buscar_clientes", {"texto": CUSTOMER}),)),
            FakeReply(
                text="",
                tool_calls=(
                    FakeToolCall("proponer_presupuesto", {"cliente_id": "c1", "lineas": [line]}),
                ),
            ),
            FakeReply(text="Te dejo la propuesta para que la revises."),
        ]
    )


def _rows(database, sql: str, user_id: UUID) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in run_sql(database, OWNER_ROLE, sql, {"user": user_id})]


@pytest.mark.req("RN-04")
@pytest.mark.req("RF-CO-01")
@pytest.mark.req("RF-FA-08")
def test_un_turno_con_propuesta_se_confirma_dentro_de_la_demostracion(database):
    with _app_harness(database, llm=_proposing()) as h:
        account = log_in(h, "demo-chat@example.com")
        user_id = UUID(h.client.get("/api/auth/me").json()["user_id"])
        demo = enter_demo(h, account)
        _ok(h.post("/api/customers", {"name": CUSTOMER}), 201)
        item = {"concept": "Punto de luz", "unit": "ud", "reference_price": "45.00"}
        _ok(h.post("/api/catalog-items", item), 201)

        events = parse_sse(h.post("/api/chat", {"message": "tres puntos de luz"}).text)
        [proposal] = [json.loads(data) for name, data in events if name == "proposal"]
        confirmed = _ok(h.post(f"/api/pending-actions/{proposal['id']}/confirm"))
        inside = _ok(h.client.get("/api/quotes"))["items"]
        _ok(h.put("/api/auth/space", {"space": "own"}))
        h.space = "own"
        outside = _ok(h.client.get("/api/quotes"))["items"]
        foreign = h.client.get(f"/api/quotes/{confirmed['result']['id']}")
        repeated = h.post(f"/api/pending-actions/{proposal['id']}/confirm")

    assert [quote["id"] for quote in inside] == [confirmed["result"]["id"]]
    assert (outside, foreign.status_code, repeated.status_code) == ([], 404, 404)
    for table in ("conversations", "agent_runs", "pending_actions", "audit_events"):
        sql = f"SELECT DISTINCT tenant_id FROM public.{table} WHERE user_id = :user"
        assert _rows(database, sql, user_id) == [(demo,)], table


@pytest.mark.req("RF-IN-01")
@pytest.mark.req("RF-CF-01")
def test_los_documentos_y_mis_datos_de_cada_espacio_son_suyos(database):
    body = {
        "name": "Reformas de Mentira",
        "trade_name": None,
        "tax_id": "12345678Z",
        "address": None,
        "phone": None,
        "email": None,
        "iban": None,
        "payment_days": 15,
        "invoice_series": "FK",
        "lock_version": 0,
    }
    with _app_harness(database) as h:
        account = log_in(h, "demo-datos@example.com")
        enter_demo(h, account)
        document_id = upload_one(h)
        saved = _ok(h.put("/api/professional", body))
        stale = h.put("/api/professional", body)
        _ok(h.put("/api/auth/space", {"space": "own"}))
        h.space = "own"
        mine = _ok(h.client.get("/api/professional"))
        documents = _ok(h.client.get("/api/documents"))["items"]
        document = h.client.get(f"/api/documents/{document_id}")

    assert (saved["next_number"][:3], saved["lock_version"]) == ("FK-", 1)
    assert stale.json()["type"] == "/problemas/datos-modificados"
    assert (mine["name"], mine["invoice_series"]) == (None, "F")
    assert (documents, document.status_code) == ([], 404)


@pytest.mark.req("RF-AC-01")
def test_el_espacio_se_guarda_en_la_sesion_y_otra_sesion_no_cambia(database):
    with _app_harness(database) as h:
        account = log_in(h, "demo-sesiones@example.com")
        user_id = UUID(h.client.get("/api/auth/me").json()["user_id"])
        demo = enter_demo(h, account)
        assert h.client.get("/api/auth/me").json()["tenant_id"] == str(demo)
        assert h.log_in("demo-sesiones@example.com").status_code == 204
        assert h.client.get("/api/auth/me").json()["tenant_id"] == str(account)

    sql = "SELECT in_demo FROM public.sessions WHERE user_id = :user ORDER BY created_at, in_demo"
    assert sorted(_rows(database, sql, user_id)) == [(False,), (True,)]


@pytest.mark.req("RN-F-01")
@pytest.mark.req("RF-CF-01")
def test_los_numeros_importados_de_este_anio_avisan_del_choque(database):
    """D4 con la consulta de verdad: solo cuentan los de este año y los de la cuenta."""
    with _app_harness(database) as h:
        # El documento de prueba es de 2025: se empieza a trabajar ese año.
        h.clock.advance(timedelta(days=-365))
        account = log_in(h, "demo-series@example.com")
        customer = asyncio.run(add_named_customer(h.uow_factory, account, "Ana Gil"))
        _, historical = asyncio.run(approve_numbered(h.uow_factory, account, customer, "F 2026/12"))
        this_year = _ok(h.client.get("/api/professional"))
        h.clock.advance(timedelta(days=365))
        assert h.log_in("demo-series@example.com").status_code == 204
        next_year = _ok(h.client.get("/api/professional"))
        switch_to(h, "demo-series-otra@example.com")
        other = _ok(h.client.get("/api/professional"))

    assert historical.issue_date.year == START.year - 1
    assert this_year["series_clash"] == {"example": "F 2026/12", "proposed_series": "FK"}
    assert next_year["series_clash"] is None
    assert other["series_clash"] is None
