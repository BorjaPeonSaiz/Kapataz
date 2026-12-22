"""El PDF de una factura y el libro exportado por la API (RF-FA-07, RF-FA-09, ``docs/08`` §11)."""

import csv
import io
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pdfplumber
import pytest

from kapataz.infrastructure.pdf.reportlab_renderer import DEMO_MARK, UNNUMBERED
from tests.book_support import sheet_rows
from tests.demo_support import enter_demo
from tests.documents_api_support import log_in, switch_to
from tests.invoices_api_support import (
    LINE,
    accepted_quote,
    assert_problem,
    issue,
    new_customer,
    ok,
    ready_draft,
    save_issuer,
)
from tests.support import Harness, harness

pytestmark = pytest.mark.req("RF-FA-07")

EMAIL = "ana@example.com"
EXPORT = "/api/invoices/export"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@contextmanager
def _demo() -> Iterator[Harness]:
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        save_issuer(h)
        yield h


def _pdf(h: Harness, invoice: dict[str, Any], kind: str = "invoices") -> Any:
    return h.client.get(f"/api/{kind}/{invoice['id']}/pdf")


def _text(response: Any) -> str:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    with pdfplumber.open(io.BytesIO(response.content)) as pdf:
        return "\n".join(page.extract_text() for page in pdf.pages)


def _change_everything(h: Harness, customer_id: str) -> None:
    """Cambia el nombre de los dos: «Mis datos» y el cliente."""
    issuer = ok(h.client.get("/api/professional"))
    body = {
        key: issuer[key]
        for key in (
            "trade_name",
            "tax_id",
            "address",
            "phone",
            "email",
            "payment_days",
            "invoice_series",
            "lock_version",
        )
    }
    iban = "ES91 2100 0418 4502 0005 1332"
    ok(h.put("/api/professional", {**body, "name": "Otro nombre", "iban": iban}))
    customer = ok(h.client.get(f"/api/customers/{customer_id}"))
    changed = {
        "name": "Otra clienta",
        "tax_id": customer["tax_id"],
        "address": "Calle Nueva 9, 28002 Madrid",
        "lock_version": customer["lock_version"],
    }
    ok(h.put(f"/api/customers/{customer_id}", changed))


# ---------------------------------------------------------------------- PDF


def test_el_borrador_se_ve_pero_no_se_descarga():
    with _demo() as h:
        draft = ready_draft(h)
        response = _pdf(h, draft)
        after = ok(h.client.get(f"/api/invoices/{draft['id']}"))
    text = _text(response)
    assert UNNUMBERED in text
    assert "F-2026" not in text
    assert DEMO_MARK in text
    disposition = response.headers["content-disposition"]
    assert disposition == 'inline; filename="borrador-factura.pdf"'
    assert after["lock_version"] == draft["lock_version"], "verlo no cambia nada"


@pytest.mark.req("RN-F-02")
def test_el_de_una_emitida_es_igual_tras_cambiar_mis_datos_y_el_cliente():
    with _demo() as h:
        customer_id = new_customer(h)
        invoice = issue(h, ready_draft(h, customer_id)["id"])
        response = _pdf(h, invoice)
        before = _text(response)
        _change_everything(h, customer_id)
        after = _text(_pdf(h, invoice))
    assert before == after
    assert "Cliente Ejemplo" in before
    disposition = response.headers["content-disposition"]
    assert disposition == f'attachment; filename="{invoice["number"]}.pdf"'


@pytest.mark.req("RF-PR-06")
def test_el_de_un_presupuesto_enviado_tambien_y_el_de_uno_nuevo_lleva_lo_de_hoy():
    with _demo() as h:
        customer_id = new_customer(h)
        sent = accepted_quote(h, customer=customer_id)
        before = _text(_pdf(h, sent, "quotes"))
        _change_everything(h, customer_id)
        after = _text(_pdf(h, sent, "quotes"))
        other = _text(_pdf(h, accepted_quote(h, customer=customer_id), "quotes"))
    assert before == after
    assert "Otro nombre" not in before
    assert "Otro nombre" in other
    assert "Otra clienta" in other


