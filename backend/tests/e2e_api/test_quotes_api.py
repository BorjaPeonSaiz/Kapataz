"""/api/quotes: presupuestos desde el formulario (RF-PR-01, RF-PR-04, RF-PR-05, ADR-034).

Con el doble en memoria y la app de pruebas (reloj congelado el 12/11/2026).
Cada operación tiene su camino feliz, su error y el acceso desde otra cuenta,
que responde 404 igual que un id que no existe (RN-10).
"""

import io
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pdfplumber
import pytest

from kapataz.domain.accounts.model import TenantId
from tests.invoices_api_support import save_issuer
from tests.support import Harness, harness

pytestmark = pytest.mark.req("RF-PR-04")

EMAIL = "ana@example.com"
OTHER_EMAIL = "otra@example.com"


def _logged_in(h: Harness, email: str = EMAIL, *, with_issuer: bool = True) -> dict[str, Any]:
    """Entra con una cuenta nueva; con «Mis datos», salvo que se pida lo contrario."""
    h.register_and_verify(email)
    assert h.log_in(email).status_code == 204
    if with_issuer:
        save_issuer(h)
    me: dict[str, Any] = h.client.get("/api/auth/me").json()
    return me


def _customer(h: Harness, name: str = "Comunidad Río Ebro") -> str:
    response = h.post("/api/customers", {"name": name})
    assert response.status_code == 201, response.text
    customer_id: str = response.json()["id"]
    return customer_id


def _line(**overrides: Any) -> dict[str, Any]:
    line: dict[str, Any] = {"description": "Alicatado de baño", "quantity": "12", "unit": "m2"}
    line.update(overrides)
    return line


def _created(h: Harness, customer_id: str, **content: Any) -> dict[str, Any]:
    body = {"customer_id": customer_id, "subject": "Reforma de baño", **content}
    response = h.post("/api/quotes", body)
    assert response.status_code == 201, response.text
    quote: dict[str, Any] = response.json()
    return quote


def _ready(h: Harness, customer_id: str) -> dict[str, Any]:
    """Un borrador con todo lo que hace falta para enviarlo."""
    return _created(
        h,
        customer_id,
        recipient_type="private",
        dwelling_over_two_years=True,
        lines=[_line(unit_price="35.00")],
    )


def _do(h: Harness, quote: dict[str, Any], verb: str) -> Any:
    return h.post(f"/api/quotes/{quote['id']}/{verb}", {"lock_version": quote["lock_version"]})


def _sent(h: Harness, customer_id: str) -> dict[str, Any]:
    response = _do(h, _ready(h, customer_id), "send")
    assert response.status_code == 200, response.text
    quote: dict[str, Any] = response.json()
    return quote


