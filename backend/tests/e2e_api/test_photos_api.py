"""POST /api/documents/photos con la unidad de trabajo en memoria (RF-IN-01, RF-IN-10, ADR-010).

Las fotos de un documento se suben juntas y forman un solo documento de
origen ``photo``. La API solo mira la firma y el tamaño; la conversión, en el
worker, se prueba aquí con ``FakePhotoConverter`` y de verdad en
``tests/unit/infrastructure/pdf/test_photo_converter.py``.
"""

import pytest

from kapataz.application.ports.file_storage import FileNamespace
from kapataz.application.ports.photos import PhotoRejectionReason
from kapataz.application.use_cases.documents.import_photos import (
    MAX_PHOTO_BYTES,
    MAX_PHOTOS_PER_UPLOAD,
)
from kapataz.domain.documents.source_document import DocumentStatus
from kapataz.infrastructure.pdf.fake_pdf import FakePdfText, FakePhotoConverter
from tests.documents_api_support import (
    PERSONAL_FILENAME,
    PERSONAL_NAME,
    jpeg_bytes,
    log_in,
    pdf_bytes,
    png_bytes,
    process,
    switch_to,
)
from tests.support import Harness, harness

EMAIL = "fotos@example.com"
OTHER_EMAIL = "fotos-otra@example.com"
PATH = "/api/documents/photos"
NOTICE = "/api/documents/photos/notice"


def _upload(h: Harness, *photos: bytes, mime: str = "image/jpeg"):
    return h.client.post(
        PATH,
        files=[("photos", (f"IMG_{i}.jpg", photo, mime)) for i, photo in enumerate(photos)],
        headers=h.write_headers(),
    )


def _stored(h: Harness, namespace: FileNamespace) -> list[bytes]:
    files = h.memory_storage.files
    return [content for key, content in files.items() if key.namespace is namespace]


@pytest.mark.req("RF-IN-01")
def test_varias_fotos_son_un_documento_de_fotos_con_su_nombre_y_su_tarea():
    first, second = jpeg_bytes(), png_bytes()
    with harness() as h:
        log_in(h, EMAIL)
        response = _upload(h, first, second)
        listed = h.client.get("/api/documents").json()["items"]
        photos = _stored(h, FileNamespace.SOURCE_PHOTOS)
        pdfs = _stored(h, FileNamespace.SOURCE_DOCUMENTS)
        queued = len(h.memory_uow.state.queued)

    assert response.status_code == 200, response.text
    [item] = response.json()["items"]
    assert item["outcome"] == "imported"
    # C4: las fotos de la cámara no traen un nombre útil.
    assert item["filename"] == "Foto del 12-11-2026, 2 hojas"
    assert item["document"]["origin"] == "photo"
    assert item["document"]["status"] == "uploaded"
    assert [doc["id"] for doc in listed] == [item["document"]["id"]]
    assert listed[0]["origin"] == "photo"
    # Juntas en un fichero, en orden, hasta que el worker las convierte.
    assert len(photos) == 1
    assert photos[0].index(first) < photos[0].index(second)
    assert pdfs == []
    assert queued == 1


@pytest.mark.req("RF-IN-10")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_el_aviso_del_papel_sale_hasta_la_primera_foto_de_cada_cuenta():
    with harness() as h:
        anonymous = h.client.get(NOTICE)
        log_in(h, EMAIL)
        h.upload(("Factura.pdf", pdf_bytes()))
        before = h.client.get(NOTICE).json()
        document_id = _upload(h, jpeg_bytes()).json()["items"][0]["document"]["id"]
        after = h.client.get(NOTICE).json()
        h.post(f"/api/documents/{document_id}/exclude")
        still = h.client.get(NOTICE).json()
        switch_to(h, OTHER_EMAIL)
        other = h.client.get(NOTICE).json()

    assert anonymous.status_code == 401
    assert (before, after, still) == ({"pending": True}, {"pending": False}, {"pending": False})
    assert other == {"pending": True}


@pytest.mark.req("RF-IN-01")
def test_un_pdf_sigue_siendo_de_origen_pdf():
    with harness() as h:
        log_in(h, EMAIL)
        response = h.upload(("Factura.pdf", pdf_bytes()))

    assert response.json()["items"][0]["document"]["origin"] == "pdf"


