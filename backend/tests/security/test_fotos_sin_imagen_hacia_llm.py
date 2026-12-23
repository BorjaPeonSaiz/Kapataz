"""Desde una foto, a Claude solo llega texto seudonimizado: nunca la imagen ni el PDF (RN-11).

ADR-010, «Lectura de fotos». Recorre la ingesta de un documento de fotos con
el conversor y el lector reales (Pillow y pdfplumber en el proceso aislado),
Presidio con spaCy y el intérprete, con ``FakeStructuredLlm`` en lugar de la
API (ADR-008). El OCR es un doble que devuelve el texto de una factura con un
NIF, para no depender de Tesseract en local; lo que importa es qué sale hacia
el modelo.
"""

import asyncio
import io
import re
from uuid import uuid4

import pytest
from PIL import Image

from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.ports.structured_llm import LlmRoute
from kapataz.application.use_cases.import_document import ImportDocument, photos_file_key
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.source_document import DocumentStatus
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.photo_converter import PillowPhotoConverter
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer
from tests.billing_support import SEED_AT
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.interpretation_support import (
    StaticDictionary,
    classification_output,
    extraction_output,
)

pytestmark = [
    pytest.mark.req("RN-11"),
    pytest.mark.req("RF-IN-10"),
    pytest.mark.owasp("LLM02"),
    pytest.mark.slow,
]

# NIF sintético con su letra de control (ADR-020).
NIF = "12345678Z"
OCR_TEXT = f"FACTURA 2026-0042\nCliente: NIF {NIF}\nBase 100,00 IVA 21% 21,00 Total 121,00 €"
EXIF_MARKER = "Marca-Secreta-Del-Movil"


def _photo() -> bytes:
    exif = Image.Exif()
    exif[0x010F] = EXIF_MARKER
    exif[0x8825] = {1: "N", 2: (40.0, 25.0, 0.0)}
    buffer = io.BytesIO()
    Image.new("RGB", (1200, 1600), "white").save(buffer, format="JPEG", exif=exif.tobytes())
    return buffer.getvalue()


def test_lo_que_sale_hacia_el_modelo_desde_una_foto_es_texto_seudonimizado():
    pseudonymizer = PresidioPseudonymizer()
    pseudonymizer.load()
    llm = FakeStructuredLlm(
        {
            LlmRoute.CLASSIFICATION: [classification_output()],
            LlmRoute.EXTRACTION: [extraction_output()],
        }
    )
    factory = MemoryUnitOfWorkFactory()
    storage = MemoryFileStorage()
    tenant_id = TenantId(uuid4())
    photo = _photo()
    document = asyncio.run(
        ImportDocument(factory, storage, FrozenClock(SEED_AT)).execute_photos(tenant_id, [photo])
    )
    ingest = IngestDocument(
        factory,
        storage,
        ReadDocumentText(PdfPlumberReader(), FakeOcr({1: OCR_TEXT})),
        LlmDocumentInterpreter(pseudonymizer, llm, StaticDictionary(), FrozenClock(SEED_AT)),
        photos=PillowPhotoConverter(),
    )

    result = asyncio.run(ingest.execute(tenant_id, document.id, final_attempt=True))

    assert result.status in {DocumentStatus.NEEDS_REVIEW, DocumentStatus.READY}
    assert photos_file_key(document) not in storage.files
    assert len(llm.sent) == 2
    for sent in llm.sent:
        # Ni la foto, ni el PDF generado, ni sus metadatos.
        for marker in ("%PDF", "JFIF", "Exif", EXIF_MARKER, "\x00", "\ufffd"):
            assert marker not in sent.text
        assert photo[:64].decode("latin-1") not in sent.text
        # El texto del OCR sí llega, sin el NIF en claro (RNF-17).
        assert "FACTURA 2026-0042" in sent.text or "2026-0042" in sent.text
        assert not re.search(NIF, sent.text)
