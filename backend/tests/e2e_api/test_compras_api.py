"""Compras por la API, con la unidad de trabajo en memoria (RF-CM-01, RF-CM-02, RN-14).

Lo mismo contra PostgreSQL, en ``tests/integration/documents/test_compras_confirmadas.py``.
"""

from dataclasses import replace

import pytest

from kapataz.application.ports.ingestion import DiscardAsOther, ExtractedDocument
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.source_document import OtherDocumentKind
from tests.documents_api_support import (
    log_in,
    model_extraction,
    model_supplier_extraction,
    process,
    switch_to,
    upload_one,
)
from tests.support import harness
from tests.unit.domain.document_factories import (
    CUSTOMER_NIF,
    ISSUER,
    SUPPLIER,
    SUPPLIER_NIF,
    ext_line,
    none,
    ok,
    party,
)

EMAIL = "compras@example.com"
OTHER_EMAIL = "compras-otra@example.com"
UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"


def _purchase_in_review(h, tenant_id, kind=DocumentKind.SUPPLIER_INVOICE, **changes):
    document_id = upload_one(h)
    outcome = ExtractedDocument(model_supplier_extraction(kind, **changes))
    process(h, tenant_id, document_id, outcome=outcome)
    return document_id


def _detail(h, document_id):
    response = h.client.get(f"/api/documents/{document_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _approve(h, document_id, **body):
    return h.post(f"/api/documents/{document_id}/approve", body)


@pytest.mark.req("RF-CM-01")
@pytest.mark.req("RN-14")
@pytest.mark.parametrize("kind", [kind for kind in DocumentKind if kind.is_supplier])
def test_aprobar_un_documento_de_un_proveedor_guarda_una_compra_y_ninguna_venta(kind):
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _purchase_in_review(h, tenant_id, kind)
        review = _detail(h, document_id)
        approved = _approve(h, document_id)
        state = h.memory_uow.state

        assert (review["kind"], review["status"], review["issuer_doubt"]) == (
            kind.value,
            "ready",
            None,
        )
        assert approved.status_code == 200, approved.text
        body = approved.json()
        assert body["customer"] is None
        assert (body["supplier"]["name"], body["supplier"]["tax_id"]) == (
            "Suministros Ejemplo",
            SUPPLIER_NIF,
        )
        assert _detail(h, document_id)["supplier"] == body["supplier"]
        assert (len(state.purchases), len(state.suppliers)) == (1, 1)
        # Ni histórico, ni cliente, ni búsqueda de trabajos parecidos.
        assert (len(state.historical), len(state.customers), len(state.queued_indexing)) == (
            0,
            0,
            0,
        )


@pytest.mark.req("RF-CM-02")
def test_la_segunda_compra_se_enlaza_con_el_proveedor_del_mismo_nif():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        first = _approve(h, _purchase_in_review(h, tenant_id)).json()["supplier"]
        renamed = party("Suministros Ejemplo, S. A.", SUPPLIER_NIF)
        second = _purchase_in_review(h, tenant_id, issuer=renamed)
        proposal = h.client.get(f"/api/documents/{second}/supplier-candidates").json()
        linked = _approve(h, second).json()["supplier"]

    assert proposal == {"same_tax_id": first, "similar": []}
    assert linked == first


@pytest.mark.req("RF-CM-02")
def test_un_proveedor_parecido_sin_nif_se_propone_y_se_enlaza_solo_si_se_elige():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        # Sin NIF es de emisor dudoso: el usuario elige la clase al corregirlo.
        first = _purchase_in_review(h, tenant_id, issuer=party("Suministros Ejemplo", None))
        values = _detail(h, first)["extraction"]["values"]
        h.put(f"/api/documents/{first}/extraction", {**values, "kind": "factura_proveedor"})
        without_tax_id = _approve(h, first).json()["supplier"]

        second = _purchase_in_review(h, tenant_id)
        proposal = h.client.get(f"/api/documents/{second}/supplier-candidates").json()
        linked = _approve(h, second, supplier_id=without_tax_id["id"]).json()["supplier"]

    assert without_tax_id["tax_id"] is None
    assert proposal == {"same_tax_id": None, "similar": [without_tax_id]}
    assert linked == without_tax_id


@pytest.mark.req("RF-CM-02")
def test_un_proveedor_que_no_vale_no_se_puede_elegir():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        other = _approve(
            h, _purchase_in_review(h, tenant_id, issuer=party("Otro Almacén", CUSTOMER_NIF))
        ).json()["supplier"]
        document_id = _purchase_in_review(h, tenant_id)
        mismatch = _approve(h, document_id, supplier_id=other["id"])
        unknown = _approve(h, document_id, supplier_id=UNKNOWN_ID)
        as_customer = _approve(h, document_id, customer_id=UNKNOWN_ID)
        own = upload_one(h)
        process(h, tenant_id, own, outcome=ExtractedDocument(model_extraction()))
        own_as_purchase = _approve(h, own, supplier_id=other["id"])
        purchases = len(h.memory_uow.state.purchases)

    assert [
        (response.status_code, response.json()["type"])
        for response in (mismatch, unknown, as_customer, own_as_purchase)
    ] == [
        (409, "/problemas/proveedor-no-coincide"),
        (422, "/problemas/proveedor-no-encontrado"),
        (409, "/problemas/cliente-no-coincide"),
        (409, "/problemas/proveedor-no-coincide"),
    ]
    assert purchases == 1


@pytest.mark.req("RN-14")
def test_un_emisor_dudoso_no_se_aprueba_hasta_elegir_la_clase():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        # El clasificador da por propia la factura de un proveedor.
        as_own = replace(model_extraction(customer=ISSUER), issuer=SUPPLIER)
        outcome = ExtractedDocument(as_own)
        process(h, tenant_id, document_id, outcome=outcome)
        review = _detail(h, document_id)
        blocked = _approve(h, document_id, acknowledged=["emisor_dudoso"])
        listed = h.client.get("/api/documents").json()["items"]

        values = review["extraction"]["values"]
        corrected = h.put(
            f"/api/documents/{document_id}/extraction", {**values, "kind": "factura_proveedor"}
        )
        approved = _approve(h, document_id)
        state = h.memory_uow.state
        saved = (len(state.purchases), len(state.historical))

    assert (review["kind"], review["issuer_doubt"]) == ("factura", "issuer_is_not_professional")
    [reason] = review["review_reasons"]
    assert (reason["code"], reason["severity"]) == ("emisor_dudoso", "blocking")
    assert [item["review_reason_count"] for item in listed] == [1]
    assert blocked.status_code == 409
    assert corrected.status_code == 200, corrected.text
    assert (corrected.json()["kind"], corrected.json()["status"]) == ("factura_proveedor", "ready")
    assert approved.status_code == 200, approved.text
    assert saved == (1, 0)


@pytest.mark.req("RN-14")
def test_sin_nif_en_mis_datos_el_documento_queda_dudoso():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(
            h,
            tenant_id,
            document_id,
            outcome=ExtractedDocument(model_supplier_extraction()),
            with_professional=False,
        )
        review = _detail(h, document_id)
    assert (review["status"], review["issuer_doubt"]) == ("needs_review", "no_professional_tax_id")


@pytest.mark.req("RF-IN-06")
def test_se_corrigen_la_referencia_y_el_precio_con_cuatro_decimales():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _purchase_in_review(
            h,
            tenant_id,
            DocumentKind.SUPPLIER_DELIVERY_NOTE,
            lines=(ext_line("Cable", "1000", None, None, unit="m"),),
            vat_breakdown=(),
            total=none(),
            amount_due=none(),
        )
        values = _detail(h, document_id)["extraction"]["values"]
        values["lines"][0] |= {"unit_price": "0.1234", "item_reference": " CAB-25 "}
        corrected = h.put(f"/api/documents/{document_id}/extraction", values)
        # Como propio, ese precio no cabe en el histórico.
        as_own = h.put(f"/api/documents/{document_id}/extraction", {**values, "kind": "factura"})
        _approve(h, document_id)
        [purchase] = h.memory_uow.state.purchases.values()

    assert corrected.status_code == 200, corrected.text
    line = corrected.json()["extraction"]["values"]["lines"][0]
    assert (line["unit_price"], line["item_reference"]) == ("0.1234", "CAB-25")
    assert as_own.status_code == 422
    assert str(purchase.lines[0].unit_price) == "0.1234"


@pytest.mark.req("RN-08")
def test_excluir_una_compra_la_retira_y_reabrir_la_devuelve_a_revision():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _purchase_in_review(h, tenant_id)
        _approve(h, document_id)
        excluded = h.post(f"/api/documents/{document_id}/exclude")
        after_exclude = len(h.memory_uow.state.purchases)
        reopened = h.post(f"/api/documents/{document_id}/reopen")
        again = _approve(h, document_id)
        state = h.memory_uow.state

        assert (excluded.status_code, after_exclude) == (200, 0)
        assert excluded.json()["supplier"] is None
        assert reopened.json()["status"] == "ready"
        assert again.status_code == 200, again.text
        # El mismo proveedor, no otro.
        assert (len(state.purchases), len(state.suppliers)) == (1, 1)


@pytest.mark.req("RF-IN-02")
def test_un_descartado_se_rescata_como_documento_de_un_proveedor():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id, outcome=DiscardAsOther(OtherDocumentKind.UNKNOWN))
        rescued = h.post(f"/api/documents/{document_id}/reclassify", {"kind": "albaran_proveedor"})
        note = model_supplier_extraction(DocumentKind.SUPPLIER_DELIVERY_NOTE, number=ok("A-1"))
        process(h, tenant_id, document_id, outcome=ExtractedDocument(note))
        approved = _approve(h, document_id)

    assert rescued.status_code == 200, rescued.text
    assert approved.json()["kind"] == "albaran_proveedor"


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_los_proveedores_de_otra_cuenta_no_existen():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _purchase_in_review(h, tenant_id)
        theirs = _approve(h, document_id).json()["supplier"]

        other_tenant = switch_to(h, OTHER_EMAIL)
        foreign = h.client.get(f"/api/documents/{document_id}/supplier-candidates")
        missing = h.client.get(f"/api/documents/{UNKNOWN_ID}/supplier-candidates")
        mine = _purchase_in_review(h, other_tenant)
        proposal = h.client.get(f"/api/documents/{mine}/supplier-candidates").json()
        chosen = _approve(h, mine, supplier_id=theirs["id"])

    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["type"] == missing.json()["type"]
    # El mismo NIF en la otra cuenta no se propone ni se puede elegir.
    assert proposal == {"same_tax_id": None, "similar": []}
    assert (chosen.status_code, chosen.json()["type"]) == (
        422,
        "/problemas/proveedor-no-encontrado",
    )


@pytest.mark.req("RF-CM-02")
def test_un_documento_propio_o_sin_leer_no_propone_proveedores():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        _approve(h, _purchase_in_review(h, tenant_id))
        unread = upload_one(h)
        own = upload_one(h)
        process(h, tenant_id, own)
        proposals = [
            h.client.get(f"/api/documents/{document_id}/supplier-candidates").json()
            for document_id in (unread, own)
        ]
    assert proposals == [{"same_tax_id": None, "similar": []}] * 2


@pytest.mark.req("RNF-01")
def test_una_compra_no_deja_datos_del_proveedor_en_los_logs(captured_logs):
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _purchase_in_review(h, tenant_id)
        h.client.get(f"/api/documents/{document_id}/supplier-candidates")
        assert _approve(h, document_id).status_code == 200
        h.post(f"/api/documents/{document_id}/exclude")
    output = captured_logs.getvalue()
    assert "propose_suppliers" in output
    for secret in ("Suministros", SUPPLIER_NIF, "Raos"):
        assert secret not in output
