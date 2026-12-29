"""/api/documents con la unidad de trabajo en memoria (RF-IN-01 a RF-IN-09, RN-08, RN-10).

Subida, listado, detalle, PDF original, corrección, aprobación, exclusión,
reapertura, reintento y rescate, con el intérprete doble en lugar de Claude.
Las mismas rutas contra PostgreSQL, en ``tests/integration/documents/test_api_ingesta.py``.
"""

import json
from urllib.parse import quote

import pytest

from kapataz.api.csrf import CSRF_HEADER
from kapataz.api.errors import ApprovalBlockedProblem
from kapataz.application.ports.ingestion import (
    DiscardAsOther,
    ExtractedDocument,
    InterpretationFailedError,
)
from kapataz.application.use_cases.documents.import_documents import (
    MAX_FILES_PER_UPLOAD,
    MAX_PDF_BYTES,
)
from kapataz.domain.documents.source_document import FailureReason, OtherDocumentKind
from tests.documents_api_support import (
    PERSONAL_FILENAME,
    PERSONAL_NAME,
    PERSONAL_NIF,
    log_in,
    model_extraction,
    pdf_bytes,
    process,
    switch_to,
    upload_one,
)
from tests.support import harness
from tests.unit.domain.document_factories import party

EMAIL = "ingesta@example.com"
OTHER_EMAIL = "otra-cuenta@example.com"


def _back_to(h, email):
    """Vuelve a una cuenta que ya existe, sin registrarla otra vez."""
    assert h.post("/api/auth/logout").status_code == 204
    assert h.log_in(email).status_code == 204


def _detail(h, document_id):
    response = h.client.get(f"/api/documents/{document_id}")
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------- subida


@pytest.mark.req("RF-IN-01")
def test_subir_varios_pdf_los_da_de_alta_y_encola_su_ingesta():
    with harness() as h:
        log_in(h, EMAIL)
        response = h.upload(("Factura 1.pdf", pdf_bytes()), ("Presupuesto 2.pdf", pdf_bytes()))
        listed = h.client.get("/api/documents").json()

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["outcome"] for item in items] == ["imported", "imported"]
    assert [item["filename"] for item in items] == ["Factura 1.pdf", "Presupuesto 2.pdf"]
    assert {item["document"]["status"] for item in items} == {"uploaded"}
    assert {doc["id"] for doc in listed["items"]} == {item["document"]["id"] for item in items}
    assert listed["next_cursor"] is None
    assert len(h.memory_uow.state.queued) == 2


@pytest.mark.req("RF-IN-07")
def test_un_pdf_repetido_dice_que_documento_ya_estaba_y_no_lo_duplica():
    content = pdf_bytes()
    with harness() as h:
        log_in(h, EMAIL)
        first = upload_one(h, "Original.pdf", content)
        again = h.upload(("Copia con otro nombre.pdf", content)).json()["items"]
        listed = h.client.get("/api/documents").json()["items"]

    assert again == [
        {
            "outcome": "duplicate",
            "filename": "Copia con otro nombre.pdf",
            "existing_document_id": first,
            "existing_uploaded_at": "2026-11-12T09:00:00Z",
        }
    ]
    assert [doc["id"] for doc in listed] == [first]


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("A04")
def test_un_fichero_que_no_es_pdf_se_rechaza_por_su_contenido():
    with harness() as h:
        log_in(h, EMAIL)
        # El nombre y el tipo declarado dicen PDF; el contenido, no.
        response = h.upload(("factura.pdf", b"<html><script>alert(1)</script></html>"))
        valid = h.upload(("buena.pdf", pdf_bytes()))
        listed = h.client.get("/api/documents").json()["items"]

    assert response.json()["items"] == [
        {
            "outcome": "rejected",
            "filename": "factura.pdf",
            "type": "/problemas/no-es-un-pdf",
            "title": "El fichero no es un PDF.",
        }
    ]
    assert valid.json()["items"][0]["outcome"] == "imported"
    assert len(listed) == 1


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
def test_un_pdf_de_mas_de_20_mib_se_rechaza_y_los_demas_entran():
    big = b"%PDF-1.7\n" + b"0" * MAX_PDF_BYTES
    with harness() as h:
        log_in(h, EMAIL)
        response = h.upload(("enorme.pdf", big), ("normal.pdf", pdf_bytes()))
        stored = len(h.memory_storage.files)

    outcomes = [(item["outcome"], item.get("type")) for item in response.json()["items"]]
    assert outcomes == [("rejected", "/problemas/pdf-demasiado-grande"), ("imported", None)]
    assert stored == 1


