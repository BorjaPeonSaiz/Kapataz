"""La ficha de un proveedor por la API (RF-CM-02, S9b-21, ``docs/11`` §6.3).

Los casos, también contra PostgreSQL, en
``tests/integration/documents/test_gestion_de_proveedores.py``.
"""

from datetime import timedelta

import pytest

from kapataz.application.ports.ingestion import ExtractedDocument
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.documents_api_support import (
    log_in,
    model_supplier_extraction,
    process,
    switch_to,
    upload_one,
)
from tests.support import harness
from tests.unit.domain.document_factories import CUSTOMER_NIF, SUPPLIER_NIF, ok, party

pytestmark = pytest.mark.req("RF-CM-02")

EMAIL = "proveedores@example.com"
OTHER_EMAIL = "proveedores-otra@example.com"
UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"


def _bought_from(h, tenant_id, name="Suministros Ejemplo", tax_id=SUPPLIER_NIF, number="F-1"):
    """El proveedor de una compra recién aprobada, con su ficha, y su documento."""
    h.clock.advance(timedelta(minutes=1))
    document_id = upload_one(h)
    extraction = model_supplier_extraction(issuer=party(name, tax_id), number=ok(number))
    process(h, tenant_id, document_id, outcome=ExtractedDocument(extraction))
    approved = h.post(f"/api/documents/{document_id}/approve", {})
    assert approved.status_code == 200, approved.text
    return _sheet(h, approved.json()["supplier"]["id"]), document_id


