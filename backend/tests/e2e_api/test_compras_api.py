"""Compras por la API, con la unidad de trabajo en memoria (RF-CM-01, RF-CM-02, RN-14).

Lo mismo contra PostgreSQL, en ``tests/integration/documents/test_compras_confirmadas.py``.
"""

import asyncio
from dataclasses import replace
from datetime import date, timedelta

import pytest

from kapataz.api.schemas.purchases import cursor_text
from kapataz.application.ports.ingestion import DiscardAsOther, ExtractedDocument
from kapataz.application.ports.purchases import PurchaseCursor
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
    money,
    none,
    ok,
    party,
    vat_row,
)

EMAIL = "compras@example.com"
OTHER_EMAIL = "compras-otra@example.com"
UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"


def _clear_professional_tax_id(h, tenant_id):
    async def clear():
        async with h.uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.professional.save(replace(await uow.professional.get(), tax_id=None))
            await uow.commit()

    asyncio.run(clear())


def _purchase_in_review(h, tenant_id, kind=DocumentKind.SUPPLIER_INVOICE, **changes):
    # Cada documento, más tarde que el anterior: avisa el segundo de dos iguales.
    h.clock.advance(timedelta(minutes=1))
    document_id = upload_one(h)
    outcome = ExtractedDocument(model_supplier_extraction(kind, **changes))
    process(h, tenant_id, document_id, outcome=outcome)
    return document_id


def _detail(h, document_id):
    response = h.client.get(f"/api/documents/{document_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _shown(h, document_id):
    """La extracción que enseña la tarjeta del listado."""
    items = h.client.get("/api/documents").json()["items"]
    return next(d["card"]["extraction_id"] for d in items if d["id"] == document_id)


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
        second = _purchase_in_review(h, tenant_id, issuer=renamed, number=ok("F-2"))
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
        (422, "/problemas/parte-no-corresponde"),
        (422, "/problemas/parte-no-corresponde"),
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


@pytest.mark.req("RN-14")
def test_una_compra_rescatada_como_factura_propia_no_se_aprueba():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id, outcome=DiscardAsOther(OtherDocumentKind.UNKNOWN))
        h.post(f"/api/documents/{document_id}/reclassify", {"kind": "factura"})
        as_own = replace(model_supplier_extraction(), kind=DocumentKind.INVOICE)
        process(h, tenant_id, document_id, outcome=ExtractedDocument(as_own))
        detail = _detail(h, document_id)
        refused = _approve(h, document_id, acknowledged=["emisor_dudoso"])

    assert detail["status"] == "needs_review"
    assert [reason["code"] for reason in detail["review_reasons"]] == ["emisor_dudoso"]
    assert refused.status_code == 409
    assert h.memory_uow.state.historical == {}


@pytest.mark.req("RN-14")
def test_cambiar_mi_nif_vuelve_dudoso_lo_que_estaba_listo():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _purchase_in_review(h, tenant_id)
        before = _detail(h, document_id)["status"]
        _clear_professional_tax_id(h, tenant_id)
        after = _detail(h, document_id)["status"]
        refused = _approve(h, document_id)

    assert (before, after, refused.status_code) == ("ready", "needs_review", 409)


@pytest.mark.req("RF-CM-02")
def test_buscar_un_proveedor_con_un_caracter_nulo_es_un_422():
    with harness() as h:
        log_in(h, EMAIL)
        response = h.client.get("/api/suppliers", params={"q": "a\x00b"})
    assert response.status_code == 422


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


# -------------------------------------------- posible duplicado y confirmación rápida


@pytest.mark.req("RF-IN-05")
def test_la_misma_factura_en_otro_fichero_avisa_y_se_acepta_que_no_es_la_misma():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        first = _purchase_in_review(h, tenant_id)
        second = _purchase_in_review(h, tenant_id)
        waiting = [_detail(h, document_id) for document_id in (first, second)]
        listed = {d["id"]: d for d in h.client.get("/api/documents").json()["items"]}
        _approve(h, first)
        blocked = _approve(h, second)
        accepted = _approve(h, second, acknowledged=["posible_duplicado"])

    # De los dos sin aprobar avisa el que se subió después.
    assert [(d["status"], d["duplicate_of"]) for d in waiting] == [
        ("ready", None),
        ("needs_review", first),
    ]
    [reason] = waiting[1]["review_reasons"]
    assert (reason["code"], reason["severity"]) == ("posible_duplicado", "needs_acknowledgment")
    assert (listed[second]["review_reason_count"], listed[second]["quick_confirm"]) == (1, False)
    assert blocked.status_code == 409
    [pending] = blocked.json()["pending_reasons"]
    assert pending["code"] == "posible_duplicado"
    assert accepted.status_code == 200, accepted.text


