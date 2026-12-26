"""Una foto de una página se ingiere en menos de 30 s (RNF-05; ADR-010, «Lectura de fotos»).

De la subida (``ImportDocument.execute_photos``) al estado final de la
ingesta, con el conversor, el lector, Tesseract y Presidio reales y una foto
simulada (``synthetic.photo``) de una factura de una página de ``samples/``.
Claude es ``FakeStructuredLlm`` (ADR-008), sin latencia: su tiempo se mide en
la campaña de pago (docs/04 §4.1). La carga de Presidio queda fuera, porque el
worker la hace al arrancar. La medida con p95 está en ``tools/measure_photos.py``
(docs/04 §4.8).
"""

import asyncio
import os
import shutil
import time
from uuid import uuid4

import pytest

from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.ports.structured_llm import LlmRoute
from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.source_document import DocumentStatus
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.photo_converter import PillowPhotoConverter
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer
from synthetic.photo import PhotoProfile, photograph_pdf
from tests.billing_support import SEED_AT
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.interpretation_support import (
    StaticDictionary,
    classification_output,
    extraction_output,
)
from tests.unit.tools.synthetic_support import SAMPLES

REQUIRED = os.environ.get("KAPATAZ_REQUIRE_TESSERACT") == "1"
AVAILABLE = shutil.which("tesseract") is not None
RNF05_SECONDS = 30.0

pytestmark = [
    pytest.mark.req("RNF-05"),
    pytest.mark.slow,
    pytest.mark.skipif(
        not AVAILABLE and not REQUIRED,
        reason="Tesseract no está instalado (KAPATAZ_REQUIRE_TESSERACT=1 lo exige en CI).",
    ),
]


def test_una_foto_de_una_pagina_se_ingiere_en_menos_de_30_s():
    photo = photograph_pdf(
        (SAMPLES / "electricista" / "doc-003.pdf").read_bytes(),
        seed=20261223,
        profile=PhotoProfile.BUENA,
    )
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
    clock = FrozenClock(SEED_AT)
    ingest = IngestDocument(
        factory,
        storage,
        ReadDocumentText(PdfPlumberReader(), TesseractOcr()),
        LlmDocumentInterpreter(pseudonymizer, llm, StaticDictionary(), clock),
        photos=PillowPhotoConverter(),
    )

    started = time.perf_counter()
    document = asyncio.run(ImportDocument(factory, storage, clock).execute_photos(tenant_id, photo))
    result = asyncio.run(ingest.execute(tenant_id, document.id, final_attempt=True))
    elapsed = time.perf_counter() - started

    # La foto se lee: no acaba en «Repite la foto», y Claude recibe el texto.
    assert result.status in {DocumentStatus.NEEDS_REVIEW, DocumentStatus.READY}
    assert len(llm.sent) == 2
    assert "F-2025-0002" in llm.sent[1].text
    assert elapsed < RNF05_SECONDS
