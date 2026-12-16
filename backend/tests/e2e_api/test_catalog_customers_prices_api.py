"""/api/catalog-items, /api/customers y /api/prices/usual (RF-CF-02, RF-PR-01, RN-07).

Con el doble en memoria y la app de pruebas. Un id de otra cuenta responde 404
igual que uno que no existe, y lo de otra cuenta no sale en los listados (RN-10).
"""

from typing import Any
from uuid import uuid4

import pytest

from tests.support import Harness, harness

EMAIL = "ana@example.com"
OTHER_EMAIL = "otra@example.com"


def _logged_in(h: Harness, email: str = EMAIL) -> None:
    h.register_and_verify(email)
    assert h.log_in(email).status_code == 204


def _item(h: Harness, concept: str = "Alicatado", price: str = "30.00") -> dict[str, Any]:
    response = h.post(
        "/api/catalog-items", {"concept": concept, "unit": "m2", "reference_price": price}
    )
    assert response.status_code == 201, response.text
    item: dict[str, Any] = response.json()
    return item


def _problem(response: Any, status: int, slug: str) -> None:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == f"/problemas/{slug}"


# ------------------------------------------------------------------ catálogo


@pytest.mark.req("RF-CF-02")
def test_el_catalogo_se_edita_se_archiva_y_se_restaura():
    with harness() as h:
        _logged_in(h)
        item = _item(h)
        _item(h, "Bajante")
        edited = h.put(
            f"/api/catalog-items/{item['id']}",
            {"concept": "Alicatado fino", "unit": "m2", "reference_price": "32.50"},
        )
        archived = h.post(f"/api/catalog-items/{item['id']}/archive")
        again = h.post(f"/api/catalog-items/{item['id']}/archive")
        active = h.client.get("/api/catalog-items").json()["items"]
        in_archive = h.client.get("/api/catalog-items", params={"archived": "true"}).json()
        restored = h.post(f"/api/catalog-items/{item['id']}/restore")
        searched = h.client.get("/api/catalog-items", params={"q": "alic"}).json()["items"]

    assert (item["status"], item["origin"], item["reference_price"]) == (
        "active",
        "manual",
        "30.00",
    )
    assert edited.status_code == 200, edited.text
    assert (edited.json()["concept"], edited.json()["reference_price"]) == (
        "Alicatado fino",
        "32.50",
    )
    assert archived.json()["status"] == "archived"
    assert archived.json()["archived_at"] is not None
    assert again.json() == archived.json()
    assert [entry["concept"] for entry in active] == ["Bajante"]
    assert [entry["id"] for entry in in_archive["items"]] == [item["id"]]
    assert restored.json()["status"] == "active"
    assert [entry["concept"] for entry in searched] == ["Alicatado fino"]


@pytest.mark.req("RF-CF-02")
def test_un_concepto_repetido_es_409_y_un_precio_no_valido_422():
    with harness() as h:
        _logged_in(h)
        item = _item(h)
        duplicate = h.post(
            "/api/catalog-items",
            {"concept": "ALICATADO", "unit": "m2", "reference_price": "10.00"},
        )
        h.post(f"/api/catalog-items/{item['id']}/archive")
        # Archivado no estorba al alta; al restaurarlo, sí.
        replacement = _item(h, "alicatado", "31.00")
        restore = h.post(f"/api/catalog-items/{item['id']}/restore")
        zero = h.post(
            "/api/catalog-items", {"concept": "Gratis", "unit": "ud", "reference_price": "0"}
        )

    _problem(duplicate, 409, "concepto-repetido")
    assert replacement["status"] == "active"
    _problem(restore, 409, "concepto-repetido")
    assert zero.status_code == 422


@pytest.mark.req("RF-CF-02")
@pytest.mark.req("RN-10")
@pytest.mark.parametrize(
    ("method", "suffix"),
    [("put", ""), ("post", "/archive"), ("post", "/restore")],
)
def test_un_concepto_de_otra_cuenta_responde_404(method, suffix):
    with harness() as h:
        _logged_in(h, OTHER_EMAIL)
        foreign = _item(h)
        _logged_in(h)
        path = f"/api/catalog-items/{foreign['id']}{suffix}"
        body = {"concept": "Robado", "unit": "m2", "reference_price": "1.00"}
        response = h.put(path, body) if method == "put" else h.post(path)
        unknown = h.post(f"/api/catalog-items/{uuid4()}{suffix}") if method == "post" else None
        listed = h.client.get("/api/catalog-items").json()["items"]

    _problem(response, 404, "concepto-no-encontrado")
    if unknown is not None:
        assert unknown.json() == response.json()
    assert listed == []


# ------------------------------------------------------------------ clientes


@pytest.mark.req("RF-PR-01")
def test_los_clientes_se_buscan_sin_acentos_ni_mayusculas():
    with harness() as h:
        _logged_in(h)
        created = h.post(
            "/api/customers", {"name": "Comunidad Río Ebro", "address": "C/ Mayor 1, Zaragoza"}
        )
        h.post("/api/customers", {"name": "Bar Casa Pepe"})
        found = h.client.get("/api/customers", params={"q": "rio"}).json()["items"]
        everyone = h.client.get("/api/customers").json()["items"]

    assert created.status_code == 201, created.text
    assert [(c["name"], c["has_tax_id"], c["has_address"]) for c in found] == [
        ("Comunidad Río Ebro", False, True)
    ]
    assert [c["name"] for c in everyone] == ["Bar Casa Pepe", "Comunidad Río Ebro"]


@pytest.mark.req("RF-PR-01")
def test_un_cliente_sin_nombre_o_con_nif_no_valido_es_422():
    with harness() as h:
        _logged_in(h)
        blank = h.post("/api/customers", {"name": "   "})
        bad_tax_id = h.post("/api/customers", {"name": "Bar Casa Pepe", "tax_id": "123"})

    assert blank.status_code == 422
    _problem(bad_tax_id, 422, "nif-no-valido")


@pytest.mark.req("RN-10")
def test_los_clientes_de_otra_cuenta_no_salen_en_la_busqueda():
    with harness() as h:
        _logged_in(h, OTHER_EMAIL)
        h.post("/api/customers", {"name": "Cliente ajeno"})
        _logged_in(h)
        found = h.client.get("/api/customers", params={"q": "ajeno"}).json()["items"]

    assert found == []


# ------------------------------------------------------------------ precio habitual


@pytest.mark.req("RN-07")
def test_el_precio_habitual_sin_muestras_es_null():
    with harness() as h:
        _logged_in(h)
        response = h.client.get("/api/prices/usual", params={"concept": "alicatado"})
        missing = h.client.get("/api/prices/usual")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "price": None,
        "samples": [],
        "samples_truncated": False,
        "capped": False,
    }
    assert missing.status_code == 422


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize(
    "path", ["/api/catalog-items", "/api/customers", "/api/prices/usual?concept=x"]
)
def test_sin_sesion_responde_401(path):
    with harness() as h:
        response = h.client.get(path)

    assert response.status_code == 401