@pytest.mark.req("RF-IN-01")
def test_mas_ficheros_de_los_admitidos_no_importa_ninguno():
    with harness() as h:
        log_in(h, EMAIL)
        files = [(f"f{i}.pdf", pdf_bytes()) for i in range(MAX_FILES_PER_UPLOAD + 1)]
        response = h.upload(*files)
        listed = h.client.get("/api/documents").json()["items"]

    assert response.status_code == 422
    assert response.json()["type"] == "/problemas/demasiados-ficheros"
    assert listed == []


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("A01")
def test_el_nombre_del_fichero_es_dato_sin_rutas_ni_caracteres_de_control():
    with harness() as h:
        log_in(h, EMAIL)
        response = h.upload(("..\\..\\etc/passwd\u200b.pdf", pdf_bytes()))

    [item] = response.json()["items"]
    assert item["filename"] == "passwd.pdf"


@pytest.mark.req("RN-12")
def test_sin_suscripcion_no_se_suben_documentos():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        h.subscriptions.deactivate(tenant_id)
        response = h.upload(("Factura.pdf", pdf_bytes()))
        listed = h.client.get("/api/documents")

    assert response.status_code == 403
    assert response.json()["type"] == "/problemas/suscripcion-inactiva"
    # Solo lectura: lo propio se sigue viendo.
    assert listed.status_code == 200


@pytest.mark.req("RN-12")
@pytest.mark.req("RF-IN-06")
@pytest.mark.req("RN-08")
def test_sin_suscripcion_no_se_corrige_aprueba_excluye_ni_reabre():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        ready_id = upload_one(h, "Lista.pdf")
        process(h, tenant_id, ready_id)
        excluded_id = upload_one(h, "Excluida.pdf")
        process(h, tenant_id, excluded_id)
        assert h.post(f"/api/documents/{excluded_id}/exclude").status_code == 200
        ready, excluded = _detail(h, ready_id), _detail(h, excluded_id)
        values = {**ready["extraction"]["values"], "number": "OTRO-1"}
        state_before = h.memory_uow.state.copy()

        h.subscriptions.deactivate(tenant_id)
        responses = [
            h.put(f"/api/documents/{ready_id}/extraction", values),
            h.post(f"/api/documents/{ready_id}/approve", {}),
            h.post(f"/api/documents/{ready_id}/exclude"),
            h.post(f"/api/documents/{excluded_id}/reopen"),
        ]
        after = [_detail(h, ready_id), _detail(h, excluded_id)]

    assert [r.status_code for r in responses] == [403] * 4
    assert {r.json()["type"] for r in responses} == {"/problemas/suscripcion-inactiva"}
    # Se sigue viendo todo, y nada ha cambiado: ni extracciones, ni histórico, ni clientes.
    assert after == [ready, excluded]
    assert h.memory_uow.state.extractions == state_before.extractions
    assert h.memory_uow.state.historical == state_before.historical == {}
    assert h.memory_uow.state.customers == state_before.customers


@pytest.mark.req("RF-IN-01")
def test_sin_ficheros_es_un_error_de_validacion():
    with harness() as h:
        log_in(h, EMAIL)
        response = h.client.post(
            "/api/documents", data={"otro": "x"}, headers={CSRF_HEADER: h.csrf_token()}
        )

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"


# ---------------------------------------------------------------- listado


