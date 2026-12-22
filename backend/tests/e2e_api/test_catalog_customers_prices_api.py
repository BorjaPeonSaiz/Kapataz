"""/api/catalog-items, /api/customers y /api/prices/usual (RF-CF-02, RF-PR-01, RN-07).

Con el doble en memoria y la app de pruebas. Un id de otra cuenta responde 404
igual que uno que no existe, y lo de otra cuenta no sale en los listados (RN-10).
"""

from typing import Any
from uuid import UUID, uuid4

import pytest

from kapataz.domain.accounts.model import TenantId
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


# ------------------------------------------------------------------ editar un cliente


def _customer(h: Harness, name: str = "Ana Gil", tax_id: str | None = None) -> dict[str, Any]:
    response = h.post("/api/customers", {"name": name, "tax_id": tax_id})
    assert response.status_code == 201, response.text
    customer: dict[str, Any] = response.json()
    return customer


def _edit(h: Harness, customer: dict[str, Any], **changes: Any) -> Any:
    body = {key: customer[key] for key in ("name", "tax_id", "address", "lock_version")}
    return h.put(f"/api/customers/{customer['id']}", {**body, **changes})


@pytest.mark.req("RN-F-06")
def test_un_cliente_se_lee_y_se_edita_con_bloqueo_optimista():
    with harness() as h:
        _logged_in(h)
        customer = _customer(h)
        edited = _edit(h, customer, name="Ana Gil Ruiz", tax_id="12345678-z", address="Calle 1")
        stale = _edit(h, customer, name="Otro Nombre")
        reread = h.client.get(f"/api/customers/{customer['id']}").json()

    assert edited.status_code == 200, edited.text
    assert edited.json() == {
        "id": customer["id"],
        "name": "Ana Gil Ruiz",
        "tax_id": "12345678Z",
        "address": "Calle 1",
        "lock_version": customer["lock_version"] + 1,
    }
    _problem(stale, 409, "datos-modificados")
    assert reread == edited.json()


@pytest.mark.req("RN-F-06")
def test_editar_con_un_nif_repetido_o_un_dato_no_valido_no_guarda_nada():
    with harness() as h:
        _logged_in(h)
        _customer(h, "Beatriz Sanz", "12345678Z")
        customer = _customer(h)
        duplicate = _edit(h, customer, tax_id="12345678Z")
        bad_tax_id = _edit(h, customer, tax_id="12345678A")
        blank = _edit(h, customer, name="  ")
        missing_field = h.put(
            f"/api/customers/{customer['id']}", {"name": "Ana", "lock_version": 0}
        )
        reread = h.client.get(f"/api/customers/{customer['id']}").json()

    _problem(duplicate, 409, "cliente-con-nif-repetido")
    # Se dice que otro lo tiene, sin su nombre.
    assert "Beatriz" not in duplicate.text
    _problem(bad_tax_id, 422, "nif-no-valido")
    _problem(blank, 422, "cliente-no-valido")
    assert missing_field.status_code == 422
    assert reread == customer


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_un_cliente_de_otra_cuenta_no_se_lee_ni_se_edita():
    with harness() as h:
        _logged_in(h, OTHER_EMAIL)
        foreign = _customer(h)
        _logged_in(h)
        answers = [
            h.client.get(f"/api/customers/{foreign['id']}"),
            _edit(h, foreign, name="Robado"),
            h.client.get(f"/api/customers/{uuid4()}"),
            _edit(h, {**foreign, "id": str(uuid4())}),
        ]

    for answer in answers:
        _problem(answer, 404, "no-encontrado")


@pytest.mark.req("RN-12")
def test_sin_suscripcion_el_cliente_se_lee_pero_no_se_edita():
    with harness() as h:
        _logged_in(h)
        customer = _customer(h)
        tenant_id = h.client.get("/api/auth/me").json()["tenant_id"]
        h.subscriptions.deactivate(TenantId(UUID(tenant_id)))
        read = h.client.get(f"/api/customers/{customer['id']}")
        write = _edit(h, customer, name="Otro")

    assert read.status_code == 200
    _problem(write, 403, "suscripcion-inactiva")
