"""Borradores y emisión de facturas por la API (RF-FA-01 a RF-FA-03, ``docs/08`` §8 y §9).

Se emite dentro de la demostración: en una cuenta normal está cerrado mientras
queden pendientes legales (RN-13, ADR-012).
"""

from uuid import uuid4

import pytest

from tests.demo_support import enter_demo
from tests.documents_api_support import log_in, switch_to
from tests.invoices_api_support import (
    LINE,
    accepted_quote,
    assert_problem,
    confirmation,
    draft_body,
    new_customer,
    ok,
    ready_draft,
    save_issuer,
)
from tests.support import harness

pytestmark = pytest.mark.req("RF-FA-01")

EMAIL = "ana@example.com"


@pytest.mark.req("RF-FA-02")
@pytest.mark.req("RN-01")
def test_de_la_descripcion_a_la_factura_emitida():
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        save_issuer(h)
        draft = ready_draft(h, withholding_pct="15")
        path = f"/api/invoices/{draft['id']}"
        summary = ok(h.client.get(f"{path}/issue-summary"))
        issued = ok(h.post(f"{path}/issue", confirmation(summary)))
        read = ok(h.client.get(path))
        twice = h.post(f"{path}/issue", confirmation(summary))
        edited = h.put(f"{path}/draft", draft_body(issued))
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
        assert_problem(response, 409, "factura-emitida-inmutable")


@pytest.mark.req("RN-13")
def test_en_la_cuenta_normal_se_prepara_pero_no_se_emite():
    with harness() as h:
        log_in(h, EMAIL)
        save_issuer(h)
        draft = ready_draft(h)
        path = f"/api/invoices/{draft['id']}"
        summary = ok(h.client.get(f"{path}/issue-summary"))
        refused = h.post(f"{path}/issue", confirmation(summary))
        after = ok(h.client.get(path))

    assert_problem(refused, 403, "emision-solo-en-demostracion")
    assert summary["demo"] is False
    assert after == draft


@pytest.mark.req("RN-F-06")
def test_si_falta_algo_el_problema_lo_dice_con_los_mismos_codigos_que_el_resumen():
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        created = ok(
            h.post("/api/invoices", {"customer_id": new_customer(h, tax_id=None, address=None)}),
            201,
        )
        path = f"/api/invoices/{created['id']}"
        summary = ok(h.client.get(f"{path}/issue-summary"))
        refused = h.post(f"{path}/issue", confirmation(summary))

    problem = assert_problem(refused, 422, "faltan-datos-obligatorios")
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
        save_issuer(h)
        first = ready_draft(h)
        second = ready_draft(h, first["customer"]["id"])
        seen = ok(h.client.get(f"/api/invoices/{second['id']}/issue-summary"))
        other = ok(h.client.get(f"/api/invoices/{first['id']}/issue-summary"))
        ok(h.post(f"/api/invoices/{first['id']}/issue", confirmation(other)))
        outdated = h.post(f"/api/invoices/{second['id']}/issue", confirmation(seen))
        problem = assert_problem(outdated, 409, "resumen-de-emision-desactualizado")
        issued = ok(h.post(f"/api/invoices/{second['id']}/issue", confirmation(problem["summary"])))

    assert seen["number"] == "F-2026-0001"
    assert problem["summary"]["number"] == issued["number"] == "F-2026-0002"


@pytest.mark.req("RN-F-01")
def test_con_una_serie_que_choca_con_las_importadas_no_se_emite():
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        save_issuer(h)
        draft = ready_draft(h)
        path = f"/api/invoices/{draft['id']}"
        h.memory_uow.billing_queries.printed_numbers = ("F-2026/12",)
        clashing = ok(h.client.get(f"{path}/issue-summary"))
        refused = h.post(f"{path}/issue", confirmation(clashing))
        save_issuer(h, series="FK", lock_version=1)
        summary = ok(h.client.get(f"{path}/issue-summary"))
        issued = ok(h.post(f"{path}/issue", confirmation(summary)))

    assert clashing["series_clash"] == {"example": "F-2026/12", "proposed_series": "FK"}
    assert_problem(refused, 409, "serie-no-disponible")
    assert summary["series_clash"] is None
    assert issued["number"] == "FK-2026-0001"