@pytest.mark.req("RF-IN-05")
@pytest.mark.req("RF-IN-06")
def test_el_listado_dice_cuantos_motivos_de_revision_tiene_cada_documento():
    wrong = model_extraction(
        total="1300.00", amount_due=None, customer=party(tax_id=None), number="2025-0041"
    )
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        flagged = upload_one(h, "Mal sumada.pdf")
        process(h, tenant_id, flagged, outcome=ExtractedDocument(wrong))
        ready = upload_one(h, "Cuadra.pdf")
        process(h, tenant_id, ready)
        failed = upload_one(h, "Cifrada.pdf")
        process(h, tenant_id, failed, outcome=InterpretationFailedError(FailureReason.ENCRYPTED))
        pending = upload_one(h, "En cola.pdf")
        listed = {doc["id"]: doc for doc in h.client.get("/api/documents").json()["items"]}
        flagged_detail = _detail(h, flagged)
        excluded = h.post(f"/api/documents/{flagged}/exclude").json()
        listed_excluded = h.client.get("/api/documents", params={"status": "excluded"}).json()

    reasons = flagged_detail["review_reasons"]
    assert {r["code"] for r in reasons} >= {"total_no_cuadra", "falta_nif_cliente"}
    assert listed[flagged]["review_reason_count"] == len(reasons)
    assert flagged_detail["review_reason_count"] == len(reasons)
    assert listed[ready]["review_reason_count"] == 0
    assert listed[failed]["review_reason_count"] == 0
    assert listed[pending]["review_reason_count"] == 0
    # Un excluido con extracción sigue contando sus motivos, igual que su detalle.
    assert excluded["review_reason_count"] == len(reasons)
    assert listed_excluded["items"][0]["review_reason_count"] == len(reasons)


@pytest.mark.req("RF-IN-06")
def test_el_listado_se_pagina_con_cursor_y_filtra_por_estado():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        ids = [upload_one(h, f"F{i}.pdf") for i in range(5)]
        process(h, tenant_id, ids[0])
        first = h.client.get("/api/documents", params={"limit": 2}).json()
        second = h.client.get(
            "/api/documents", params={"limit": 2, "cursor": first["next_cursor"]}
        ).json()
        third = h.client.get(
            "/api/documents", params={"limit": 2, "cursor": second["next_cursor"]}
        ).json()
        in_review = h.client.get(
            "/api/documents", params=[("status", "ready"), ("status", "needs_review")]
        ).json()
        bad_cursor = h.client.get("/api/documents", params={"cursor": "no-es-un-cursor"})

    pages = [first, second, third]
    seen = [doc["id"] for page in pages for doc in page["items"]]
    assert sorted(seen) == sorted(ids)
    assert len(set(seen)) == 5
    assert third["next_cursor"] is None
    assert [doc["id"] for doc in in_review["items"]] == [ids[0]]
    assert bad_cursor.status_code == 422
    assert bad_cursor.json()["type"] == "/problemas/cursor-no-valido"


# ---------------------------------------------------------------- revisión


@pytest.mark.req("RF-IN-06")
@pytest.mark.req("RF-IN-04")
@pytest.mark.req("RF-IN-08")
@pytest.mark.req("RN-08")
def test_flujo_subir_procesar_revisar_corregir_y_aprobar():
    # La factura del escenario «Extracción que no cuadra»: declara 1.300,00 €.
    wrong_total = model_extraction(total="1300.00", amount_due=None)
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id, outcome=ExtractedDocument(wrong_total))
        review = _detail(h, document_id)

        values = review["extraction"]["values"]
        values["total"] = values["amount_due"] = "1210.00"
        values["customer"]["tax_id"] = " b-1234567.4 "
        corrected = h.put(f"/api/documents/{document_id}/extraction", values)
        candidates = h.client.get(f"/api/documents/{document_id}/customer-candidates")
        approved = h.post(f"/api/documents/{document_id}/approve", {})
        listed = h.client.get("/api/documents", params={"status": "approved"}).json()

    assert review["status"] == "needs_review"
    total_reason = next(r for r in review["review_reasons"] if r["code"] == "total_no_cuadra")
    assert total_reason == {
        "code": "total_no_cuadra",
        "severity": "needs_acknowledgment",
        "detail": "el total no coincide con base + IVA − IRPF (diferencia 90,00 €)",
        "field": "total",
        "printed": "1300.00",
        "expected": "1210.00",
        "difference": "90.00",
    }
    assert review["extraction"]["origin"] == "model"
    assert {f["path"] for f in review["extraction"]["fields"]} >= {"total", "lines[1].amount"}
    assert values["lines"][0]["quantity"] == "1"

    assert corrected.status_code == 200, corrected.text
    body = corrected.json()
    assert body["review_reasons"] == []
    assert body["status"] == "ready"
    assert body["extraction"]["origin"] == "review"
    assert body["extraction"]["values"]["customer"]["tax_id"] == "B12345674"
    assert {f["confidence"] for f in body["extraction"]["fields"]} == {"high"}

    assert candidates.json() == {"same_tax_id": None, "similar": []}
    assert approved.status_code == 200, approved.text
    result = approved.json()
    assert result["status"] == "approved"
    assert result["customer"]["name"] == "Construcciones Ruiz"
    assert result["customer"]["tax_id"] == "B12345674"
    assert [doc["id"] for doc in listed["items"]] == [document_id]
    assert len(h.memory_uow.state.historical) == 1


