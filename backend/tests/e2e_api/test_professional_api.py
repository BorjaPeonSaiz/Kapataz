"""/api/professional, «Mis datos» (RF-CF-01, ``docs/08`` §4).

Las reglas del NIF y de la serie se prueban en
``tests/unit/application/test_mis_datos.py``; aquí, lo que ve la pantalla.
"""

from typing import Any

import pytest

from tests.documents_api_support import log_in, switch_to
from tests.support import Harness, harness

pytestmark = pytest.mark.req("RF-CF-01")

PATH = "/api/professional"
EMAIL = "ana@example.com"


def _body(**changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": "Reformas Ejemplo",
        "trade_name": None,
        "tax_id": None,
        "address": None,
        "phone": None,
        "email": None,
        "iban": None,
        "payment_days": 30,
        "invoice_series": "F",
        "lock_version": 0,
    }
    return {**body, **changes}


def _assert_problem(response: Any, status: int, slug: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["type"] == f"/problemas/{slug}"


def _saved(h: Harness, **changes: Any) -> dict[str, Any]:
    response = h.put(PATH, _body(**changes))
    assert response.status_code == 200, response.text
    saved: dict[str, Any] = response.json()
    return saved


def test_sin_nada_guardado_salen_los_valores_por_defecto():
    with harness() as h:
        log_in(h, EMAIL)
        data = h.client.get(PATH).json()

    assert data == {
        "name": None,
        "trade_name": None,
        "tax_id": None,
        "address": None,
        "phone": None,
        "email": None,
        "iban": None,
        "payment_days": 30,
        "invoice_series": "F",
        "lock_version": 0,
        "tax_id_locked": False,
        "series_locked": False,
        "next_number": "F-2026-0001",
        "series_clash": None,
    }


def test_basta_el_nombre_y_lo_escrito_a_mano_se_normaliza():
    with harness() as h:
        log_in(h, EMAIL)
        only_name = _saved(h, name="  Reformas Ejemplo ", address="  ")
        full = _saved(
            h,
            trade_name=" Reformas E. ",
            tax_id="12345678-z",
            address="Calle Mayor 1, 28001 Madrid",
            phone="612 34 56 78",
            email="Taller@Example.com",
            iban="ES91 2100 0418 4502 0005 1332",
            payment_days=0,
            invoice_series="a",
            lock_version=only_name["lock_version"],
        )
        reread = h.client.get(PATH).json()

    assert (only_name["name"], only_name["address"]) == ("Reformas Ejemplo", None)
    assert full["lock_version"] == only_name["lock_version"] + 1
    assert (full["trade_name"], full["tax_id"]) == ("Reformas E.", "12345678Z")
    assert (full["phone"], full["email"]) == ("+34612345678", "taller@example.com")
    assert full["iban"] == "ES9121000418450200051332"
    assert (full["payment_days"], full["next_number"]) == (0, "A-2026-0001")
    assert reread == full


@pytest.mark.parametrize(
    ("change", "slug"),
    [
        ({"name": "  "}, "datos-del-profesional-no-validos"),
        ({"tax_id": "12345678A"}, "nif-no-valido"),
        ({"phone": "123"}, "telefono-no-valido"),
        ({"email": "no-es-un-email"}, "email-no-valido"),
        ({"iban": "ES9121000418450200051333"}, "iban-no-valido"),
        ({"invoice_series": "1F"}, "serie-no-valida"),
    ],
)
def test_un_dato_que_no_vale_dice_cual_es(change, slug):
    with harness() as h:
        log_in(h, EMAIL)
        response = h.put(PATH, _body(**change))
        after = h.client.get(PATH).json()

    _assert_problem(response, 422, slug)
    assert after["name"] is None


@pytest.mark.parametrize("change", [{"payment_days": 366}, {"payment_days": -1}, {"extra": 1}])
def test_los_limites_se_comprueban_antes_de_llegar_al_dominio(change):
    with harness() as h:
        log_in(h, EMAIL)
        assert h.put(PATH, _body(**change)).status_code == 422


@pytest.mark.parametrize("series", ["R", "p"])
def test_las_series_reservadas_no_se_pueden_usar(series):
    with harness() as h:
        log_in(h, EMAIL)
        response = h.put(PATH, _body(invoice_series=series))

    _assert_problem(response, 409, "serie-no-disponible")


def test_si_otro_dispositivo_guardo_antes_no_se_pisa():
    with harness() as h:
        log_in(h, EMAIL)
        first = _saved(h)
        stale = h.put(PATH, _body(name="Otro Nombre"))
        after = h.client.get(PATH).json()

    _assert_problem(stale, 409, "datos-modificados")
    assert after == first


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_cada_cuenta_tiene_sus_datos():
    with harness() as h:
        log_in(h, "otra@example.com")
        _saved(h, name="Otra Reforma", tax_id="12345678Z")
        switch_to(h, EMAIL)
        mine = h.client.get(PATH).json()

    assert (mine["name"], mine["tax_id"], mine["lock_version"]) == (None, None, 0)


@pytest.mark.req("RN-12")
def test_sin_suscripcion_se_leen_pero_no_se_guardan():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        h.subscriptions.deactivate(tenant_id)
        read = h.client.get(PATH)
        write = h.put(PATH, _body())

    assert read.status_code == 200
    _assert_problem(write, 403, "suscripcion-inactiva")


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_sin_sesion_401():
    with harness() as h:
        assert h.client.get(PATH).status_code == 401
        assert h.put(PATH, _body()).status_code == 401


@pytest.mark.req("RNF-01")
def test_los_logs_no_llevan_los_datos(captured_logs):
    with harness() as h:
        log_in(h, EMAIL)
        _saved(h, name="Marta Ejemplo Prueba", tax_id="12345678Z", phone="612345678")
        h.put(PATH, _body(name="Marta Ejemplo Prueba", iban="ES9121000418450200051333"))

    logged = captured_logs.getvalue()
    for personal in ("Marta", "12345678Z", "612345678", "0005133"):
        assert personal not in logged