def _problem(response: Any, status: int, slug: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    assert body["type"] == f"/problemas/{slug}"
    return body


@pytest.mark.req("RF-PR-01")
@pytest.mark.req("RF-PR-05")
def test_crear_un_borrador_lo_numera_por_anio_y_calcula_sus_totales():
    with harness() as h:
        _logged_in(h)
        customer_id = _customer(h)
        first = _created(h, customer_id, lines=[_line(unit_price="35.00"), _line(unit_price=None)])
        second = _created(h, customer_id)

    assert (first["number"], second["number"]) == ("P-2026-0001", "P-2026-0002")
    assert first["status"] == "draft"
    assert first["customer"] == {"id": customer_id, "name": "Comunidad Río Ebro"}
    assert first["in_force_version"] is None
    version = first["current_version"]
    assert (version["version"], version["state"], version["valid_until"]) == (1, "draft", None)
    assert [line["position"] for line in version["lines"]] == [1, 2]
    assert version["lines"][0]["amount"] == "420.00"
    assert version["lines"][1]["unit_price"] is None
    assert version["lines"][1]["price_source"]["kind"] == "none"
    totals = version["totals"]
    # Sin destinatario no se sabe el tipo: base, pero ni cuota ni total.
    assert (totals["base"], totals["vat_status"], totals["total"]) == ("420.00", "pending", None)
    assert totals["unpriced_lines"] == 1
    assert {item["field"] for item in version["missing_send_data"]} >= {
        "recipient_type",
        "line_price",
    }


@pytest.mark.req("RF-PR-01")
def test_crear_para_un_cliente_de_otra_cuenta_es_cliente_no_encontrado():
    with harness() as h:
        _logged_in(h, OTHER_EMAIL)
        foreign_customer = _customer(h, "Cliente ajeno")
        _logged_in(h)
        response = h.post("/api/quotes", {"customer_id": foreign_customer})
        unknown_item = h.post(
            "/api/quotes",
            {"customer_id": _customer(h), "lines": [_line(catalog_item_id=str(uuid4()))]},
        )

    _problem(response, 422, "cliente-no-encontrado")
    _problem(unknown_item, 422, "concepto-de-linea-no-encontrado")


@pytest.mark.req("RN-12")
def test_sin_suscripcion_no_se_crea_ni_se_cambia():
    with harness() as h:
        me = _logged_in(h)
        customer_id = _customer(h)
        quote = _ready(h, customer_id)
        h.subscriptions.deactivate(TenantId(UUID(me["tenant_id"])))
        create = h.post("/api/quotes", {"customer_id": customer_id})
        send = _do(h, quote, "send")

    _problem(create, 403, "suscripcion-inactiva")
    _problem(send, 403, "suscripcion-inactiva")


@pytest.mark.req("RN-06")
def test_cambiar_el_precio_del_catalogo_guarda_la_propuesta_sustituida():
    with harness() as h:
        _logged_in(h)
        item = h.post(
            "/api/catalog-items",
            {"concept": "Alicatado", "unit": "m2", "reference_price": "30.00"},
        ).json()
        customer_id = _customer(h)
        # La pantalla rellena el precio del concepto elegido y dice de cuál sale.
        quote = _created(
            h, customer_id, lines=[_line(catalog_item_id=item["id"], unit_price="30.00")]
        )
        without_price = _created(h, customer_id, lines=[_line(catalog_item_id=item["id"])])
        line = quote["current_version"]["lines"][0]
        cited = line["price_source"]
        kept = h.put(
            f"/api/quotes/{quote['id']}/draft",
            {
                "lock_version": quote["lock_version"],
                "subject": "Reforma",
                "lines": [_line(id=line["id"], unit_price="30.00")],
            },
        )
        changed = h.put(
            f"/api/quotes/{quote['id']}/draft",
            {
                "lock_version": kept.json()["lock_version"],
                "lines": [_line(id=line["id"], unit_price="33.00")],
            },
        )

    assert line["unit_price"] == "30.00"
    assert (cited["kind"], cited["reference_id"]) == ("catalog", item["id"])
    assert cited["reference_kind"] == "catalog_item"
    assert line["replaced_proposal"] is None
    # Quitar el precio deja la línea sin precio, sin origen y sin rastro (RN-06).
    emptied = without_price["current_version"]["lines"][0]
    assert (emptied["unit_price"], emptied["price_source"]["kind"]) == (None, "none")
    assert emptied["replaced_proposal"] is None
    assert kept.status_code == 200, kept.text
    assert kept.json()["current_version"]["lines"][0]["price_source"]["kind"] == "catalog"
    assert changed.status_code == 200, changed.text
    edited = changed.json()["current_version"]["lines"][0]
    assert (edited["unit_price"], edited["price_source"]["kind"]) == ("33.00", "manual")
    assert edited["replaced_proposal"]["unit_price"] == "30.00"
    assert edited["replaced_proposal"]["price_source"]["kind"] == "catalog"


def test_guardar_con_el_lock_version_viejo_es_presupuesto_modificado():
    with harness() as h:
        _logged_in(h)
        quote = _created(h, _customer(h))
        first = h.put(
            f"/api/quotes/{quote['id']}/draft",
            {"lock_version": quote["lock_version"], "subject": "Primera pestaña"},
        )
        second = h.put(
            f"/api/quotes/{quote['id']}/draft",
            {"lock_version": quote["lock_version"], "subject": "Segunda pestaña"},
        )
        current = h.client.get(f"/api/quotes/{quote['id']}").json()

    assert first.status_code == 200
    assert first.json()["lock_version"] == quote["lock_version"] + 1
    _problem(second, 409, "presupuesto-modificado")
    assert current["current_version"]["subject"] == "Primera pestaña"


def test_una_linea_que_ya_no_esta_es_linea_no_encontrada():
    with harness() as h:
        _logged_in(h)
        quote = _created(h, _customer(h))
        response = h.put(
            f"/api/quotes/{quote['id']}/draft",
            {"lock_version": quote["lock_version"], "lines": [_line(id=str(uuid4()))]},
        )

    _problem(response, 422, "linea-no-encontrada")


@pytest.mark.req("RF-PR-08")
@pytest.mark.req("RF-PR-02")
@pytest.mark.parametrize("blank", ["", "   ", "\t\n", "\x1c", "\u00a0"])
@pytest.mark.parametrize("use_proposal", [True, False])
def test_una_linea_sin_concepto_es_422(blank, use_proposal):
    with harness() as h:
        _logged_in(h)
        customer_id = _customer(h)
        line = _line(description=blank, use_proposal=use_proposal)
        response = h.post("/api/quotes", {"customer_id": customer_id, "lines": [line]})
        proposal = h.client.get("/api/prices/proposal", params={"concept": blank})
        usual = h.client.get("/api/prices/usual", params={"concept": blank})

    assert [r.status_code for r in (response, proposal, usual)] == [422, 422, 422]


def test_enviar_sin_datos_responde_422_con_lo_que_falta():
    with harness() as h:
        _logged_in(h)
        quote = _created(h, _customer(h), lines=[_line()])
        response = _do(h, quote, "send")
        unchanged = h.client.get(f"/api/quotes/{quote['id']}").json()

    body = _problem(response, 422, "faltan-datos-para-enviar")
    line_id = quote["current_version"]["lines"][0]["id"]
    assert {"field": "line_price", "line_id": line_id} in body["missing"]
    assert {"field": "recipient_type", "line_id": None} in body["missing"]
    assert unchanged["status"] == "draft"


@pytest.mark.req("RF-PR-08")
def test_enviar_fija_la_fecha_y_la_validez_y_no_se_revierte():
    with harness() as h:
        _logged_in(h)
        sent = _sent(h, _customer(h))
        again = _do(h, sent, "send")

    assert sent["status"] == "sent"
    assert sent["in_force_version"] == 1
    version = sent["current_version"]
    assert version["state"] == "sent"
    assert version["sent_at"] is not None
    # 30 días desde el 12/11/2026 en España.
    assert version["valid_until"] == "2026-12-12"
    totals = version["totals"]
    assert (totals["vat_status"], totals["works_rate"]) == ("resolved", "10")
    assert (totals["tax"], totals["total"]) == ("42.00", "462.00")
    assert again.status_code == 409


def test_aceptar_con_una_version_nueva_sin_enviar_es_409_y_se_descarta():
    with harness() as h:
        _logged_in(h)
        sent = _sent(h, _customer(h))
        revised = _do(h, sent, "revise")
        assert revised.status_code == 200, revised.text
        blocked = _do(h, revised.json(), "accept")
        discarded = _do(h, revised.json(), "discard-version")
        accepted = _do(h, discarded.json(), "accept")

    revised_body = revised.json()
    assert revised_body["has_unsent_version"] is True
    assert revised_body["current_version"]["version"] == 2
    assert [v["state"] for v in revised_body["versions"]] == ["sent", "draft"]
    _problem(blocked, 409, "version-nueva-sin-enviar")
    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["has_unsent_version"] is False
    assert [v["version"] for v in discarded.json()["versions"]] == [1]
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"


def test_rechazar_un_enviado_y_no_un_borrador():
    with harness() as h:
        _logged_in(h)
        customer_id = _customer(h)
        rejected = _do(h, _sent(h, customer_id), "reject")
        draft = _do(h, _created(h, customer_id), "reject")
        nothing_to_discard = _do(h, _created(h, customer_id), "discard-version")

    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    _problem(draft, 409, "cambio-de-estado-no-permitido")
    _problem(nothing_to_discard, 409, "cambio-de-estado-no-permitido")


def test_una_version_concreta_se_lee_en_solo_lectura():
    with harness() as h:
        _logged_in(h)
        sent = _sent(h, _customer(h))
        revised = _do(h, sent, "revise").json()
        first = h.client.get(f"/api/quotes/{revised['id']}/versions/1")
        second = h.client.get(f"/api/quotes/{revised['id']}/versions/2")
        missing = h.client.get(f"/api/quotes/{revised['id']}/versions/3")

    assert first.status_code == 200
    assert (first.json()["version"], first.json()["state"]) == (1, "sent")
    assert second.json()["state"] == "draft"
    _problem(missing, 404, "version-no-encontrada")


@pytest.mark.req("RN-06")
def _pdf_text(response: Any) -> str:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    with pdfplumber.open(io.BytesIO(response.content)) as pdf:
        return "\n".join(page.extract_text() for page in pdf.pages)


def _as_the_app(amount: str) -> str:
    """«420.00» → «420,00 €», como ``formatMoney`` de la SPA por debajo de 10.000 €."""
    return f"{amount.replace('.', ',')} €"


@pytest.mark.req("RF-PR-06", "RF-PR-08")
def test_el_pdf_de_un_enviado_lleva_los_importes_de_la_ficha_y_el_numero_de_nombre():
    with harness() as h:
        _logged_in(h)
        sent = _sent(h, _customer(h))
        response = h.client.get(f"/api/quotes/{sent['id']}/pdf")
        after = h.client.get(f"/api/quotes/{sent['id']}").json()

    text = _pdf_text(response)
    totals = sent["current_version"]["totals"]
    line = sent["current_version"]["lines"][0]
    for amount in (totals["base"], totals["tax"], totals["total"], line["amount"]):
        assert _as_the_app(amount) in text
    assert "Comunidad Río Ebro" in text
    assert "12/11/2026" in text
    disposition = response.headers["content-disposition"]
    assert disposition == f'attachment; filename="{sent["number"]}.pdf"'
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert after == sent, "pedir el PDF no cambia nada"


@pytest.mark.req("RF-PR-06", "RN-06")
def test_el_pdf_no_lleva_nada_interno():
    with harness() as h:
        _logged_in(h)
        lines = [
            _line(unit_price="35.00", is_material=True),
            _line(description="Mampara", unit_price="90.00", outside_works=True),
        ]
        quote = _created(h, _customer(h), lines=lines)
        text = _pdf_text(h.client.get(f"/api/quotes/{quote['id']}/pdf")).lower()

    for internal in ("material", "instala", "mediana", "catálogo", "puesto por ti"):
        assert internal not in text


@pytest.mark.req("RF-PR-08")
def test_el_resumen_antes_de_enviar_no_cambia_nada_y_dice_lo_que_falta():
    with harness() as h:
        _logged_in(h)
        customer = _customer(h)
        ready = _ready(h, customer)
        summary = h.client.get(f"/api/quotes/{ready['id']}/send-summary").json()
        incomplete = _created(h, customer)
        missing = h.client.get(f"/api/quotes/{incomplete['id']}/send-summary").json()
        after = h.client.get(f"/api/quotes/{ready['id']}").json()

    assert summary == {
        "number": ready["number"],
        "version": 1,
        "lock_version": ready["lock_version"],
        "customer_name": "Comunidad Río Ebro",
        "base": "420.00",
        "total": "462.00",
        "vat_status": "resolved",
        "valid_until": "2026-12-12",
        "demo": False,
        "missing": [],
    }
    assert missing["total"] is None
    assert [item["field"] for item in missing["missing"]] == ["lines", "recipient_type"]
    assert after == ready


@pytest.mark.req("RF-PR-08")
@pytest.mark.req("RF-CF-01")
def test_sin_mis_datos_no_se_envia_y_el_resumen_lo_dice():
    """Enviado sin «Mis datos», el PDF no diría nunca de quién es (docs/07 §6.2)."""
    with harness() as h:
        _logged_in(h, with_issuer=False)
        ready = _ready(h, _customer(h))
        summary = h.client.get(f"/api/quotes/{ready['id']}/send-summary").json()
        response = _do(h, ready, "send")
        save_issuer(h)
        sent = _do(h, ready, "send")

    assert summary["missing"] == [{"field": "issuer", "line_id": None}]
    body = _problem(response, 422, "faltan-datos-para-enviar")
    assert body["missing"] == [{"field": "issuer", "line_id": None}]
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent"


@pytest.mark.req("RN-12")
def test_sin_suscripcion_se_descarga_el_pdf_pero_no_se_envia():
    with harness() as h:
        me = _logged_in(h)
        quote = _ready(h, _customer(h))
        h.subscriptions.deactivate(TenantId(UUID(me["tenant_id"])))
        assert h.client.get(f"/api/quotes/{quote['id']}/pdf").status_code == 200
        _problem(_do(h, quote, "send"), 403, "suscripcion-inactiva")


@pytest.mark.req("RF-PR-04")
def test_el_pdf_de_una_version_que_no_existe_es_404():
    with harness() as h:
        _logged_in(h)
        quote = _ready(h, _customer(h))
        response = h.client.get(f"/api/quotes/{quote['id']}/pdf", params={"version": 7})

    _problem(response, 404, "version-no-encontrada")


def test_duplicar_para_otro_cliente_cita_el_original_y_no_copia_el_destinatario():
    with harness() as h:
        _logged_in(h)
        original = _sent(h, _customer(h))
        other_customer = _customer(h, "Bar Casa Pepe")
        response = h.post(
            f"/api/quotes/{original['id']}/duplicate", {"customer_id": other_customer}
        )
        same = h.post(f"/api/quotes/{original['id']}/duplicate", {})

    assert response.status_code == 201, response.text
    copy = response.json()
    assert copy["id"] != original["id"]
    assert copy["number"] == "P-2026-0002"
    assert (copy["status"], copy["customer"]["id"]) == ("draft", other_customer)
    version = copy["current_version"]
    assert version["recipient_type"] is None
    source = version["lines"][0]["price_source"]
    assert (source["kind"], source["reference_id"]) == ("similar_quote", original["id"])
    assert source["reference_number"] == "P-2026-0001"
    assert same.json()["current_version"]["recipient_type"] == "private"


def test_el_listado_pagina_filtra_y_cuenta_por_estado():
    with harness() as h:
        _logged_in(h)
        customer_id = _customer(h)
        _sent(h, customer_id)
        for _ in range(2):
            h.clock.advance(timedelta(minutes=1))
            _created(h, customer_id)
        first_page = h.client.get("/api/quotes", params={"limit": 2})
        cursor = first_page.json()["next_cursor"]
        second_page = h.client.get("/api/quotes", params={"limit": 2, "cursor": cursor})
        sent_only = h.client.get("/api/quotes", params={"status": "sent"})
        by_number = h.client.get("/api/quotes", params={"q": "0002"})
        bad_cursor = h.client.get("/api/quotes", params={"cursor": "no-es-un-cursor"})

    assert first_page.status_code == 200, first_page.text
    first = first_page.json()
    assert [item["number"] for item in first["items"]] == ["P-2026-0003", "P-2026-0002"]
    assert first["counts"]["draft"] == 2
    assert first["counts"]["sent"] == 1
    second = second_page.json()
    assert [item["number"] for item in second["items"]] == ["P-2026-0001"]
    assert second["next_cursor"] is None
    summary = second["items"][0]
    assert (summary["status"], summary["total"], summary["vat_status"]) == (
        "sent",
        "462.00",
        "resolved",
    )
    assert [item["status"] for item in sent_only.json()["items"]] == ["sent"]
    assert [item["number"] for item in by_number.json()["items"]] == ["P-2026-0002"]
    _problem(bad_cursor, 422, "cursor-no-valido")


@pytest.mark.req("RN-10")
@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("get", "", None),
        ("get", "/versions/1", None),
        ("get", "/pdf", None),
        ("get", "/pdf?version=1", None),
        ("get", "/send-summary", None),
        ("put", "/draft", {"lock_version": 0}),
        ("post", "/send", {"lock_version": 0}),
        ("post", "/revise", {"lock_version": 0}),
        ("post", "/accept", {"lock_version": 0}),
        ("post", "/reject", {"lock_version": 0}),
        ("post", "/discard-version", {"lock_version": 0}),
        ("post", "/duplicate", {}),
    ],
)
def test_un_presupuesto_de_otra_cuenta_responde_404(method, suffix, body):
    with harness() as h:
        _logged_in(h, OTHER_EMAIL)
        foreign = _ready(h, _customer(h, "Cliente ajeno"))
        _logged_in(h)
        path = f"/api/quotes/{foreign['id']}{suffix}"
        if method == "get":
            response = h.client.get(path)
        elif method == "put":
            response = h.put(path, body)
        else:
            response = h.post(path, body)
        listed = h.client.get("/api/quotes").json()

    slug = (
        "version-no-encontrada" if suffix.startswith("/versions") else "presupuesto-no-encontrado"
    )
    _problem(response, 404, slug)
    assert listed["items"] == []
    assert sum(listed["counts"].values()) == 0


@pytest.mark.req("RN-10")
def test_un_id_que_no_existe_responde_lo_mismo_que_uno_de_otra_cuenta():
    with harness() as h:
        _logged_in(h)
        response = h.client.get(f"/api/quotes/{uuid4()}")

    _problem(response, 404, "presupuesto-no-encontrado")


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_sin_sesion_responde_401():
    with harness() as h:
        response = h.client.get("/api/quotes")

    assert response.status_code == 401