@pytest.mark.req("RF-IN-06")
@pytest.mark.req("RF-IN-09")
def test_el_asunto_se_corrige_normalizado_y_pasa_al_historico():
    # Decisión 1 del Bloque 5: la búsqueda de trabajos parecidos lo necesita.
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id)
        review = _detail(h, document_id)
        read_subject = review["extraction"]["values"]["subject"]

        values = review["extraction"]["values"]
        values["subject"] = "  Reforma   de\nbaño "
        corrected = h.put(f"/api/documents/{document_id}/extraction", values)
        approved = h.post(f"/api/documents/{document_id}/approve", {})
        (historical,) = h.memory_uow.state.historical.values()

    # El extractor de hoy no lo lee: ni valor ni campo con confianza.
    assert read_subject is None
    assert "subject" not in {f["path"] for f in review["extraction"]["fields"]}

    assert corrected.status_code == 200, corrected.text
    extraction = corrected.json()["extraction"]
    assert extraction["values"]["subject"] == "Reforma de baño"
    subject = next(f for f in extraction["fields"] if f["path"] == "subject")
    assert subject == {
        "path": "subject",
        "label": "el asunto",
        "confidence": "high",
        "location": None,
    }
    assert approved.status_code == 200, approved.text
    assert historical.subject == "Reforma de baño"


@pytest.mark.req("RF-IN-06")
@pytest.mark.parametrize(
    ("subject", "problem"),
    [
        ("x" * 201, "/problemas/datos-no-validos"),
        ("Reforma\x00de baño", "/problemas/extraccion-no-valida"),
    ],
    ids=["demasiado-largo", "caracter-de-control"],
)
def test_un_asunto_que_no_vale_no_se_guarda(subject, problem):
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id)
        values = _detail(h, document_id)["extraction"]["values"]
        values["subject"] = subject
        response = h.put(f"/api/documents/{document_id}/extraction", values)
        after = _detail(h, document_id)

    assert response.status_code == 422, response.text
    assert response.json()["type"] == problem
    assert after["extraction"]["origin"] == "model"


@pytest.mark.req("RF-IN-06")
@pytest.mark.req("RF-IN-05")
def test_aprobar_con_un_motivo_sin_aceptar_responde_con_los_motivos_pendientes():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        wrong_total = model_extraction(total="1300.00", amount_due=None)
        process(h, tenant_id, document_id, outcome=ExtractedDocument(wrong_total))
        blocked = h.post(f"/api/documents/{document_id}/approve", {})
        accepted = h.post(
            f"/api/documents/{document_id}/approve", {"acknowledged": ["total_no_cuadra"]}
        )

    assert blocked.status_code == 409
    problem = blocked.json()
    assert problem["type"] == "/problemas/aprobacion-bloqueada"
    assert problem["pending_reasons"] == [
        {"code": "total_no_cuadra", "severity": "needs_acknowledgment", "field": "total"}
    ]
    # El cuerpo cumple el esquema publicado como extensión de problem+json.
    assert ApprovalBlockedProblem.model_validate(problem).pending_reasons[0].field == "total"
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "approved"