@pytest.mark.req("RF-IN-05")
def test_excluir_el_otro_o_corregir_el_numero_quita_el_aviso():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        first, second = (_purchase_in_review(h, tenant_id) for _ in range(2))
        values = _detail(h, second)["extraction"]["values"]
        renumbered = h.put(
            f"/api/documents/{second}/extraction", {**values, "number": "2025-0099"}
        ).json()
        again = h.put(f"/api/documents/{second}/extraction", values).json()
        h.post(f"/api/documents/{first}/exclude")
        alone = _detail(h, second)
        approved = _approve(h, second)
        reopened = h.post(f"/api/documents/{first}/reopen").json()

    assert (renumbered["status"], renumbered["duplicate_of"]) == ("ready", None)
    assert (again["status"], again["duplicate_of"]) == ("needs_review", first)
    assert (alone["status"], alone["duplicate_of"]) == ("ready", None)
    assert approved.status_code == 200, approved.text
    # El aprobado manda, aunque se subiera después.
    assert (reopened["status"], reopened["duplicate_of"]) == ("needs_review", second)


@pytest.mark.req("RF-IN-05")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_la_misma_factura_en_otra_cuenta_no_es_un_duplicado():
    with harness() as h:
        _approve(h, _purchase_in_review(h, log_in(h, EMAIL)))
        mine = _purchase_in_review(h, switch_to(h, OTHER_EMAIL))
        detail = _detail(h, mine)
    assert (detail["status"], detail["duplicate_of"]) == ("ready", None)


@pytest.mark.req("RF-IN-06")
def test_un_pdf_sin_avisos_se_confirma_desde_su_tarjeta():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _purchase_in_review(h, tenant_id)
        [listed] = h.client.get("/api/documents").json()["items"]
        confirmed = _approve(h, document_id, quick_extraction_id=listed["card"]["extraction_id"])
        pending = upload_one(h)
        unread = _detail(h, pending)

    assert listed["quick_confirm"] is True
    assert listed["card"] == {
        "extraction_id": listed["card"]["extraction_id"],
        "issuer": "Suministros Ejemplo",
        "number": "2025-0042",
        "issue_date": "2025-03-14",
        "total": "1210.00",
    }
    assert confirmed.status_code == 200, confirmed.text
    assert (confirmed.json()["status"], confirmed.json()["quick_confirm"]) == ("approved", False)
    assert (unread["card"], unread["quick_confirm"]) == (None, False)


@pytest.mark.req("RF-IN-06")
def test_con_un_aviso_no_se_confirma_rapido_aunque_se_acepte():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        wrong = _purchase_in_review(h, tenant_id, total=ok(money("1300.00")), amount_due=none())
        refused = _approve(
            h, wrong, quick_extraction_id=_shown(h, wrong), acknowledged=["total_no_cuadra"]
        )
        still = _detail(h, wrong)["status"]
        # Dejó de admitirla en otra pestaña: otro igual se aprobó mientras tanto.
        first, second = (_purchase_in_review(h, tenant_id, number=ok("F-9")) for _ in range(2))
        shown = _shown(h, first)
        _approve(h, second, acknowledged=["posible_duplicado"])
        changed = _approve(h, first, quick_extraction_id=shown)

    for response in (refused, changed):
        assert response.status_code == 409
        assert response.json()["type"] == "/problemas/confirmacion-rapida-no-admitida"
    assert still == "needs_review"


@pytest.mark.req("RF-IN-06")
@pytest.mark.req("RN-14")
def test_confirmar_rapido_solo_vale_para_los_datos_que_se_han_visto():
    # S9b-23: corregido en otra pestaña, sigue sin avisos, pero no es lo que se vio.
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _purchase_in_review(h, tenant_id)
        shown = _shown(h, document_id)
        values = _detail(h, document_id)["extraction"]["values"]
        h.put(f"/api/documents/{document_id}/extraction", {**values, "number": "2025-0099"})
        refused = _approve(h, document_id, quick_extraction_id=shown)
        after = _detail(h, document_id)
        confirmed = _approve(h, document_id, quick_extraction_id=_shown(h, document_id))

    assert refused.status_code == 409
    assert refused.json()["type"] == "/problemas/confirmacion-rapida-no-admitida"
    assert (after["status"], after["quick_confirm"]) == ("ready", True)
    assert confirmed.status_code == 200, confirmed.text