@pytest.mark.req("RF-IN-07")
def test_las_mismas_fotos_en_el_mismo_orden_son_un_duplicado():
    first, second = jpeg_bytes(), jpeg_bytes()
    with harness() as h:
        log_in(h, EMAIL)
        original = _upload(h, first, second).json()["items"][0]["document"]["id"]
        again = _upload(h, first, second).json()["items"]
        reordered = _upload(h, second, first).json()["items"]

    assert again == [
        {
            "outcome": "duplicate",
            "filename": "Fotos",
            "existing_document_id": original,
            "existing_uploaded_at": "2026-11-12T09:00:00Z",
        }
    ]
    # Otro orden de las hojas es otro documento.
    assert reordered[0]["outcome"] == "imported"


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("A04")
@pytest.mark.parametrize(
    "content",
    [b"GIF89a" + b"x" * 20, b"%PDF-1.7\n%%EOF", b"<html><script>alert(1)</script></html>"],
    ids=["gif", "pdf", "html"],
)
def test_una_foto_que_no_es_jpeg_ni_png_rechaza_la_subida_entera(content):
    with harness() as h:
        log_in(h, EMAIL)
        # El tipo declarado dice JPEG; el contenido, no.
        response = _upload(h, jpeg_bytes(), content)
        listed = h.client.get("/api/documents").json()["items"]
        stored = len(h.memory_storage.files)

    assert response.status_code == 415
    assert response.json()["type"] == "/problemas/foto-no-admitida"
    assert listed == []
    assert stored == 0


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
def test_una_foto_de_mas_de_8_mib_rechaza_la_subida_entera():
    big = b"\xff\xd8\xff" + b"0" * MAX_PHOTO_BYTES
    with harness() as h:
        log_in(h, EMAIL)
        response = _upload(h, jpeg_bytes(), big)
        stored = len(h.memory_storage.files)

    assert response.status_code == 413
    assert response.json()["type"] == "/problemas/foto-demasiado-grande"
    assert stored == 0


@pytest.mark.req("RF-IN-01")
def test_mas_de_5_fotos_no_importa_ninguna():
    with harness() as h:
        log_in(h, EMAIL)
        response = _upload(h, *(jpeg_bytes() for _ in range(MAX_PHOTOS_PER_UPLOAD + 1)))
        listed = h.client.get("/api/documents").json()["items"]

    assert response.status_code == 422
    assert response.json()["type"] == "/problemas/demasiadas-fotos"
    assert listed == []


@pytest.mark.req("RF-IN-01")
def test_sin_fotos_es_un_error_de_validacion():
    with harness() as h:
        log_in(h, EMAIL)
        response = h.client.post(PATH, headers=h.write_headers())

    assert response.status_code == 422
    assert response.json()["type"] == "/problemas/datos-no-validos"


@pytest.mark.req("RN-12")
def test_sin_suscripcion_no_se_suben_fotos():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        h.subscriptions.deactivate(tenant_id)
        response = _upload(h, jpeg_bytes())

    assert response.status_code == 403
    assert response.json()["type"] == "/problemas/suscripcion-inactiva"


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("A01")
def test_sin_sesion_o_sin_csrf_no_se_suben_fotos():
    with harness() as h:
        without_session = h.client.post(
            PATH, files=[("photos", ("a.jpg", jpeg_bytes(), "image/jpeg"))]
        )
        log_in(h, EMAIL)
        without_csrf = h.client.post(
            PATH, files=[("photos", ("a.jpg", jpeg_bytes(), "image/jpeg"))]
        )

    assert without_session.status_code in {401, 403}
    assert without_csrf.status_code == 403
    assert without_csrf.json()["type"] == "/problemas/csrf-no-valido"


@pytest.mark.req("RN-10")
@pytest.mark.req("RF-IN-01")
def test_las_fotos_de_otra_cuenta_no_se_ven_ni_se_procesan_desde_esta():
    with harness() as h:
        owner = log_in(h, EMAIL)
        document_id = _upload(h, jpeg_bytes()).json()["items"][0]["document"]["id"]
        other = switch_to(h, OTHER_EMAIL)
        listed = h.client.get("/api/documents").json()["items"]
        detail = h.client.get(f"/api/documents/{document_id}")
        # La tarea con la cuenta equivocada no toca el documento ni sus fotos.
        foreign = process(h, other, document_id, photos=FakePhotoConverter())
        photos_left = _stored(h, FileNamespace.SOURCE_PHOTOS)

    assert listed == []
    assert detail.status_code == 404
    assert foreign.status is None
    assert len(photos_left) == 1
    assert owner != other