@pytest.mark.req("RF-IN-08")
def test_aprobar_confirmando_la_fusion_con_un_cliente_parecido_no_crea_otro():
    nameless = party("Construcciones Ruiz SL", None, None)
    similar = party("Construcciones Ruiz", None, None)
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        first = upload_one(h)
        process(h, tenant_id, first, outcome=ExtractedDocument(model_extraction(customer=similar)))
        h.post(f"/api/documents/{first}/approve", {"acknowledged": ["falta_nif_cliente"]})
        kept = _detail(h, first)["customer"]

        second = upload_one(h)
        process(
            h,
            tenant_id,
            second,
            outcome=ExtractedDocument(model_extraction(customer=nameless, number="2025-0043")),
        )
        proposal = h.client.get(f"/api/documents/{second}/customer-candidates").json()
        merged = h.post(
            f"/api/documents/{second}/approve",
            {"acknowledged": ["falta_nif_cliente"], "customer_id": kept["id"]},
        )

    assert proposal["same_tax_id"] is None
    assert [c["id"] for c in proposal["similar"]] == [kept["id"]]
    assert merged.json()["customer"]["id"] == kept["id"]
    assert len(h.memory_uow.state.customers) == 1


@pytest.mark.req("RF-IN-08")
def test_un_cliente_de_otro_nif_no_se_puede_elegir():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        first = upload_one(h)
        other_nif = party("Otra Empresa", "87654321X", None)
        process(
            h,
            tenant_id,
            first,
            outcome=ExtractedDocument(model_extraction(customer=other_nif, number="2025-0041")),
        )
        h.post(f"/api/documents/{first}/approve", {})
        other = _detail(h, first)["customer"]
        second = upload_one(h)
        process(h, tenant_id, second)
        response = h.post(f"/api/documents/{second}/approve", {"customer_id": other["id"]})
        unknown = h.post(
            f"/api/documents/{second}/approve",
            {"customer_id": "00000000-0000-4000-8000-000000000000"},
        )

    assert response.status_code == 409
    assert response.json()["type"] == "/problemas/cliente-no-coincide"
    assert unknown.status_code == 422
    assert unknown.json()["type"] == "/problemas/cliente-no-encontrado"


@pytest.mark.req("RN-08")
@pytest.mark.req("RF-IN-09")
def test_excluir_un_aprobado_borra_su_historico_y_reabrir_lo_devuelve_a_revision():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id)
        h.post(f"/api/documents/{document_id}/approve", {})
        excluded = h.post(f"/api/documents/{document_id}/exclude")
        historical = dict(h.memory_uow.state.historical)
        reopened = h.post(f"/api/documents/{document_id}/reopen")
        again = h.post(f"/api/documents/{document_id}/reopen")

    assert excluded.json()["status"] == "excluded"
    assert excluded.json()["customer"] is None
    assert historical == {}
    assert reopened.json()["status"] == "ready"
    assert again.status_code == 409
    assert again.json()["type"] == "/problemas/cambio-de-estado-de-documento-no-permitido"


@pytest.mark.req("RN-08")
@pytest.mark.req("RF-IN-01")
def test_un_fallo_definitivo_se_excluye_y_al_reabrirlo_vuelve_a_fallido():
    encrypted = InterpretationFailedError(FailureReason.ENCRYPTED)
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id, outcome=encrypted)
        excluded = h.post(f"/api/documents/{document_id}/exclude")
        listed_excluded = h.client.get("/api/documents", params={"status": "excluded"}).json()
        listed_failed = h.client.get("/api/documents", params={"status": "failed"}).json()
        retry_excluded = h.post(f"/api/documents/{document_id}/retry")
        historical = dict(h.memory_uow.state.historical)
        reopened = h.post(f"/api/documents/{document_id}/reopen")
        retry_permanent = h.post(f"/api/documents/{document_id}/retry")

    assert excluded.status_code == 200, excluded.text
    body = excluded.json()
    assert body["status"] == "excluded"
    assert body["failure"] == "encrypted"
    assert body["failure_message"] == "el PDF está protegido con contraseña"
    assert body["extraction"] is None
    assert body["review_reasons"] == []
    assert body["review_reason_count"] == 0
    assert [doc["id"] for doc in listed_excluded["items"]] == [document_id]
    assert listed_failed["items"] == []
    # Un excluido no se reintenta: primero se reabre.
    assert retry_excluded.status_code == 409
    assert historical == {}
    assert reopened.json()["status"] == "failed"
    assert reopened.json()["failure"] == "encrypted"
    assert retry_permanent.status_code == 409


