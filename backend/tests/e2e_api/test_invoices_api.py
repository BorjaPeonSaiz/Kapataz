"""Borradores y emisión de facturas por la API (RF-FA-01 a RF-FA-03, ``docs/08`` §8 y §9).

Se emite dentro de la demostración: en una cuenta normal está cerrado mientras
queden pendientes legales (RN-13, ADR-012).
"""

from typing import Any
from uuid import uuid4

import pytest

from tests.demo_support import enter_demo
from tests.documents_api_support import log_in, switch_to
from tests.support import Harness, harness

pytestmark = pytest.mark.req("RF-FA-01")

EMAIL = "ana@example.com"
LINE = {"description": "Mano de obra", "quantity": "10", "unit": "h", "unit_price": "100.00"}


def _assert_problem(response: Any, status: int, slug: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    problem: dict[str, Any] = response.json()
    assert problem["type"] == f"/problemas/{slug}"
    return problem


def _ok(response: Any, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


def _save_issuer(h: Harness, *, series: str = "F", lock_version: int = 0) -> None:
    body = {
        "name": "Reformas Ejemplo",
        "trade_name": None,
        "tax_id": "12345678Z",
        "address": "Calle Mayor 1, 28001 Madrid",
        "phone": None,
        "email": None,
        "iban": None,
        "payment_days": 30,
        "invoice_series": series,
        "lock_version": lock_version,
    }
    _ok(h.put("/api/professional", body))


def _customer(h: Harness, **changes: Any) -> str:
    body = {
        "name": "Cliente Ejemplo",
        "tax_id": "B12345674",
        "address": "Avenida del Puerto 2, 46021 Valencia",
    }
    created: str = _ok(h.post("/api/customers", {**body, **changes}), 201)["id"]
    return created


def _draft_body(invoice: dict[str, Any], **changes: Any) -> dict[str, Any]:
    body = {
        "lock_version": invoice["lock_version"],
        "customer_id": invoice["customer"]["id"],
        "description": invoice["description"],
        "lines": [LINE],
        "recipient_type": "business",
        "dwelling_over_two_years": None,
        "reverse_charge": False,
        "withholding_pct": None,
        "guarantee": None,
        "operation_date": None,
        "due_date": None,
    }
    return {**body, **changes}


def _ready_draft(h: Harness, customer: str | None = None, **changes: Any) -> dict[str, Any]:
    customer = customer or _customer(h)
    created = _ok(
        h.post("/api/invoices", {"customer_id": customer, "description": "Reforma de baño"}), 201
    )
    return _ok(h.put(f"/api/invoices/{created['id']}/draft", _draft_body(created, **changes)))


def _confirmation(summary: dict[str, Any]) -> dict[str, Any]:
    return {key: summary[key] for key in ("lock_version", "number", "issue_date")}


def _accepted_quote(
    h: Harness, *lines: dict[str, Any], customer: str | None = None
) -> dict[str, Any]:
    quote = _ok(
        h.post(
            "/api/quotes",
            {
                "customer_id": customer or _customer(h),
                "subject": "Reforma de cocina",
                "recipient_type": "private",
                "dwelling_over_two_years": True,
                "lines": list(lines) or [LINE],
            },
        ),
        201,
    )
    for verb in ("send", "accept"):
        quote = _ok(
            h.post(f"/api/quotes/{quote['id']}/{verb}", {"lock_version": quote["lock_version"]})
        )
    return quote


@pytest.mark.req("RF-FA-02")
@pytest.mark.req("RN-01")
def test_de_la_descripcion_a_la_factura_emitida():
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        _save_issuer(h)
        draft = _ready_draft(h, withholding_pct="15")
        path = f"/api/invoices/{draft['id']}"
        summary = _ok(h.client.get(f"{path}/issue-summary"))
        issued = _ok(h.post(f"{path}/issue", _confirmation(summary)))
        read = _ok(h.client.get(path))
        twice = h.post(f"{path}/issue", _confirmation(summary))
        edited = h.put(f"{path}/draft", _draft_body(issued))
        deleted = h.delete(f"{path}?lock_version={issued['lock_version']}")

    assert (draft["status"], draft["number"], draft["missing"]) == ("draft", None, [])
    assert summary["number"] == "F-2026-0001"
    assert summary["demo"] is True
    assert (summary["missing"], summary["series_clash"]) == ([], None)
    assert summary["totals"] == {
        "base": "1000.00",
        "vat_status": "resolved",
        "vat_pending_reason": None,
        "works_rate": "21",
        "rate_reasons": ["recipient_not_eligible"],
        "breakdown": [{"rate": "21", "base": "1000.00", "amount": "210.00"}],
        "tax": "210.00",
        "total": "1210.00",
        "withholding": "150.00",
        "guarantee": "0.00",
        "amount_due": "1060.00",
    }
    assert (issued["status"], issued["number"]) == ("issued", "F-2026-0001")
    assert issued["issue_date"] == summary["issue_date"]
    assert issued["due_date"] == summary["due_date"]
    assert issued["issuer"] == summary["issuer"]
    assert issued["lines"][0]["unit"] == "h"
    assert read == issued
    for response in (twice, edited, deleted):
        _assert_problem(response, 409, "factura-emitida-inmutable")


@pytest.mark.req("RN-13")
def test_en_la_cuenta_normal_se_prepara_pero_no_se_emite():
    with harness() as h:
        log_in(h, EMAIL)
        _save_issuer(h)
        draft = _ready_draft(h)
        path = f"/api/invoices/{draft['id']}"
        summary = _ok(h.client.get(f"{path}/issue-summary"))
        refused = h.post(f"{path}/issue", _confirmation(summary))
        after = _ok(h.client.get(path))

    _assert_problem(refused, 403, "emision-solo-en-demostracion")
    assert summary["demo"] is False
    assert after == draft


@pytest.mark.req("RN-F-06")
def test_si_falta_algo_el_problema_lo_dice_con_los_mismos_codigos_que_el_resumen():
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        created = _ok(
            h.post("/api/invoices", {"customer_id": _customer(h, tax_id=None, address=None)}), 201
        )
        path = f"/api/invoices/{created['id']}"
        summary = _ok(h.client.get(f"{path}/issue-summary"))
        refused = h.post(f"{path}/issue", _confirmation(summary))

    problem = _assert_problem(refused, 422, "faltan-datos-obligatorios")
    assert problem["missing"] == summary["missing"] == created["missing"]
    assert set(problem["missing"]) == {
        "description",
        "lines",
        "recipient_type",
        "issuer_name",
        "issuer_tax_id",
        "issuer_address",
        "recipient_tax_id",
        "recipient_address",
    }
    assert (summary["issuer"], summary["recipient"]) == (None, None)
    # Con el IVA pendiente no se enseñan ni la cuota ni el total.
    totals = summary["totals"]
    assert (totals["vat_status"], totals["vat_pending_reason"]) == ("pending", "recipient")
    assert (totals["tax"], totals["total"], totals["breakdown"]) == (None, None, [])


@pytest.mark.req("RN-F-01")
def test_si_el_numero_ya_no_es_el_que_se_vio_responde_el_resumen_nuevo():
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        _save_issuer(h)
        first = _ready_draft(h)
        second = _ready_draft(h, first["customer"]["id"])
        seen = _ok(h.client.get(f"/api/invoices/{second['id']}/issue-summary"))
        other = _ok(h.client.get(f"/api/invoices/{first['id']}/issue-summary"))
        _ok(h.post(f"/api/invoices/{first['id']}/issue", _confirmation(other)))
        outdated = h.post(f"/api/invoices/{second['id']}/issue", _confirmation(seen))
        problem = _assert_problem(outdated, 409, "resumen-de-emision-desactualizado")
        issued = _ok(
            h.post(f"/api/invoices/{second['id']}/issue", _confirmation(problem["summary"]))
        )

    assert seen["number"] == "F-2026-0001"
    assert problem["summary"]["number"] == issued["number"] == "F-2026-0002"


@pytest.mark.req("RN-F-01")
def test_con_una_serie_que_choca_con_las_importadas_no_se_emite():
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        _save_issuer(h)
        draft = _ready_draft(h)
        path = f"/api/invoices/{draft['id']}"
        h.memory_uow.billing_queries.printed_numbers = ("F-2026/12",)
        clashing = _ok(h.client.get(f"{path}/issue-summary"))
        refused = h.post(f"{path}/issue", _confirmation(clashing))
        _save_issuer(h, series="FK", lock_version=1)
        summary = _ok(h.client.get(f"{path}/issue-summary"))
        issued = _ok(h.post(f"{path}/issue", _confirmation(summary)))

    assert clashing["series_clash"] == {"example": "F-2026/12", "proposed_series": "FK"}
    _assert_problem(refused, 409, "serie-no-disponible")
    assert summary["series_clash"] is None
    assert issued["number"] == "FK-2026-0001"


@pytest.mark.req("RF-PR-07")
@pytest.mark.req("RN-F-13")
def test_un_presupuesto_con_dos_tipos_de_iva_da_dos_borradores():
    washer = {**LINE, "description": "Lavadora", "quantity": "1", "outside_works": True}
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        _save_issuer(h)
        quote = _accepted_quote(h, LINE, washer)
        path = f"/api/quotes/{quote['id']}"
        works, outside = _ok(h.post(f"{path}/invoices", {"phase": "full"}), 201)["items"]
        again = h.post(f"{path}/invoices", {"phase": "full"})
        statuses = []
        for draft in (works, outside):
            url = f"/api/invoices/{draft['id']}"
            summary = _ok(h.client.get(f"{url}/issue-summary"))
            _ok(h.post(f"{url}/issue", _confirmation(summary)))
            statuses.append(_ok(h.client.get(path))["status"])

    assert _assert_problem(again, 409, "fase-no-disponible")["reason"] == "already_prepared"
    assert works["quote"] == {"id": quote["id"], "number": quote["number"]}
    assert (works["recipient_type"], works["dwelling_over_two_years"]) == ("private", True)
    assert works["warnings"] == ["bank_payment_required"]
    assert [row["rate"] for d in (works, outside) for row in d["totals"]["breakdown"]] == [
        "10",
        "21",
    ]
    assert works["lines"][0]["origin"] == "quote"
    assert statuses == ["partially_invoiced", "invoiced"]


@pytest.mark.req("RF-FA-05")
def test_con_inversion_del_sujeto_pasivo_no_hay_tipo_ni_cuota():
    with harness() as h:
        log_in(h, EMAIL)
        draft = _ready_draft(h, reverse_charge=True)
        private = h.put(
            f"/api/invoices/{draft['id']}/draft",
            _draft_body(
                draft, reverse_charge=True, recipient_type="private", dwelling_over_two_years=True
            ),
        )

    assert draft["reverse_charge"] is True
    assert draft["totals"]["breakdown"] == [{"rate": None, "base": "1000.00", "amount": "0.00"}]
    _assert_problem(private, 422, "tipo-de-iva-no-valido")


def test_el_borrador_se_guarda_entero_y_se_borra():
    with harness() as h:
        log_in(h, EMAIL)
        draft = _ready_draft(
            h,
            lines=[{**LINE, "description": "  Mano de obra ", "unit": " ", "discount_pct": "10"}],
            guarantee={"rate_pct": "5", "due_date": "2027-06-01"},
            description="   ",
        )
        path = f"/api/invoices/{draft['id']}"
        stale = h.put(f"{path}/draft", _draft_body(draft, lock_version=0))
        incomplete = h.put(f"{path}/draft", {"lock_version": 1})
        mixed = h.put(
            f"{path}/draft",
            _draft_body(
                draft,
                recipient_type="private",
                dwelling_over_two_years=True,
                lines=[LINE, {**LINE, "outside_works": True}],
            ),
        )
        unversioned = h.delete(path)
        deleted = h.delete(f"{path}?lock_version={draft['lock_version']}")
        gone = h.client.get(path)

    [line] = draft["lines"]
    assert (line["description"], line["unit"], line["amount"]) == ("Mano de obra", None, "900.00")
    assert draft["guarantee"] == {"rate_pct": "5", "due_date": "2027-06-01"}
    assert draft["totals"]["guarantee"] == "45.00"
    assert (draft["description"], draft["missing"][0]) == (None, "description")
    _assert_problem(stale, 409, "factura-modificada")
    _assert_problem(incomplete, 422, "datos-no-validos")
    _assert_problem(mixed, 422, "lineas-con-otro-iva")
    _assert_problem(unversioned, 422, "datos-no-validos")
    assert deleted.status_code == 204
    _assert_problem(gone, 404, "factura-no-encontrada")


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_las_facturas_de_otra_cuenta_no_existen():
    with harness() as h:
        log_in(h, "otra@example.com")
        foreign = _ready_draft(h)
        foreign_quote = _accepted_quote(h, customer=foreign["customer"]["id"])
        account = switch_to(h, EMAIL)
        mine = _customer(h)
        path = f"/api/invoices/{foreign['id']}"
        confirmation = {"lock_version": 1, "number": "F-2026-0001", "issue_date": "2026-11-12"}
        missing = [
            h.client.get(path),
            h.client.get(f"{path}/issue-summary"),
            h.put(f"{path}/draft", _draft_body(foreign, customer_id=mine)),
            h.delete(f"{path}?lock_version=1"),
            h.client.get(f"/api/invoices/{uuid4()}"),
        ]
        quoted = h.post(f"/api/quotes/{foreign_quote['id']}/invoices", {"phase": "full"})
        with_their_customer = h.post("/api/invoices", {"customer_id": foreign["customer"]["id"]})
        enter_demo(h, account)
        issued = h.post(f"{path}/issue", confirmation)

    for response in (*missing, issued):
        _assert_problem(response, 404, "factura-no-encontrada")
    _assert_problem(quoted, 404, "presupuesto-no-encontrado")
    _assert_problem(with_their_customer, 422, "cliente-no-encontrado")


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_todo_exige_sesion_y_las_escrituras_csrf():
    path = f"/api/invoices/{uuid4()}"
    with harness() as h:
        anonymous = [h.client.get(path), h.client.get(f"{path}/issue-summary")]
        log_in(h, EMAIL)
        without_csrf = [
            h.client.post("/api/invoices", json={}),
            h.client.put(f"{path}/draft", json={}),
            h.client.delete(f"{path}?lock_version=0"),
            h.client.post(f"{path}/issue", json={}),
            h.client.post(f"/api/quotes/{uuid4()}/invoices", json={}),
        ]

    for response in anonymous:
        _assert_problem(response, 401, "no-autenticado")
    for response in without_csrf:
        _assert_problem(response, 403, "csrf-no-valido")


@pytest.mark.req("RN-12")
def test_sin_suscripcion_se_lee_pero_no_se_escribe():
    with harness() as h:
        account = log_in(h, EMAIL)
        draft = _ready_draft(h)
        path = f"/api/invoices/{draft['id']}"
        h.subscriptions.deactivate(account)
        read = [h.client.get(path), h.client.get(f"{path}/issue-summary")]
        writes = [
            h.post("/api/invoices", {"customer_id": draft["customer"]["id"]}),
            h.put(f"{path}/draft", _draft_body(draft)),
            h.delete(f"{path}?lock_version=1"),
            h.post(
                f"{path}/issue",
                {"lock_version": 1, "number": "F-2026-0001", "issue_date": "2026-11-12"},
            ),
            h.post(f"/api/quotes/{uuid4()}/invoices", {"phase": "full"}),
        ]

    assert [response.status_code for response in read] == [200, 200]
    for response in writes:
        _assert_problem(response, 403, "suscripcion-inactiva")