# ---------------------------------------------------------------- el worker


@pytest.mark.req("RF-IN-10")
def test_el_worker_convierte_las_fotos_en_el_pdf_del_documento_y_las_borra():
    converter = FakePhotoConverter()
    first, second = jpeg_bytes(), jpeg_bytes()
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _upload(h, first, second).json()["items"][0]["document"]["id"]
        scanned = FakePdfText(["", ""], scanned=[1, 2])
        result = process(h, tenant_id, document_id, photos=converter, pdf=scanned)
        detail = h.client.get(f"/api/documents/{document_id}").json()
        original = h.client.get(f"/api/documents/{document_id}/file")
        photos_left = _stored(h, FileNamespace.SOURCE_PHOTOS)

    assert converter.received == [(first, second)]
    assert result.status is DocumentStatus.READY
    assert detail["origin"] == "photo"
    assert detail["text_source"] == "ocr"
    # El original que se enseña en la revisión es el PDF generado.
    assert original.status_code == 200
    assert original.content.startswith(b"%PDF-")
    assert photos_left == []


@pytest.mark.req("RF-IN-10")
def test_una_foto_rechazada_deja_el_documento_fallido_sin_reintento_y_sin_fotos():
    converter = FakePhotoConverter(reject=PhotoRejectionReason.TOO_LARGE)
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _upload(h, jpeg_bytes()).json()["items"][0]["document"]["id"]
        process(h, tenant_id, document_id, photos=converter)
        detail = h.client.get(f"/api/documents/{document_id}").json()
        retry = h.post(f"/api/documents/{document_id}/retry")
        stored = dict(h.memory_storage.files)

    assert detail["status"] == "failed"
    assert detail["failure"] == "photo_too_large"
    assert detail["failure_retriable"] is False
    assert retry.status_code == 409
    assert stored == {}


@pytest.mark.req("RF-IN-07")
@pytest.mark.req("RF-IN-10")
def test_subir_otra_vez_unas_fotos_que_fallaron_no_es_un_duplicado():
    photo = jpeg_bytes()
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _upload(h, photo).json()["items"][0]["document"]["id"]
        rejected = FakePhotoConverter(reject=PhotoRejectionReason.INVALID)
        process(h, tenant_id, document_id, photos=rejected)
        [again] = _upload(h, photo).json()["items"]
        listed = h.client.get("/api/documents").json()["items"]
        # Otra cuenta con la misma foto tiene su propio documento (RN-10).
        switch_to(h, OTHER_EMAIL)
        [foreign] = _upload(h, photo).json()["items"]

    assert again["outcome"] == "imported"
    assert again["document"]["id"] == document_id
    assert again["document"]["status"] == "uploaded"
    assert [doc["id"] for doc in listed] == [document_id]
    assert foreign["document"]["id"] != document_id


@pytest.mark.req("RF-IN-10")
@pytest.mark.parametrize("processed", [False, True], ids=["sin-convertir", "foto-no-valida"])
def test_un_documento_de_fotos_sin_pdf_responde_404_con_su_problema(processed):
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = _upload(h, jpeg_bytes()).json()["items"][0]["document"]["id"]
        if processed:
            rejected = FakePhotoConverter(reject=PhotoRejectionReason.INVALID)
            process(h, tenant_id, document_id, photos=rejected)
        response = h.client.get(f"/api/documents/{document_id}/file")

    assert response.status_code == 404
    assert response.json()["type"] == "/problemas/documento-sin-pdf"


@pytest.mark.req("RNF-01")
@pytest.mark.owasp("A09")
def test_subir_y_convertir_fotos_no_deja_datos_personales_en_los_logs(captured_logs):
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        response = h.client.post(
            PATH,
            files=[("photos", (PERSONAL_FILENAME, jpeg_bytes(PERSONAL_NAME), "image/jpeg"))],
            headers=h.write_headers(),
        )
        document_id = response.json()["items"][0]["document"]["id"]
        process(
            h,
            tenant_id,
            document_id,
            photos=FakePhotoConverter(reject=PhotoRejectionReason.INVALID),
        )

    output = captured_logs.getvalue()
    assert "fotos_subidas" in output
    for secret in (PERSONAL_FILENAME, PERSONAL_NAME, "Marta"):
        assert secret not in output