@pytest.mark.req("RN-08")
@pytest.mark.req("RF-IN-02")
def test_un_descartado_se_excluye_y_al_reabrirlo_vuelve_a_descartado():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id, outcome=DiscardAsOther(OtherDocumentKind.WORK_REPORT))
        excluded = h.post(f"/api/documents/{document_id}/exclude")
        rescue = h.post(f"/api/documents/{document_id}/reclassify", {"kind": "factura"})
        reopened = h.post(f"/api/documents/{document_id}/reopen")
        historical = dict(h.memory_uow.state.historical)

    assert excluded.json()["status"] == "excluded"
    assert excluded.json()["discarded_as"] == "parte_de_trabajo"
    assert excluded.json()["discard_reason"] == "No se importa: es un parte de trabajo."
    assert rescue.status_code == 409
    assert reopened.json()["status"] == "discarded"
    assert reopened.json()["discarded_as"] == "parte_de_trabajo"
    assert historical == {}


@pytest.mark.req("RN-08")
@pytest.mark.req("RF-IN-02")
def test_borrar_un_descartado_quita_tambien_su_pdf_y_deja_volver_a_subirlo():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        content = pdf_bytes()
        document_id = upload_one(h, content=content)
        url = f"/api/documents/{document_id}"
        waiting = h.client.delete(url, headers=h.write_headers())
        process(h, tenant_id, document_id, outcome=DiscardAsOther(OtherDocumentKind.WORK_REPORT))
        without_csrf = h.client.delete(url)
        still_there = _detail(h, document_id)
        deleted = h.client.delete(url, headers=h.write_headers())
        files = dict(h.memory_storage.files)
        gone = [h.client.get(url), h.client.delete(url, headers=h.write_headers())]
        listed = h.client.get("/api/documents").json()["items"]
        uploaded_again = upload_one(h, content=content)

    assert waiting.status_code == 409
    assert waiting.json()["type"] == "/problemas/cambio-de-estado-de-documento-no-permitido"
    assert without_csrf.status_code == 403
    assert still_there["status"] == "discarded"
    assert (deleted.status_code, deleted.content) == (204, b"")
    assert files == {}
    assert [response.status_code for response in gone] == [404, 404]
    assert listed == []
    assert uploaded_again != document_id


@pytest.mark.req("RN-08")
def test_un_documento_que_aun_esta_en_la_cola_no_se_excluye():
    with harness() as h:
        log_in(h, EMAIL)
        document_id = upload_one(h)
        refused = h.post(f"/api/documents/{document_id}/exclude")
        after = _detail(h, document_id)

    assert refused.status_code == 409
    assert refused.json()["type"] == "/problemas/cambio-de-estado-de-documento-no-permitido"
    assert after["status"] == "uploaded"


@pytest.mark.req("RF-IN-01")
def test_reintentar_un_fallido_lo_vuelve_a_encolar_y_uno_definitivo_no():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        retriable = upload_one(h)
        process(
            h,
            tenant_id,
            retriable,
            outcome=InterpretationFailedError(FailureReason.INVALID_EXTRACTION),
        )
        failed = _detail(h, retriable)
        queued_before = len(h.memory_uow.state.queued)
        retried = h.post(f"/api/documents/{retriable}/retry")
        queued_after = len(h.memory_uow.state.queued)

        permanent = upload_one(h)
        process(h, tenant_id, permanent, outcome=InterpretationFailedError(FailureReason.ENCRYPTED))
        refused = h.post(f"/api/documents/{permanent}/retry")

    assert failed["failure"] == "invalid_extraction"
    assert failed["failure_message"] == "la IA no ha devuelto una extracción válida"
    assert failed["failure_retriable"] is True
    assert retried.json()["status"] == "uploaded"
    assert queued_after == queued_before + 1
    assert refused.status_code == 409