@pytest.mark.req("RF-PR-07")
@pytest.mark.req("RN-F-13")
def test_un_presupuesto_con_dos_tipos_de_iva_da_dos_borradores():
    washer = {**LINE, "description": "Lavadora", "quantity": "1", "outside_works": True}
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        save_issuer(h)
        quote = accepted_quote(h, LINE, washer)
        path = f"/api/quotes/{quote['id']}"
        works, outside = ok(h.post(f"{path}/invoices", {"phase": "full"}), 201)["items"]
        again = h.post(f"{path}/invoices", {"phase": "full"})
        statuses = []
        for draft in (works, outside):
            url = f"/api/invoices/{draft['id']}"
            summary = ok(h.client.get(f"{url}/issue-summary"))
            ok(h.post(f"{url}/issue", confirmation(summary)))
            statuses.append(ok(h.client.get(path))["status"])

    assert assert_problem(again, 409, "fase-no-disponible")["reason"] == "already_prepared"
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
        draft = ready_draft(h, reverse_charge=True)
        private = h.put(
            f"/api/invoices/{draft['id']}/draft",
            draft_body(
                draft, reverse_charge=True, recipient_type="private", dwelling_over_two_years=True
            ),
        )

    assert draft["reverse_charge"] is True
    assert draft["totals"]["breakdown"] == [{"rate": None, "base": "1000.00", "amount": "0.00"}]
    assert_problem(private, 422, "tipo-de-iva-no-valido")


def test_el_borrador_se_guarda_entero_y_se_borra():
    with harness() as h:
        log_in(h, EMAIL)
        draft = ready_draft(
            h,
            lines=[{**LINE, "description": "  Mano de obra ", "unit": " ", "discount_pct": "10"}],
            guarantee={"rate_pct": "5", "due_date": "2027-06-01"},
            description="   ",
        )
        path = f"/api/invoices/{draft['id']}"
        stale = h.put(f"{path}/draft", draft_body(draft, lock_version=0))
        incomplete = h.put(f"{path}/draft", {"lock_version": 1})
        mixed = h.put(
            f"{path}/draft",
            draft_body(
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
    assert_problem(stale, 409, "factura-modificada")
    assert_problem(incomplete, 422, "datos-no-validos")
    assert_problem(mixed, 422, "lineas-con-otro-iva")
    assert_problem(unversioned, 422, "datos-no-validos")
    assert deleted.status_code == 204
    assert_problem(gone, 404, "factura-no-encontrada")


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_las_facturas_de_otra_cuenta_no_existen():
    with harness() as h:
        log_in(h, "otra@example.com")
        foreign = ready_draft(h)
        foreign_quote = accepted_quote(h, customer=foreign["customer"]["id"])
        account = switch_to(h, EMAIL)
        mine = new_customer(h)
        path = f"/api/invoices/{foreign['id']}"
        confirmation = {"lock_version": 1, "number": "F-2026-0001", "issue_date": "2026-11-12"}
        missing = [
            h.client.get(path),
            h.client.get(f"{path}/issue-summary"),
            h.put(f"{path}/draft", draft_body(foreign, customer_id=mine)),
            h.delete(f"{path}?lock_version=1"),
            h.client.get(f"/api/invoices/{uuid4()}"),
        ]
        quoted = h.post(f"/api/quotes/{foreign_quote['id']}/invoices", {"phase": "full"})
        with_their_customer = h.post("/api/invoices", {"customer_id": foreign["customer"]["id"]})
        enter_demo(h, account)
        issued = h.post(f"{path}/issue", confirmation)

    for response in (*missing, issued):
        assert_problem(response, 404, "factura-no-encontrada")
    assert_problem(quoted, 404, "presupuesto-no-encontrado")
    assert_problem(with_their_customer, 422, "cliente-no-encontrado")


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
        assert_problem(response, 401, "no-autenticado")
    for response in without_csrf:
        assert_problem(response, 403, "csrf-no-valido")


@pytest.mark.req("RN-12")
def test_sin_suscripcion_se_lee_pero_no_se_escribe():
    with harness() as h:
        account = log_in(h, EMAIL)
        draft = ready_draft(h)
        path = f"/api/invoices/{draft['id']}"
        h.subscriptions.deactivate(account)
        read = [h.client.get(path), h.client.get(f"{path}/issue-summary")]
        writes = [
            h.post("/api/invoices", {"customer_id": draft["customer"]["id"]}),
            h.put(f"{path}/draft", draft_body(draft)),
            h.delete(f"{path}?lock_version=1"),
            h.post(
                f"{path}/issue",
                {"lock_version": 1, "number": "F-2026-0001", "issue_date": "2026-11-12"},
            ),
            h.post(f"/api/quotes/{uuid4()}/invoices", {"phase": "full"}),
        ]

    assert [response.status_code for response in read] == [200, 200]
    for response in writes:
        assert_problem(response, 403, "suscripcion-inactiva")