def _sheet(h, supplier_id):
    response = h.client.get(f"/api/suppliers/{supplier_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _edit(h, supplier, **changes):
    body = {key: supplier[key] for key in ("name", "tax_id", "address", "lock_version")}
    return h.put(f"/api/suppliers/{supplier['id']}", {**body, **changes})


def _merge(h, kept, absorbed):
    body = {
        "absorbed_id": absorbed["id"],
        "lock_version": kept["lock_version"],
        "absorbed_lock_version": absorbed["lock_version"],
    }
    return h.post(f"/api/suppliers/{kept['id']}/merge", body)


def _delete(h, supplier):
    return h.delete(f"/api/suppliers/{supplier['id']}?lock_version={supplier['lock_version']}")


def _problem(response):
    return response.status_code, response.json()["type"]


def test_corregir_un_proveedor_con_un_nif_extranjero_escrito_con_espacios():
    with harness() as h:
        supplier, document_id = _bought_from(h, log_in(h, EMAIL))
        saved = _edit(
            h, supplier, name="Fournitures", tax_id="fr 12-345678901", address="Rue Mayor 1"
        )
        listed = h.client.get("/api/purchases").json()["items"]
        document = h.client.get(f"/api/documents/{document_id}").json()

    assert supplier["purchase_count"] == 1
    assert saved.status_code == 200, saved.text
    assert saved.json() == {
        "id": supplier["id"],
        "name": "Fournitures",
        "tax_id": "FR12345678901",
        "address": "Rue Mayor 1",
        "lock_version": 1,
        "purchase_count": 1,
    }
    assert [item["supplier"]["name"] for item in listed] == ["Fournitures"]
    # El documento conserva lo impreso.
    assert document["extraction"]["values"]["issuer"]["name"] == "Suministros Ejemplo"


def test_los_datos_que_no_valen_no_se_guardan():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        supplier, _ = _bought_from(h, tenant_id)
        other, _ = _bought_from(h, tenant_id, "Otro Almacén", CUSTOMER_NIF, "F-2")
        answers = [
            _problem(_edit(h, supplier, **changes))
            for changes in (
                {"name": "   "},
                {"tax_id": "¿?"},
                {"tax_id": other["tax_id"]},
                {"lock_version": 1},
                {"name": "a\x00b"},
                {"address": "a\x00b"},
            )
        ]
        after = _sheet(h, supplier["id"])

    assert answers[:4] == [
        (422, "/problemas/proveedor-no-valido"),
        (422, "/problemas/nif-no-valido"),
        (409, "/problemas/proveedor-con-nif-repetido"),
        (409, "/problemas/datos-modificados"),
    ]
    assert [status for status, _ in answers[4:]] == [422, 422]
    assert after == supplier


def test_con_compras_no_se_borra_pero_se_fusiona():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        kept, _ = _bought_from(h, tenant_id)
        absorbed, document_id = _bought_from(h, tenant_id, "Sum. Ejemplo", CUSTOMER_NIF, "F-2")
        refused = _delete(h, absorbed)
        merged = _merge(h, kept, absorbed)
        again = _merge(h, merged.json(), absorbed)
        itself = _merge(h, merged.json(), merged.json())
        gone = h.client.get(f"/api/suppliers/{absorbed['id']}")
        document = h.client.get(f"/api/documents/{document_id}").json()

    assert _problem(refused) == (409, "/problemas/proveedor-con-compras")
    assert merged.status_code == 200, merged.text
    assert merged.json() == {**kept, "lock_version": 1, "purchase_count": 2}
    # El que falta es un dato del cuerpo, no el recurso de la ruta.
    assert _problem(again) == (422, "/problemas/proveedor-no-encontrado")
    assert _problem(itself) == (422, "/problemas/fusion-no-valida")
    assert gone.status_code == 404
    assert document["supplier"]["id"] == kept["id"]


@pytest.mark.req("RN-08")
def test_al_excluir_su_unica_compra_el_proveedor_se_puede_borrar():
    with harness() as h:
        supplier, document_id = _bought_from(h, log_in(h, EMAIL))
        h.post(f"/api/documents/{document_id}/exclude")
        empty = _sheet(h, supplier["id"])
        deleted = _delete(h, empty)
        twice = _delete(h, empty)
        found = h.client.get("/api/suppliers").json()["items"]

    assert empty["purchase_count"] == 0
    assert (deleted.status_code, twice.status_code) == (204, 404)
    assert found == []


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_los_proveedores_de_otra_cuenta_responden_como_los_que_no_existen():
    with harness() as h:
        theirs, _ = _bought_from(h, log_in(h, EMAIL))
        mine, _ = _bought_from(h, switch_to(h, OTHER_EMAIL))
        answers = [
            [
                h.client.get(f"/api/suppliers/{supplier['id']}"),
                _edit(h, supplier, name="Robado"),
                _delete(h, supplier),
                _merge(h, supplier, mine),
                _merge(h, mine, supplier),
            ]
            for supplier in (theirs, {**theirs, "id": UNKNOWN_ID})
        ]
        untouched = _sheet(h, mine["id"])

    foreign, missing = ([_problem(response) for response in responses] for responses in answers)
    assert foreign == missing
    assert [status for status, _ in foreign] == [404, 404, 404, 404, 422]
    assert untouched == mine


@pytest.mark.req("RN-12")
def test_sin_suscripcion_la_ficha_se_ve_y_no_se_cambia():
    subscriptions = FakeSubscriptions()
    with harness(subscriptions=subscriptions) as h:
        tenant_id = log_in(h, EMAIL)
        supplier, _ = _bought_from(h, tenant_id)
        other, _ = _bought_from(h, tenant_id, "Otro Almacén", CUSTOMER_NIF, "F-2")
        subscriptions.deactivate(tenant_id)
        answers = [
            _problem(response)
            for response in (
                _edit(h, supplier, name="Otro"),
                _merge(h, supplier, other),
                _delete(h, supplier),
            )
        ]
        after = _sheet(h, supplier["id"])

    assert answers == [(403, "/problemas/suscripcion-inactiva")] * 3
    assert after == supplier


@pytest.mark.req("RNF-01")
def test_la_ficha_no_deja_datos_del_proveedor_en_los_logs(captured_logs):
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        supplier, _ = _bought_from(h, tenant_id)
        other, _ = _bought_from(h, tenant_id, "Otro Almacén", CUSTOMER_NIF, "F-2")
        edited = _edit(h, supplier, address="Calle Secreta 7").json()
        _edit(h, edited, tax_id=CUSTOMER_NIF)
        _delete(h, edited)
        _merge(h, edited, other)
    output = captured_logs.getvalue()
    for use_case in ("update_supplier", "merge_suppliers", "delete_supplier"):
        assert use_case in output
    for secret in ("Suministros", "Almacén", "Secreta", SUPPLIER_NIF, CUSTOMER_NIF):
        assert secret not in output