@pytest.mark.req("RF-IN-02")
def test_rescatar_un_descartado_lo_vuelve_a_extraer_como_la_clase_elegida():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id, outcome=DiscardAsOther(OtherDocumentKind.WORK_REPORT))
        discarded = _detail(h, document_id)
        rescued = h.post(f"/api/documents/{document_id}/reclassify", {"kind": "factura"})
        result = process(h, tenant_id, document_id)
        other = h.post(f"/api/documents/{document_id}/reclassify", {"kind": "otro"})

    assert discarded["status"] == "discarded"
    assert discarded["discard_reason"] == "No se importa: es un parte de trabajo."
    assert rescued.json()["status"] == "read"
    assert rescued.json()["kind"] == "factura"
    assert result.status is not None
    assert result.status.value == "ready"
    assert other.status_code == 422


@pytest.mark.req("RF-IN-06")
def test_una_correccion_con_importes_no_validos_se_rechaza_sin_guardar_nada():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id)
        values = _detail(h, document_id)["extraction"]["values"]
        as_float = h.put(f"/api/documents/{document_id}/extraction", {**values, "total": 1210.0})
        too_big = h.put(
            f"/api/documents/{document_id}/extraction", {**values, "total": "99999999.00"}
        )
        unknown = h.put(f"/api/documents/{document_id}/extraction", {**values, "extra": "x"})
        after = _detail(h, document_id)

    assert as_float.status_code == 422
    assert too_big.status_code == 422
    assert too_big.json()["type"] == "/problemas/importe-no-valido"
    assert unknown.status_code == 422
    assert after["extraction"]["origin"] == "model"


@pytest.mark.req("RNF-01")
@pytest.mark.owasp("A09")
def test_el_recorrido_de_un_documento_no_deja_datos_personales_en_los_logs(captured_logs):
    personal = party(PERSONAL_NAME, PERSONAL_NIF, "Calle Falsa 1, 39001 Santander")
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h, PERSONAL_FILENAME)
        h.upload((PERSONAL_FILENAME, h.memory_storage.files[next(iter(h.memory_storage.files))]))
        process(
            h,
            tenant_id,
            document_id,
            outcome=ExtractedDocument(model_extraction(customer=personal)),
        )
        values = _detail(h, document_id)["extraction"]["values"]
        h.client.get("/api/documents")
        h.client.get(f"/api/documents/{document_id}/file")
        h.client.get(f"/api/documents/{document_id}/customer-candidates")
        h.put(f"/api/documents/{document_id}/extraction", values)
        approved = h.post(f"/api/documents/{document_id}/approve", {})
        h.post(f"/api/documents/{document_id}/exclude")

    assert approved.status_code == 200, approved.text
    output = captured_logs.getvalue()
    assert "documentos_subidos" in output
    for secret in (PERSONAL_FILENAME, PERSONAL_NAME, PERSONAL_NIF, "Marta", "Calle Falsa"):
        assert secret not in output


# ---------------------------------------------------------------- PDF original


@pytest.mark.req("RF-IN-06")
@pytest.mark.owasp("A05")
def test_el_pdf_original_se_descarga_con_cabeceras_seguras():
    content = pdf_bytes()
    with harness() as h:
        log_in(h, EMAIL)
        document_id = upload_one(h, "Factura «Ruiz» 2025.pdf", content)
        response = h.client.get(f"/api/documents/{document_id}/file")

    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="Factura Ruiz 2025.pdf"')
    assert disposition.endswith(f"filename*=UTF-8''{quote('Factura «Ruiz» 2025.pdf', safe='')}")


# ---------------------------------------------------------------- acceso


def _routes(document_id):
    return [
        ("GET", f"/api/documents/{document_id}", None),
        ("GET", f"/api/documents/{document_id}/file", None),
        ("GET", f"/api/documents/{document_id}/customer-candidates", None),
        ("PUT", f"/api/documents/{document_id}/extraction", {}),
        ("POST", f"/api/documents/{document_id}/approve", {}),
        ("POST", f"/api/documents/{document_id}/exclude", None),
        ("POST", f"/api/documents/{document_id}/reopen", None),
        ("POST", f"/api/documents/{document_id}/retry", None),
        ("POST", f"/api/documents/{document_id}/reclassify", {"kind": "factura"}),
        ("DELETE", f"/api/documents/{document_id}", None),
    ]


