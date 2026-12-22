"""Facturar un presupuesto por fases, por la API (RF-FA-10 a RF-FA-12, RF-FA-15, ADR-033).

Son los escenarios de ADR-033 que no dependen de cobros ni de rectificativas.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from tests.demo_support import enter_demo
from tests.documents_api_support import log_in, switch_to
from tests.invoices_api_support import (
    BLIND_CONFIRMATION,
    LINE,
    accepted_quote,
    assert_problem,
    confirmation,
    draft_body,
    issue,
    ok,
    save_issuer,
)
from tests.support import Harness, harness

pytestmark = pytest.mark.req("RF-FA-10")

EMAIL = "ana@example.com"


def _works(quantity: str, **changes: Any) -> dict[str, Any]:
    """Obra a 100,00 € la unidad: la cantidad son cientos de euros de base."""
    return {**LINE, "quantity": quantity, **changes}


WASHER = _works("6", description="Lavadora", outside_works=True)


@contextmanager
def _demo() -> Iterator[Harness]:
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        save_issuer(h)
        yield h


def _prepare(h: Harness, quote: dict[str, Any], phase: str, **body: Any) -> list[dict[str, Any]]:
    response = h.post(f"/api/quotes/{quote['id']}/invoices", {"phase": phase, **body})
    items: list[dict[str, Any]] = ok(response, 201)["items"]
    return items


def _advance(h: Harness, quote: dict[str, Any], gross: str) -> dict[str, Any]:
    [draft] = _prepare(h, quote, "advance", gross_amount=gross)
    return issue(h, draft["id"])


def _progress(h: Harness, quote: dict[str, Any], quantity: str) -> dict[str, Any]:
    done = [{"quote_line_id": _line_id(h, quote), "quantity": quantity}]
    return _prepare(h, quote, "progress", lines=done)[0]


def _billing(h: Harness, quote: dict[str, Any]) -> dict[str, Any]:
    return ok(h.client.get(f"/api/quotes/{quote['id']}/billing"))


def _line_id(h: Harness, quote: dict[str, Any]) -> str:
    line_id: str = _billing(h, quote)["lines"][0]["quote_line_id"]
    return line_id


def _realized(invoice: dict[str, Any]) -> list[dict[str, Any]]:
    """Las líneas que devuelve la pantalla: sin las restas, que pone el servidor."""
    keys = ("description", "quantity", "unit", "unit_price", "is_material", "quote_line_id")
    return [
        {key: line[key] for key in keys}
        for line in invoice["lines"]
        if line["origin"] != "prior_invoice"
    ]


def _edit(h: Harness, invoice: dict[str, Any], **changes: Any) -> Any:
    body = draft_body(
        invoice,
        lines=_realized(invoice),
        recipient_type=invoice["recipient_type"],
        dwelling_over_two_years=invoice["dwelling_over_two_years"],
        gross_amount=invoice["gross_amount"],
    )
    return h.put(f"/api/invoices/{invoice['id']}/draft", {**body, **changes})


def _with_quantity(invoice: dict[str, Any], quantity: str) -> list[dict[str, Any]]:
    [line] = _realized(invoice)
    return [{**line, "quantity": quantity}]


def _status(h: Harness, quote: dict[str, Any]) -> str:
    status: str = ok(h.client.get(f"/api/quotes/{quote['id']}"))["status"]
    return status


@pytest.mark.req("RN-F-12")
@pytest.mark.req("RF-PR-04")
def test_por_fases_sin_cambios_la_suma_es_la_del_presupuesto():
    with _demo() as h:
        quote = accepted_quote(h, _works("100"), recipient="business")
        advance = _advance(h, quote, "3630.00")
        progress = issue(h, _progress(h, quote, "40")["id"])
        halfway = _billing(h, quote)
        [draft] = _prepare(h, quote, "final")
        final = issue(h, draft["id"])
        done = _billing(h, quote)

    assert advance["lines"][0]["description"] == "Anticipo de Reforma de cocina"
    bases = [invoice["totals"]["base"] for invoice in (advance, progress, final)]
    assert bases == ["3000.00", "4000.00", "3000.00"]
    assert (halfway["status"], halfway["invoiced"], halfway["pending"]) == (
        "partially_invoiced",
        "7000.00",
        "3000.00",
    )
    assert halfway["lines"][0]["certified"] == "40"
    assert halfway["lines"][0]["remaining"] == "60"
    assert draft["final"] == {
        "outcome": "invoice",
        "service_base": "10000.00",
        "prior_base": "7000.00",
        "extra_vat": "0.00",
        "corrections": [],
        "removed_works": [],
    }
    # Cada resta cita su factura, con su número.
    deductions = [line for line in final["lines"] if line["origin"] == "prior_invoice"]
    assert [(x["prior_invoice_id"], x["amount"]) for x in deductions] == [
        (advance["id"], "-3000.00"),
        (progress["id"], "-4000.00"),
    ]
    assert all(
        invoice["number"] in line["description"]
        for invoice, line in zip((advance, progress), deductions, strict=True)
    )
    assert (done["status"], done["invoiced"], done["difference"]) == (
        "invoiced",
        "10000.00",
        "0.00",
    )


@pytest.mark.req("RN-F-12")
@pytest.mark.req("RN-03")
def test_el_anticipo_cuadra_al_centimo_con_lo_cobrado_y_se_corrige_por_ese_importe():
    with _demo() as h:
        quote = accepted_quote(h, _works("100"))
        [draft] = _prepare(h, quote, "advance", gross_amount="6000.00")
        line = {**_realized(draft)[0], "description": "Material de la cocina"}
        # El precio de la línea no manda: la base sale de lo cobrado.
        edited = ok(_edit(h, draft, gross_amount="1100.00", lines=[{**line, "unit_price": "1.00"}]))
        without = _edit(h, edited, gross_amount=None)
        two_lines = _edit(h, edited, lines=[line, line])
        zero = h.post(
            f"/api/quotes/{quote['id']}/invoices", {"phase": "advance", "gross_amount": "0.00"}
        )

    totals = draft["totals"]
    assert (totals["base"], totals["tax"], totals["total"]) == ("5454.55", "545.45", "6000.00")
    assert draft["gross_amount"] == "6000.00"
    assert (edited["totals"]["base"], edited["totals"]["total"]) == ("1000.00", "1100.00")
    assert edited["lines"][0]["description"] == "Material de la cocina"
    for refused in (without, two_lines, zero):
        assert_problem(refused, 422, "factura-no-valida")


@pytest.mark.req("RN-F-11")
@pytest.mark.req("RF-FA-12")
def test_un_trabajo_adicional_supera_lo_presupuestado_y_hay_que_confirmarlo():
    with _demo() as h:
        quote = accepted_quote(h, _works("60"), recipient="business")
        [draft] = _prepare(h, quote, "full")
        extra = {**LINE, "description": "Reformar los baños", "quantity": "30"}
        edited = ok(_edit(h, draft, lines=[*_realized(draft), extra]))
        path = f"/api/invoices/{draft['id']}"
        summary = ok(h.client.get(f"{path}/issue-summary"))
        refused = h.post(f"{path}/issue", confirmation(summary))
        other = h.post(f"{path}/issue", {**confirmation(summary), "accepted_excess": "2999.99"})
        before = ok(h.client.get(path))
        issued = issue(h, draft["id"], accepted_excess="3000.00")
        billing = _billing(h, quote)

    assert draft["pending_excess"] is None
    assert edited["pending_excess"] == {"pending": "6000.00", "excess": "3000.00"}
    assert edited["warnings"] == ["exceeds_pending"]
    assert [line["origin"] for line in edited["lines"]] == ["quote", "additional"]
    for response in (refused, other):
        problem = assert_problem(response, 409, "resumen-de-emision-desactualizado")
        assert problem["summary"]["pending_excess"] == edited["pending_excess"]
    assert before["status"] == "draft"
    assert (issued["number"], issued["totals"]["base"]) == ("F-2026-0001", "9000.00")
    assert (billing["status"], billing["difference"]) == ("invoiced", "3000.00")


@pytest.mark.req("RN-F-11")
def test_una_fase_superior_a_lo_pendiente_avisa_y_los_borradores_cuentan():
    with _demo() as h:
        quote = accepted_quote(h, _works("100"), recipient="business")
        _advance(h, quote, "8470.00")
        first = _progress(h, quote, "40")
        second = _progress(h, quote, "5")
        ok_delete = h.delete(f"/api/invoices/{first['id']}?lock_version={first['lock_version']}")
        alone = ok(h.client.get(f"/api/invoices/{second['id']}"))

    assert first["pending_excess"] == {"pending": "3000.00", "excess": "1000.00"}
    assert second["pending_excess"] == {"pending": "0.00", "excess": "500.00"}
    assert ok_delete.status_code == 204
    # Al borrar un borrador, su importe vuelve a estar pendiente.
    assert alone["pending_excess"] is None


@pytest.mark.req("RN-F-12")
def test_se_factura_menos_de_lo_presupuestado():
    with _demo() as h:
        quote = accepted_quote(h, _works("100"), recipient="business")
        _advance(h, quote, "8470.00")
        [draft] = _prepare(h, quote, "final")
        edited = ok(_edit(h, draft, lines=_with_quantity(draft, "90")))
        final = issue(h, draft["id"])
        billing = _billing(h, quote)

    assert edited["final"]["service_base"] == "9000.00"
    assert final["totals"]["base"] == "2000.00"
    assert (billing["status"], billing["difference"]) == ("invoiced", "-1000.00")


@pytest.mark.req("RN-F-12")
def test_si_se_ha_facturado_de_mas_no_sale_una_final_negativa_sino_una_rectificativa():
    with _demo() as h:
        quote = accepted_quote(h, _works("100"), recipient="business")
        _advance(h, quote, "3630.00")
        progress = issue(h, _progress(h, quote, "40")["id"])
        [draft] = _prepare(h, quote, "final")
        edited = ok(_edit(h, draft, lines=_with_quantity(draft, "60")))
        path = f"/api/invoices/{draft['id']}"
        summary = h.client.get(f"{path}/issue-summary")
        issued = h.post(
            f"{path}/issue",
            {**BLIND_CONFIRMATION, "number": "F-2026-0003", "issue_date": progress["issue_date"]},
        )
        closed = h.post(
            f"/api/quotes/{quote['id']}/close-billing",
            {"final_draft_id": draft["id"], "lock_version": edited["lock_version"]},
        )
        billing = _billing(h, quote)

    plan = edited["final"]
    assert plan["outcome"] == "overbilled"
    assert plan["corrections"] == [
        {
            "rate": "21",
            "base": "-1000.00",
            "tax": "-210.00",
            "invoices": [
                {"invoice_id": progress["id"], "number": progress["number"], "base": "-1000.00"}
            ],
        }
    ]
    [removed] = plan["removed_works"]
    assert (removed["quoted_base"], removed["realized_base"]) == ("10000.00", "6000.00")
    for response in (summary, issued, closed):
        assert assert_problem(response, 409, "fase-no-disponible")["reason"] == "overbilled"
    # El borrador en negativo no rebaja lo facturado.
    assert (billing["status"], billing["invoiced"]) == ("partially_invoiced", "7000.00")


@pytest.mark.req("RN-F-12")
@pytest.mark.req("RF-PR-04")
@pytest.mark.req("RF-FA-08")
def test_si_lo_hecho_es_justo_lo_facturado_se_da_la_obra_por_facturada_sin_emitir():
    with _demo() as h:
        quote = accepted_quote(h, _works("100"), recipient="business")
        _advance(h, quote, "8470.00")
        [draft] = _prepare(h, quote, "final")
        path = f"/api/quotes/{quote['id']}/close-billing"
        early = h.post(path, {"final_draft_id": draft["id"], "lock_version": 0})
        edited = ok(_edit(h, draft, lines=_with_quantity(draft, "70")))
        not_issued = h.client.get(f"/api/invoices/{draft['id']}/issue-summary")
        stale = h.post(path, {"final_draft_id": draft["id"], "lock_version": 0})
        body = {"final_draft_id": draft["id"], "lock_version": edited["lock_version"]}
        closed = ok(h.post(path, body))
        again = h.post(path, body)
        events = [event.event_type.value for event in h.memory_uow.state.audit_events.values()]

    assert assert_problem(early, 409, "fase-no-disponible")["reason"] == "still_to_invoice"
    assert edited["final"]["outcome"] == "settled"
    problem = assert_problem(not_issued, 409, "fase-no-disponible")
    assert problem["reason"] == "nothing_to_invoice"
    assert_problem(stale, 409, "factura-modificada")
    assert (closed["status"], closed["difference"]) == ("invoiced", "-3000.00")
    assert [invoice["phase"] for invoice in closed["invoices"]] == ["advance"]
    assert {phase["reason"] for phase in closed["phases"]} == {"quote_invoiced"}
    assert_problem(again, 404, "factura-no-encontrada")
    assert events[-2:] == ["invoice_draft_deleted", "quote_billing_closed"]


@pytest.mark.req("RN-F-13")
def test_si_el_material_pasa_del_40_al_final_avisa_del_iva_que_hay_que_ingresar():
    with _demo() as h:
        quote = accepted_quote(h, _works("50"))
        _advance(h, quote, "1100.00")
        [draft] = _prepare(h, quote, "final")
        material = {**LINE, "description": "Azulejo", "quantity": "40", "is_material": True}
        edited = ok(_edit(h, draft, lines=[*_realized(draft), material]))
        summary = ok(h.client.get(f"/api/invoices/{draft['id']}/issue-summary"))
        billing = _billing(h, quote)

    assert draft["totals"]["works_rate"] == "10"
    assert edited["totals"]["works_rate"] == "21"
    assert edited["warnings"] == ["material_over_limit", "extra_vat_due", "exceeds_pending"]
    assert edited["final"]["extra_vat"] == summary["extra_vat"] == billing["extra_vat"] == "110.00"


@pytest.mark.req("RN-F-13")
@pytest.mark.req("RF-PR-04")
def test_lo_que_solo_se_vende_espera_a_la_final_en_su_propia_factura():
    with _demo() as h:
        quote = accepted_quote(h, _works("80"), WASHER)
        before = _billing(h, quote)
        _advance(h, quote, "1100.00")
        waiting = _billing(h, quote)
        final, washer = _prepare(h, quote, "final")
        issue(h, final["id"])
        pending = _status(h, quote)
        issue(h, washer["id"])
        done = _status(h, quote)

    def separate(billing: dict[str, Any]) -> dict[str, bool]:
        return {phase["phase"]: phase["separate_outside"] for phase in billing["phases"]}

    assert separate(before) == {"full": True, "advance": False, "progress": False, "final": False}
    assert separate(waiting)["final"] is True
    assert [line["description"] for line in before["lines"]] == ["Mano de obra"]
    assert [invoice["phase"] for invoice in (final, washer)] == ["final", "full"]
    assert (washer["totals"]["base"], washer["totals"]["tax"]) == ("600.00", "126.00")
    # Cada borrador cuenta para el otro: juntos no superan lo pendiente.
    assert (final["pending_excess"], washer["pending_excess"]) == (None, None)
    assert (pending, done) == ("partially_invoiced", "invoiced")


@pytest.mark.req("RF-FA-15")
def test_la_garantia_se_retiene_en_la_final_y_no_en_una_certificacion():
    guarantee = {"rate_pct": "5", "due_date": "2027-12-16"}
    with _demo() as h:
        quote = accepted_quote(h, _works("110"), recipient="business")
        progress = _progress(h, quote, "10")
        refused = _edit(h, progress, guarantee=guarantee)
        issue(h, progress["id"])
        [draft] = _prepare(h, quote, "final")
        ok(_edit(h, draft, guarantee=guarantee))
        final = issue(h, draft["id"])

    assert_problem(refused, 422, "factura-no-valida")
    totals = final["totals"]
    assert (totals["base"], totals["total"]) == ("10000.00", "12100.00")
    assert (totals["guarantee"], totals["amount_due"]) == ("500.00", "11600.00")
    assert final["guarantee"] == guarantee


def test_cada_fase_dice_por_que_no_se_puede_preparar():
    def reasons(billing: dict[str, Any]) -> dict[str, str | None]:
        return {phase["phase"]: phase["reason"] for phase in billing["phases"]}

    with _demo() as h:
        quote = accepted_quote(h, _works("100"), recipient="business")
        path = f"/api/quotes/{quote['id']}/invoices"
        fresh = reasons(_billing(h, quote))
        progress = _progress(h, quote, "40")
        unissued = reasons(_billing(h, quote))
        refused = h.post(path, {"phase": "final"})
        issue(h, progress["id"])
        started = reasons(_billing(h, quote))
        _prepare(h, quote, "final")
        ending = reasons(_billing(h, quote))

    assert fresh == {"full": None, "advance": None, "progress": None, "final": "no_prior_phases"}
    assert unissued["final"] == "phase_not_issued"
    assert assert_problem(refused, 409, "fase-no-disponible")["reason"] == "phase_not_issued"
    assert started == {
        "full": "already_issued",
        "advance": None,
        "progress": None,
        "final": None,
    }
    assert set(ending.values()) == {"already_prepared"}


@pytest.mark.req("RN-F-13")
def test_una_certificacion_solo_lleva_lineas_de_la_obra_y_una_vez_cada_una():
    with _demo() as h:
        quote = accepted_quote(h, _works("80"), WASHER)
        path = f"/api/quotes/{quote['id']}/invoices"
        washer_id = ok(h.client.get(f"/api/quotes/{quote['id']}"))["current_version"]["lines"][1][
            "id"
        ]

        def certify(*ids: str, quantity: str = "1") -> Any:
            lines = [{"quote_line_id": line_id, "quantity": quantity} for line_id in ids]
            return h.post(path, {"phase": "progress", "lines": lines})

        own = _line_id(h, quote)
        sold = certify(washer_id)
        unknown = certify(quote["id"])
        twice = certify(own, own)
        zero = certify(own, quantity="0")
        progress = ok(certify(own), 201)["items"][0]
        added = _edit(h, progress, lines=[*_realized(progress), {**LINE, "outside_works": True}])

    for response in (sold, added):
        assert_problem(response, 422, "lineas-con-otro-iva")
    assert_problem(unknown, 422, "linea-no-encontrada")
    assert_problem(twice, 422, "datos-no-validos")
    assert_problem(zero, 422, "importe-no-valido")


@pytest.mark.req("RF-FA-12")
def test_la_final_parte_tambien_de_los_adicionales_ya_certificados():
    with _demo() as h:
        quote = accepted_quote(h, _works("100"), recipient="business")
        progress = _progress(h, quote, "120")
        extra = {**LINE, "description": "Otro enchufe", "quantity": "1"}
        edited = ok(_edit(h, progress, lines=[*_realized(progress), extra]))
        issue(h, progress["id"], accepted_excess=edited["pending_excess"]["excess"])
        [draft] = _prepare(h, quote, "final")

    # De lo certificado de más se parte de lo certificado, no de lo presupuestado.
    assert [(line["origin"], line["quantity"]) for line in draft["lines"][:2]] == [
        ("quote", "120"),
        ("additional", "1"),
    ]
    assert draft["final"]["outcome"] == "settled"


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_lo_facturado_de_un_presupuesto_de_otra_cuenta_no_existe():
    with harness() as h:
        log_in(h, EMAIL)
        save_issuer(h)
        quote = accepted_quote(h, _works("100"))
        [draft] = _prepare(h, quote, "full")
        switch_to(h, "eva@example.com")
        path = f"/api/quotes/{quote['id']}"
        read = h.client.get(f"{path}/billing")
        prepared = h.post(f"{path}/invoices", {"phase": "full"})
        closed = h.post(f"{path}/close-billing", {"final_draft_id": draft["id"], "lock_version": 0})

    assert_problem(read, 404, "presupuesto-no-encontrado")
    assert_problem(prepared, 404, "presupuesto-no-encontrado")
    assert_problem(closed, 404, "factura-no-encontrada")