@pytest.mark.req("RN-10")
def test_la_de_otra_cuenta_no_existe():
    with _demo() as h:
        draft = ready_draft(h)
        assert_problem(_pdf(h, {"id": uuid4()}), 404, "factura-no-encontrada")
        switch_to(h, "otra@example.com")
        assert_problem(_pdf(h, draft), 404, "factura-no-encontrada")


# -------------------------------------------------------------------- libro


def _issued(h: Harness, customer_id: str, quantity: str = "10") -> dict[str, Any]:
    h.clock.advance(timedelta(minutes=1))
    return issue(h, ready_draft(h, customer_id, lines=[{**LINE, "quantity": quantity}])["id"])


@pytest.mark.req("RF-FA-09")
def test_el_libro_en_los_dos_formatos_y_lo_que_se_ensena_antes():
    with _demo() as h:
        customer_id = new_customer(h, name='=HYPERLINK("http://x.example")')
        invoice = _issued(h, customer_id)
        _issued(h, customer_id, "2")
        ready_draft(h, customer_id)
        summary = ok(h.client.get(f"{EXPORT}/summary"))
        as_excel = h.client.get(EXPORT)
        as_csv = h.client.get(EXPORT, params={"format": "csv"})

    assert summary == {
        "start": "2026-10-01",
        "end": "2026-12-31",
        "count": 2,
        "base": "1200.00",
        "tax": "252.00",
        "total": "1452.00",
        "demo": True,
    }
    assert as_excel.headers["content-type"] == XLSX
    assert as_excel.headers["cache-control"] == "private, no-store"
    assert as_excel.headers["x-content-type-options"] == "nosniff"
    name = "facturas-2026-T4-DEMOSTRACION"
    assert as_excel.headers["content-disposition"] == f'attachment; filename="{name}.xlsx"'
    demo, _titles, first, _second, totals = sheet_rows(as_excel.content)
    assert "demostración" in demo["A"]
    assert first["A"] == f"'{invoice['number']}"
    assert totals["N"] == "1452.00"

    assert as_csv.headers["content-type"].startswith("text/csv")
    assert as_csv.headers["content-disposition"] == f'attachment; filename="{name}.csv"'
    rows = list(csv.reader(io.StringIO(as_csv.content.decode("utf-8-sig")), delimiter=";"))
    assert len(rows) == 3
    assert rows[1][5] == '\'=HYPERLINK("http://x.example")'


@pytest.mark.req("RF-FA-09")
@pytest.mark.parametrize("path", [EXPORT, f"{EXPORT}/summary"])
def test_un_periodo_a_medias_o_al_reves_lo_dice(path):
    with harness() as h:
        log_in(h, EMAIL)
        half = h.client.get(path, params={"start": "2026-01-01"})
        backwards = h.client.get(path, params={"start": "2026-02-01", "end": "2026-01-01"})
        empty = h.client.get(path, params={"start": "2025-01-01", "end": "2025-12-31"})
    assert_problem(half, 422, "periodo-no-valido")
    assert_problem(backwards, 422, "periodo-no-valido")
    assert empty.status_code == 200


@pytest.mark.req("RN-10", "RF-FA-09")
def test_el_libro_de_otra_cuenta_esta_vacio():
    with _demo() as h:
        _issued(h, new_customer(h))
        switch_to(h, "otra@example.com")
        assert ok(h.client.get(f"{EXPORT}/summary"))["count"] == 0


@pytest.mark.req("RN-12")
def test_sin_suscripcion_se_ve_el_pdf_y_se_exporta():
    with harness() as h:
        account_id = log_in(h, EMAIL)
        save_issuer(h)
        draft = ready_draft(h)
        h.subscriptions.deactivate(account_id)
        assert _pdf(h, draft).status_code == 200
        assert h.client.get(EXPORT).status_code == 200
        assert h.client.get(f"{EXPORT}/summary").status_code == 200


def test_sin_sesion_no_hay_ni_pdf_ni_libro():
    with harness() as h:
        for path in (f"/api/invoices/{uuid4()}/pdf", EXPORT, f"{EXPORT}/summary"):
            assert h.client.get(path).status_code == 401