@pytest.mark.req("RN-10")
@pytest.mark.req("RN-08")
@pytest.mark.owasp("A01")
def test_un_fallido_de_otra_cuenta_no_se_excluye_ni_se_reabre_ni_se_borra():
    encrypted = InterpretationFailedError(FailureReason.ENCRYPTED)
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id, outcome=encrypted)
        switch_to(h, OTHER_EMAIL)
        foreign_exclude = h.post(f"/api/documents/{document_id}/exclude")
        foreign_delete = h.client.delete(f"/api/documents/{document_id}", headers=h.write_headers())
        _back_to(h, EMAIL)
        h.post(f"/api/documents/{document_id}/exclude")
        _back_to(h, OTHER_EMAIL)
        foreign_reopen = h.post(f"/api/documents/{document_id}/reopen")
        foreign_list = h.client.get("/api/documents", params={"status": "excluded"}).json()
        _back_to(h, EMAIL)
        own = _detail(h, document_id)

    assert foreign_exclude.status_code == 404
    assert foreign_exclude.json()["type"] == "/problemas/documento-no-encontrado"
    assert foreign_delete.status_code == 404
    assert foreign_delete.json()["type"] == "/problemas/documento-no-encontrado"
    assert foreign_reopen.status_code == 404
    assert foreign_reopen.json()["type"] == "/problemas/documento-no-encontrado"
    assert foreign_list["items"] == []
    assert own["status"] == "excluded"


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_un_documento_de_otra_cuenta_se_comporta_como_inexistente():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id)
        switch_to(h, OTHER_EMAIL)
        token = h.csrf_token()
        foreign = [
            h.client.request(method, path, json=body, headers={CSRF_HEADER: token})
            for method, path, body in _routes(document_id)
        ]
        missing = [
            h.client.request(method, path, json=body, headers={CSRF_HEADER: token})
            for method, path, body in _routes("00000000-0000-4000-8000-000000000000")
        ]
        listed = h.client.get("/api/documents").json()["items"]

    # Mismo estado y mismo cuerpo que un id que no existe: no se revela nada.
    assert [r.status_code for r in foreign] == [404] * len(foreign)
    assert [r.json() for r in foreign] == [r.json() for r in missing]
    assert {r.json()["type"] for r in foreign} == {"/problemas/documento-no-encontrado"}
    assert listed == []


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_las_escrituras_exigen_la_cabecera_csrf():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id)
        writes = [(m, p, b) for m, p, b in _routes(document_id) if m != "GET"]
        responses = [h.client.request(m, p, json=b) for m, p, b in writes]
        upload = h.client.post(
            "/api/documents", files=[("files", ("F.pdf", pdf_bytes(), "application/pdf"))]
        )
        after = _detail(h, document_id)

    assert [r.status_code for r in [*responses, upload]] == [403] * (len(writes) + 1)
    assert {r.json()["type"] for r in [*responses, upload]} == {"/problemas/csrf-no-valido"}
    assert after["status"] == "ready"
    assert len(h.memory_uow.state.documents) == 1


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_sin_sesion_ninguna_ruta_de_documentos_responde():
    with harness() as h:
        token = h.csrf_token()
        routes = [
            ("GET", "/api/documents", None),
            ("GET", "/api/documents/events", None),
            *_routes("00000000-0000-4000-8000-000000000000"),
        ]
        responses = [
            h.client.request(method, path, json=body, headers={CSRF_HEADER: token})
            for method, path, body in routes
        ]

    assert [r.status_code for r in responses] == [401] * len(routes)


@pytest.mark.req("RN-10")
def test_un_id_que_no_es_uuid_es_un_error_de_validacion():
    with harness() as h:
        log_in(h, EMAIL)
        response = h.client.get("/api/documents/../../etc/passwd")
        not_uuid = h.client.get("/api/documents/123")

    assert response.status_code == 404
    assert not_uuid.status_code == 422
    assert json.loads(not_uuid.text)["type"] == "/problemas/datos-no-validos"
