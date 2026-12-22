"""Cobros, devoluciones, vencidas y rectificativas por la API (ADR-037, ``docs/08`` §10).

Son los escenarios de ``docs/01`` sobre cobrar y corregir una factura emitida.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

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

pytestmark = pytest.mark.req("RF-FA-06")

EMAIL = "ana@example.com"
TODAY = "2026-11-12"
PRIVATE: dict[str, Any] = {"recipient_type": "private", "dwelling_over_two_years": True}


@contextmanager
def _demo() -> Iterator[Harness]:
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        save_issuer(h)
        yield h


def _draft(h: Harness, **changes: Any) -> dict[str, Any]:
    """Borrador listo para emitir, siempre del mismo cliente."""
    known = ok(h.client.get("/api/customers", params={"q": "Cliente Ejemplo"}))["items"]
    return ready_draft(h, known[0]["id"] if known else None, **changes)


def _issued(h: Harness, quantity: str = "10", **changes: Any) -> dict[str, Any]:
    """Factura emitida: ``quantity`` × 100,00 € de base, al 21 % si no se dice otra cosa."""
    h.clock.advance(timedelta(minutes=1))
    lines = changes.pop("lines", [{**LINE, "quantity": quantity}])
    return issue(h, _draft(h, lines=lines, **changes)["id"])


def _of_500(h: Harness) -> dict[str, Any]:
    # Base 413,22 € + 86,78 € de IVA.
    return _issued(h, lines=[{**LINE, "quantity": "1", "unit_price": "413.22"}])


def _move(h: Harness, invoice: dict[str, Any], amount: str, **changes: Any) -> Any:
    body = {"kind": "payment", "amount": amount, "paid_at": TODAY, "method": "transfer"}
    return h.post(f"/api/invoices/{invoice['id']}/payments", {**body, **changes})


def _void(h: Harness, invoice: dict[str, Any], payment_id: str) -> Any:
    return h.post(f"/api/invoices/{invoice['id']}/payments/{payment_id}/void")


def _correct(h: Harness, invoice: dict[str, Any], cause: str, **data: Any) -> Any:
    return h.post(f"/api/invoices/{invoice['id']}/corrections", {"cause": cause, **data})


def _line(quantity: str | None, price: str = "100.00", position: int = 1) -> dict[str, Any]:
    return {"position": position, "quantity": quantity, "unit_price": price}


def _get(h: Harness, invoice: dict[str, Any]) -> dict[str, Any]:
    return ok(h.client.get(f"/api/invoices/{invoice['id']}"))


def _balance(invoice: dict[str, Any]) -> dict[str, Any]:
    balance: dict[str, Any] = invoice["settlement"]["balance"]
    return balance


def _list(h: Harness, **params: Any) -> dict[str, Any]:
    return ok(h.client.get("/api/invoices", params=params))


def _options(h: Harness, invoice: dict[str, Any]) -> dict[str, Any]:
    return ok(h.client.get(f"/api/invoices/{invoice['id']}/corrections"))


# ------------------------------------------------------------ cobros y devoluciones


@pytest.mark.req("RN-F-10")
def test_cobro_superior_al_pendiente():
    with _demo() as h:
        invoice = _of_500(h)
        partial = ok(_move(h, invoice, "380.00"), 201)
        assert _balance(partial)["status"] == "partially_paid"
        assert _balance(partial)["pending"] == "120.00"

        problem = assert_problem(_move(h, invoice, "200.00"), 409, "cobro-superior-al-pendiente")
        assert problem["pending"] == "120.00"

        paid = ok(_move(h, invoice, "120.00", method="bizum"), 201)
        assert (_balance(paid)["status"], _balance(paid)["pending"]) == ("paid", "0.00")
        # Ya no se puede devolver nada: no se ha cobrado de más.
        refund = assert_problem(
            _move(h, invoice, "1.00", kind="refund"),
            409,
            "devolucion-superior-a-lo-cobrado-de-mas",
        )
        assert refund["refundable"] == "0.00"


@pytest.mark.req("RN-F-10")
def test_cobro_mal_apuntado():
    with _demo() as h:
        invoice = _of_500(h)
        [movement] = ok(_move(h, invoice, "380.00"), 201)["settlement"]["movements"]
        assert movement["voided_at"] is None

        voided = ok(_void(h, invoice, movement["id"]))

        assert _balance(voided)["pending"] == "500.00"
        [still] = voided["settlement"]["movements"]
        assert (still["id"], still["amount"]) == (movement["id"], "380.00")
        assert still["voided_at"].startswith(TODAY)
        assert_problem(_void(h, invoice, movement["id"]), 409, "movimiento-ya-anulado")
        assert_problem(_void(h, invoice, str(uuid4())), 404, "cobro-no-encontrado")


@pytest.mark.req("RN-F-10")
def test_un_cobro_no_vale_sin_importe_ni_con_fecha_futura():
    with _demo() as h:
        invoice = _of_500(h)
        for changes in ({"amount": "0.00"}, {"amount": "-5.00"}, {"paid_at": "2026-11-13"}):
            response = _move(h, invoice, changes.pop("amount", "10.00"), **changes)
            assert_problem(response, 422, "cobro-no-valido")
        draft = _draft(h)
        assert_problem(_move(h, draft, "10.00"), 409, "factura-sin-emitir")
        assert _balance(_get(h, invoice))["paid"] == "0.00"


@pytest.mark.req("RN-F-10")
@pytest.mark.req("RN-F-13")
def test_cobro_en_efectivo_de_una_obra_al_10():
    with _demo() as h:
        reduced = _issued(h, **PRIVATE)
        assert reduced["totals"]["total"] == "1100.00"
        assert reduced["settlement"]["warn_methods"] == ["cash", "bizum"]
        # Avisa, pero lo apunta.
        paid = ok(_move(h, reduced, "1100.00", method="cash"), 201)
        assert _balance(paid)["status"] == "paid"
        assert _issued(h)["settlement"]["warn_methods"] == []


@pytest.mark.req("RF-FA-04")
@pytest.mark.req("RN-F-10")
def test_factura_cobrada_que_se_rectifica_a_la_baja():
    with _demo() as h:
        invoice = _issued(h)
        payment = ok(_move(h, invoice, "1210.00"), 201)["settlement"]["movements"][0]
        draft = ok(_correct(h, invoice, "work_changed", lines=[_line("9")]), 201)
        # Antes de emitir ya se dice qué pasará con lo cobrado.
        summary = ok(h.client.get(f"/api/invoices/{draft['id']}/issue-summary"))
        assert summary["balance_after"]["refundable"] == "121.00"
        assert _balance(_get(h, invoice))["status"] == "paid"

        corrective = issue(h, draft["id"])

        assert corrective["number"].startswith("R-2026-")
        assert corrective["totals"]["total"] == "-121.00"
        for shown in (corrective, _get(h, invoice)):
            assert _balance(shown)["status"] == "refund_due"
            assert _balance(shown)["refundable"] == "121.00"
        too_much = _move(h, invoice, "121.01", kind="refund")
        problem = assert_problem(too_much, 409, "devolucion-superior-a-lo-cobrado-de-mas")
        assert problem["refundable"] == "121.00"
        # Se puede apuntar desde cualquiera de las dos.
        h.clock.advance(timedelta(minutes=1))
        done = ok(_move(h, corrective, "121.00", kind="refund"), 201)
        assert (_balance(done)["status"], _balance(done)["paid"]) == ("paid", "1089.00")
        assert [item["kind"] for item in done["settlement"]["movements"]] == ["payment", "refund"]
        # Sin ese cobro, se habría devuelto dinero que nunca entró.
        assert_problem(_void(h, invoice, payment["id"]), 409, "anulacion-no-permitida")


@pytest.mark.req("RF-FA-05")
@pytest.mark.req("RF-FA-14")
def test_la_garantia_se_cobra_mas_tarde():
    with _demo() as h:
        guarantee = {"rate_pct": "5", "due_date": "2027-11-12"}
        invoice = _issued(h, guarantee=guarantee)
        balance = _balance(invoice)
        assert (balance["pending"], balance["due_now"]) == ("1210.00", "1160.00")
        now_paid = _balance(ok(_move(h, invoice, "1160.00"), 201))
        assert (now_paid["pending"], now_paid["next_due"]) == ("50.00", "2027-11-12")
        options = {item["cause"]: item["reason"] for item in _options(h, invoice)["causes"]}
        assert options["wrong_data"] == options["wrong_vat"] == "guarantee"
        assert options["wrong_amount"] is None


# ------------------------------------------------------------ vencidas y reclamación


@pytest.mark.req("RF-FA-14")
def test_factura_vencida_sin_cobrar():
    with _demo() as h:
        invoice = _issued(h)
        assert invoice["due_date"] == "2026-12-12"
        claim = f"/api/invoices/{invoice['id']}/claim"
        assert_problem(h.client.get(claim), 409, "factura-no-vencida")
        assert ok(h.client.get("/api/invoices/overdue")) == {"count": 0, "amount": "0.00"}

        h.clock.advance(timedelta(days=35))
        assert h.log_in(EMAIL).status_code == 204
        h.space = None
        entered = h.client.put("/api/auth/space", json={"space": "demo"}, headers=h.write_headers())
        assert entered.status_code == 200
        h.space = "demo"

        assert ok(h.client.get("/api/invoices/overdue")) == {"count": 1, "amount": "1210.00"}
        assert _balance(_get(h, invoice))["days_overdue"] == 5
        message = ok(h.client.get(claim))
        assert (message["overdue"], message["due_date"]) == ("1210.00", "2026-12-12")
        assert message["has_iban"] is False
        for text in (invoice["number"], "1210,00 €", "12/12/2026"):
            assert text in message["text"]
        ok(_move(h, invoice, "1210.00"), 201)
        assert ok(h.client.get("/api/invoices/overdue"))["count"] == 0


# ------------------------------------------------------------ rectificativas


@pytest.mark.req("RF-FA-04")
@pytest.mark.req("RN-F-02")
@pytest.mark.req("RN-F-03")
def test_un_dato_mal_se_corrige_con_otra_factura_entera():
    with _demo() as h:
        invoice = _issued(h)
        ok(_move(h, invoice, "210.00"), 201)

        draft = ok(
            _correct(
                h,
                invoice,
                "wrong_data",
                description="Reforma de cocina",
                lines=[{"position": 1, "description": "Alicatado"}],
            ),
            201,
        )

        assert draft["kind"] == "corrective"
        assert draft["correction"]["type"] == "substitution"
        assert (draft["description"], draft["lines"][0]["description"]) == (
            "Reforma de cocina",
            "Alicatado",
        )
        # Solo hay un borrador a la vez, y se abre ese.
        assert _options(h, invoice)["draft_id"] == draft["id"]
        again = assert_problem(_correct(h, invoice, "not_due"), 409, "correccion-no-disponible")
        assert again["reason"] == "draft_exists"
        new = issue(h, draft["id"])
        assert new["correction"]["rectified"][0]["base"] == "1000.00"

        # La original no cambia; se cobra la nueva, con lo que ya se había pagado.
        before = _get(h, invoice)
        assert (before["number"], before["totals"]) == (invoice["number"], invoice["totals"])
        assert before["settlement"]["substituted_by"] == {"id": new["id"], "number": new["number"]}
        assert _balance(new)["pending"] == "1000.00"
        for response in (_move(h, invoice, "1.00"), _correct(h, invoice, "not_due")):
            problem = assert_problem(response, 409, "factura-ya-sustituida")
            assert problem["substituted_by"] == new["id"]
        ok(_move(h, new, "1000.00"), 201)


@pytest.mark.req("RF-FA-04")
def test_de_una_rectificativa_en_borrador_solo_se_editan_los_textos():
    with _demo() as h:
        invoice = _issued(h)
        draft = ok(_correct(h, invoice, "wrong_amount", lines=[_line("8")]), 201)
        path = f"/api/invoices/{draft['id']}"
        body = {"lock_version": 0, "reason": "Eran ocho horas", "description": None}

        edited = ok(h.put(f"{path}/corrective-draft", body))

        assert edited["correction"]["reason"] == "Eran ocho horas"
        assert edited["totals"]["total"] == "-242.00"
        assert_problem(h.put(f"{path}/corrective-draft", body), 409, "factura-modificada")
        # Por la edición normal no entra, y una factura normal no tiene motivo.
        normal = _draft(h)
        text = {**body, "lock_version": normal["lock_version"]}
        assert h.put(f"/api/invoices/{normal['id']}/corrective-draft", text).status_code == 422
        # Al borrarla, se puede empezar de nuevo.
        assert h.delete(f"{path}?lock_version={edited['lock_version']}").status_code == 204
        ok(_correct(h, invoice, "wrong_amount", lines=[_line("7")]), 201)


@pytest.mark.req("RN-F-13")
def test_subir_el_iva_a_un_particular_no_se_puede_y_dice_cuanto_falta():
    with _demo() as h:
        invoice = _issued(h, **PRIVATE)
        data = {"recipient_type": "private", "dwelling_over_two_years": False}
        problem = assert_problem(
            _correct(h, invoice, "wrong_vat", **data), 409, "correccion-no-disponible"
        )
        assert (problem["reason"], problem["extra_vat"]) == ("vat_increase", "110.00")


@pytest.mark.req("RF-FA-04")
def test_peticiones_de_correccion_que_no_valen():
    with _demo() as h:
        invoice = _issued(h)
        twice = [_line("8"), _line("7")]
        for cause, data in (
            ("wrong_amount", {"lines": twice}),
            ("wrong_amount", {"lines": [_line("8", position=9)]}),
            ("not_due", {"lines": [_line("8")]}),
            ("otra", {}),
        ):
            assert _correct(h, invoice, cause, **data).status_code == 422
        nothing = assert_problem(
            _correct(h, invoice, "wrong_amount", lines=[_line("10")]),
            409,
            "correccion-no-disponible",
        )
        assert nothing["reason"] == "nothing_to_correct"
        assert_problem(_correct(h, _draft(h), "not_due"), 409, "factura-sin-emitir")


@pytest.mark.req("RN-F-12")
@pytest.mark.req("RF-FA-04")
def test_obra_facturada_de_mas():
    with _demo() as h:
        quote = accepted_quote(h, {**LINE, "quantity": "100"}, recipient="business")
        billing = f"/api/quotes/{quote['id']}/billing"
        line_id = ok(h.client.get(billing))["lines"][0]["quote_line_id"]
        prepare = f"/api/quotes/{quote['id']}/invoices"
        done = [{"quote_line_id": line_id, "quantity": "70"}]
        [progress] = ok(h.post(prepare, {"phase": "progress", "lines": done}), 201)["items"]
        issue(h, progress["id"])
        [final] = ok(h.post(prepare, {"phase": "final"}), 201)["items"]
        correct = f"/api/invoices/{final['id']}/overbilling-corrections"
        not_yet = assert_problem(
            h.post(correct, {"lock_version": final["lock_version"]}),
            409,
            "correccion-no-disponible",
        )
        assert not_yet["reason"] == "not_overbilled"

        # Al final solo se hicieron 60 de las 100 horas.
        [own] = [line for line in final["lines"] if line["origin"] != "prior_invoice"]
        body = {
            "lock_version": final["lock_version"],
            "customer_id": final["customer"]["id"],
            "description": final["description"],
            "lines": [{**LINE, "quantity": "60", "quote_line_id": own["quote_line_id"]}],
            "recipient_type": final["recipient_type"],
            "dwelling_over_two_years": None,
            "reverse_charge": False,
            "withholding_pct": None,
            "guarantee": None,
            "operation_date": None,
            "due_date": None,
        }
        final = ok(h.put(f"/api/invoices/{final['id']}/draft", body))
        assert final["final"]["outcome"] == "overbilled"
        [draft] = ok(h.post(correct, {"lock_version": final["lock_version"]}), 201)["items"]

        assert draft["totals"]["base"] == "-1000.00"
        assert "Mano de obra" in draft["correction"]["reason"]
        issue(h, draft["id"])
        # Las restas del borrador ya no son lo facturado: se guarda otra vez y quedan al día.
        outdated = {"final_draft_id": final["id"], "lock_version": final["lock_version"]}
        close = f"/api/quotes/{quote['id']}/close-billing"
        problem = assert_problem(h.post(close, outdated), 409, "fase-no-disponible")
        assert problem["reason"] == "prior_invoices_changed"
        body["lock_version"] = final["lock_version"]
        settled = ok(h.put(f"/api/invoices/{final['id']}/draft", body))
        assert settled["final"]["outcome"] == "settled"
        closed = ok(h.post(close, {**outdated, "lock_version": settled["lock_version"]}))
        assert (closed["status"], closed["invoiced"]) == ("invoiced", "6000.00")


# ------------------------------------------------------------ listado


def test_listado_con_saldo_filtros_y_busqueda():
    with _demo() as h:
        customer = new_customer(h, name="Peña Hermanos", tax_id="A58818501")
        unpaid = issue(h, ready_draft(h, customer)["id"])
        paid = _issued(h)
        ok(_move(h, paid, "1210.00"), 201)
        corrected = _issued(h)
        ok(_move(h, corrected, "1210.00"), 201)
        h.clock.advance(timedelta(minutes=1))
        corrective = issue(
            h, ok(_correct(h, corrected, "work_changed", lines=[_line("9")]), 201)["id"]
        )
        draft = _draft(h)

        page = _list(h)

        assert [item["id"] for item in page["items"]] == [
            draft["id"],
            corrective["id"],
            corrected["id"],
            paid["id"],
            unpaid["id"],
        ]
        assert page["counts"] == {
            "all": 5,
            "draft": 1,
            "unpaid": 1,
            "overdue": 0,
            "paid": 1,
            "refund_due": 1,
        }
        # El saldo que comparten sale una vez, en la original.
        by_id = {item["id"]: item for item in page["items"]}
        assert by_id[corrected["id"]]["balance"]["refundable"] == "121.00"
        # «Rectificada» solo en la que corrige una rectificativa por diferencias.
        assert [i["id"] for i in page["items"] if i["rectified"]] == [corrected["id"]]
        assert by_id[corrective["id"]]["balance"] is None
        assert by_id[corrective["id"]]["balance_with"]["id"] == corrected["id"]
        for state, expected in (
            ("draft", draft),
            ("unpaid", unpaid),
            ("paid", paid),
            ("refund_due", corrected),
        ):
            assert [item["id"] for item in _list(h, state=state)["items"]] == [expected["id"]]
        found = _list(h, q="PENA")
        assert [item["id"] for item in found["items"]] == [unpaid["id"]]
        assert found["counts"]["all"] == 1
        assert [i["id"] for i in _list(h, q=paid["number"])["items"]] == [paid["id"]]


def test_paginacion_del_listado():
    with _demo() as h:
        wanted = [_draft(h)["id"], *(_issued(h)["id"] for _ in range(3))]
        seen: list[str] = []
        cursor: dict[str, str] = {}
        while True:
            page = _list(h, limit=2, **cursor)
            assert page["counts"]["all"] == 4
            seen += [item["id"] for item in page["items"]]
            if page["next_cursor"] is None:
                break
            cursor = {"cursor": page["next_cursor"]}
        assert seen == [wanted[0], *reversed(wanted[1:])]
        response = h.client.get("/api/invoices", params={"cursor": "no-vale"})
        assert_problem(response, 422, "cursor-no-valido")


# ------------------------------------------------------------ historial


def _history(h: Harness, invoice: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = ok(h.client.get(f"/api/invoices/{invoice['id']}/history"))[
        "items"
    ]
    return items


def _seen(items: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [
        (
            i["event_type"],
            i["invoice"] and i["invoice"]["number"],
            i["phase"],
            i["correction_type"],
            i["method"],
        )
        for i in items
    ]


@pytest.mark.req("RF-FA-08")
def test_historial_de_la_factura_con_sus_rectificativas():
    with _demo() as h:
        invoice = _issued(h)
        h.clock.advance(timedelta(minutes=1))
        ok(_move(h, invoice, "1210.00"), 201)
        h.clock.advance(timedelta(minutes=1))
        draft = ok(_correct(h, invoice, "work_changed", lines=[_line("9")]), 201)
        h.clock.advance(timedelta(minutes=1))
        corrective = issue(h, draft["id"])
        h.clock.advance(timedelta(minutes=1))
        ok(_move(h, corrective, "121.00", kind="refund", method="card"), 201)
        # Lo que no se apunta no sale.
        too_much = _move(h, invoice, "1.00", kind="refund")
        assert_problem(too_much, 409, "devolucion-superior-a-lo-cobrado-de-mas")

        items = _history(h, invoice)

        number = corrective["number"]
        assert _seen(items)[:4] == [
            ("refund_registered", number, None, None, "card"),
            ("corrective_issued", number, None, "difference", None),
            ("invoice_draft_created", number, None, None, None),
            ("payment_registered", None, None, None, "transfer"),
        ]
        # Con el reloj parado, el borrador y su emisión llevan la misma hora.
        assert set(_seen(items)[4:]) == {
            ("invoice_issued", None, "full", None, None),
            ("invoice_draft_created", None, None, None, None),
        }
        assert {i["actor"] for i in items} == {"user"}
        times = [i["occurred_at"] for i in items]
        assert times == sorted(times, reverse=True)
        # Desde la rectificativa se ve lo mismo, con la original citada.
        assert [i["event_type"] for i in _history(h, corrective)] == [
            i["event_type"] for i in items
        ]
        assert _seen(_history(h, corrective))[3][1] == invoice["number"]


@pytest.mark.req("RF-FA-08")
def test_historial_de_un_borrador_y_de_un_cobro_anulado():
    with _demo() as h:
        draft = _draft(h)
        assert _seen(_history(h, draft)) == [("invoice_draft_created", None, None, None, None)]
        invoice = _of_500(h)
        h.clock.advance(timedelta(minutes=1))
        [movement] = ok(_move(h, invoice, "100.00"), 201)["settlement"]["movements"]
        h.clock.advance(timedelta(minutes=1))
        ok(_void(h, invoice, movement["id"]))
        assert [i["event_type"] for i in _history(h, invoice)][:2] == [
            "payment_voided",
            "payment_registered",
        ]


# ------------------------------------------------------------ aislamiento y suscripción


@pytest.mark.req("RN-10")
def test_otra_cuenta_no_ve_ni_cobra_ni_corrige():
    with _demo() as h:
        invoice = _issued(h)
        [movement] = ok(_move(h, invoice, "10.00"), 201)["settlement"]["movements"]
        h.space = None
        enter_demo(h, switch_to(h, "bea@example.com"))
        path = f"/api/invoices/{invoice['id']}"
        for response in (
            _move(h, invoice, "10.00"),
            _void(h, invoice, movement["id"]),
            _correct(h, invoice, "not_due"),
            h.client.get(f"{path}/corrections"),
            h.client.get(f"{path}/claim"),
            h.client.get(f"{path}/history"),
            h.post(f"{path}/overbilling-corrections", {"lock_version": 0}),
            h.put(
                f"{path}/corrective-draft",
                {"lock_version": 0, "reason": "x", "description": None},
            ),
        ):
            assert_problem(response, 404, "factura-no-encontrada")
        assert _list(h)["counts"]["all"] == 0


@pytest.mark.req("RN-12")
def test_sin_suscripcion_se_consulta_pero_no_se_cobra_ni_se_corrige():
    with harness() as h:
        account_id = log_in(h, EMAIL)
        enter_demo(h, account_id)
        save_issuer(h)
        invoice = _issued(h)
        [movement] = ok(_move(h, invoice, "10.00"), 201)["settlement"]["movements"]
        h.subscriptions.deactivate(account_id)
        for response in (
            _move(h, invoice, "10.00"),
            _void(h, invoice, movement["id"]),
            _correct(h, invoice, "not_due"),
        ):
            assert_problem(response, 403, "suscripcion-inactiva")
        assert _balance(_get(h, invoice))["paid"] == "10.00"
        assert _list(h)["counts"]["all"] == 1
        assert len(_history(h, invoice)) == 3