@pytest.mark.req("RF-IN-06")
@pytest.mark.req("RF-IN-08")
def test_un_presupuesto_propio_sin_nif_del_cliente_se_aprueba_solo_desde_la_revision():
    # S9b-32: desde la tarjeta crearía un cliente sin que se vea.
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        quote = model_extraction(kind=DocumentKind.QUOTE, customer=party("Marta Ruiz", None))
        process(h, tenant_id, document_id, outcome=ExtractedDocument(quote))
        [listed] = h.client.get("/api/documents").json()["items"]
        refused = _approve(h, document_id, quick_extraction_id=listed["card"]["extraction_id"])
        customers = len(h.memory_uow.state.customers)
        approved = _approve(h, document_id)

    assert (listed["status"], listed["quick_confirm"]) == ("ready", False)
    assert (refused.status_code, refused.json()["type"]) == (
        409,
        "/problemas/confirmacion-rapida-no-admitida",
    )
    assert customers == 0
    assert approved.status_code == 200, approved.text


@pytest.mark.req("RF-CM-01")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_el_listado_de_documentos_se_filtra_por_clase_en_cualquier_estado():
    suppliers = [kind.value for kind in DocumentKind if kind.is_supplier]
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        waiting = _purchase_in_review(h, tenant_id)
        approved = _purchase_in_review(h, tenant_id, number=ok("F-2"))
        _approve(h, approved)
        own = upload_one(h)
        process(h, tenant_id, own, outcome=ExtractedDocument(model_extraction()))
        unread = upload_one(h)

        def ids(**params):
            response = h.client.get("/api/documents", params=params)
            assert response.status_code == 200, response.text
            return {d["id"] for d in response.json()["items"]}

        bought = ids(kind=suppliers)
        both = ids(kind=suppliers, status="approved")
        everything = ids()
        wrong = h.client.get("/api/documents", params={"kind": "tique"})
        switch_to(h, OTHER_EMAIL)
        foreign = ids(kind=suppliers)

    assert bought == {waiting, approved}
    assert both == {approved}
    assert everything == {waiting, approved, own, unread}
    assert wrong.status_code == 422
    assert foreign == set()


# ------------------------------------------------------------ listado de compras y proveedores


def _purchases(h, **params):
    response = h.client.get("/api/purchases", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _buy(h, tenant_id, number, day, kind=DocumentKind.SUPPLIER_INVOICE, **changes):
    changes = {"number": ok(number), "issue_date": ok(date(2026, 3, day)), **changes}
    approved = _approve(h, _purchase_in_review(h, tenant_id, kind, **changes))
    assert approved.status_code == 200, approved.text
    return approved.json()


def _credit_note(h, tenant_id, number, day):
    return _buy(
        h,
        tenant_id,
        number,
        day,
        lines=(ext_line("Devolución de cable", "1", "-100.00", "-100.00"),),
        vat_breakdown=(vat_row("21", "-100.00", "-21.00"),),
        total=ok(money("-121.00")),
        amount_due=ok(money("-121.00")),
    )


@pytest.mark.req("RF-CM-01")
@pytest.mark.req("RN-16")
def test_el_listado_va_por_fecha_y_su_total_solo_suma_facturas_con_los_abonos_restando():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        invoice = _buy(h, tenant_id, "F-1", 1)
        _buy(h, tenant_id, "A-1", 2, DocumentKind.SUPPLIER_DELIVERY_NOTE)
        credit = _credit_note(h, tenant_id, "AB-1", 3)
        page = _purchases(h)
        notes = _purchases(h, kind="delivery_note")

    assert [(i["number"], i["kind"], i["is_credit_note"]) for i in page["items"]] == [
        ("AB-1", "invoice", True),
        ("A-1", "delivery_note", False),
        ("F-1", "invoice", False),
    ]
    last = page["items"][-1]
    assert (last["document_id"], last["issue_date"], last["printed_total"]) == (
        invoice["id"],
        "2026-03-01",
        "1210.00",
    )
    assert last["supplier"] == {"id": credit["supplier"]["id"], "name": "Suministros Ejemplo"}
    totals = {"base": "900.00", "tax": "189.00", "total": "1089.00", "invoice_count": 2}
    assert page["totals"] == totals
    # La clase filtra las filas, no lo comprado en el periodo.
    assert [i["number"] for i in notes["items"]] == ["A-1"]
    assert notes["totals"] == totals


@pytest.mark.req("RF-CM-01")
def test_se_filtra_por_proveedor_y_periodo_y_se_pagina():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        for day in (1, 2, 3):
            _buy(h, tenant_id, f"F-{day}", day)
        other = _buy(h, tenant_id, "O-1", 2, issuer=party("Otro Almacén", CUSTOMER_NIF))
        mine = _purchases(h, supplier_id=other["supplier"]["id"])
        period = _purchases(h, **{"from": "2026-03-02", "to": "2026-03-02"})
        first = _purchases(h, limit=3)
        second = _purchases(h, limit=3, cursor=first["next_cursor"])
        empty = _purchases(h, **{"from": "2020-01-01", "to": "2020-12-31"})

    assert [i["number"] for i in mine["items"]] == ["O-1"]
    assert mine["totals"]["invoice_count"] == 1
    assert {i["number"] for i in period["items"]} == {"F-2", "O-1"}
    numbers = [i["number"] for i in first["items"] + second["items"]]
    assert (numbers[0], numbers[-1], set(numbers)) == ("F-3", "F-1", {"F-1", "F-2", "F-3", "O-1"})
    assert len(numbers) == 4
    # El total no se repite en las páginas siguientes.
    assert (second["next_cursor"], second["totals"]) == (None, None)
    assert first["totals"]["invoice_count"] == 4
    assert empty == {
        "items": [],
        "next_cursor": None,
        "totals": {"base": "0.00", "tax": "0.00", "total": "0.00", "invoice_count": 0},
    }


@pytest.mark.req("RF-CM-01")
@pytest.mark.parametrize(
    ("params", "slug"),
    [
        ({"from": "2026-03-02"}, "periodo-no-valido"),
        ({"from": "2026-03-02", "to": "2026-03-01"}, "periodo-no-valido"),
        ({"cursor": "no-es-un-cursor"}, "cursor-no-valido"),
        ({"kind": "factura"}, "datos-no-validos"),
    ],
)
def test_un_filtro_que_no_vale_se_rechaza(params, slug):
    with harness() as h:
        log_in(h, EMAIL)
        response = h.client.get("/api/purchases", params=params)
    assert response.status_code == 422
    assert response.json()["type"] == f"/problemas/{slug}"


@pytest.mark.req("RF-CM-02")
def test_los_proveedores_se_buscan_por_nombre_o_por_nif():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        _buy(h, tenant_id, "F-1", 1)
        _buy(h, tenant_id, "O-1", 1, issuer=party("Otro Almacén", CUSTOMER_NIF))

        def names(**params):
            response = h.client.get("/api/suppliers", params=params)
            assert response.status_code == 200, response.text
            return [item["name"] for item in response.json()["items"]]

        found = [
            names(),
            names(q="ALMACEN"),
            names(q=f"es {SUPPLIER_NIF[:1]}-{SUPPLIER_NIF[1:]}"),
            names(q="100%"),
        ]
        too_long = h.client.get("/api/suppliers", params={"q": "x" * 121})

    assert found == [
        ["Otro Almacén", "Suministros Ejemplo"],
        ["Otro Almacén"],
        ["Suministros Ejemplo"],
        [],
    ]
    assert too_long.status_code == 422


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_las_compras_y_los_proveedores_de_otra_cuenta_no_salen():
    with harness() as h:
        theirs = _buy(h, log_in(h, EMAIL), "F-1", 1)
        [row] = _purchases(h)["items"]
        cursor = cursor_text(PurchaseCursor(date(2027, 1, 1), row["id"]))
        switch_to(h, OTHER_EMAIL)
        pages = [
            _purchases(h),
            _purchases(h, supplier_id=theirs["supplier"]["id"]),
            _purchases(h, cursor=cursor),
        ]
        suppliers = h.client.get("/api/suppliers", params={"q": SUPPLIER_NIF}).json()["items"]
    assert [page["items"] for page in pages] == [[], [], []]
    assert pages[0]["totals"]["invoice_count"] == pages[1]["totals"]["invoice_count"] == 0
    assert suppliers == []


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize("path", ["/api/purchases", "/api/suppliers"])
def test_sin_sesion_no_se_ven_compras_ni_proveedores(path):
    with harness() as h:
        response = h.client.get(path)
    assert (response.status_code, response.json()["type"]) == (401, "/problemas/no-autenticado")
