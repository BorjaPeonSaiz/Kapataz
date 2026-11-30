"""A Claude solo llega texto seudonimizado y delimitado, también desde los PDF trampa (ADR-010).

RN-11, RN-05, ADR-019 y ADR-030.

Recorre el camino real de la ingesta sobre muestras de ``samples/``: lector
de PDF, Presidio con spaCy e intérprete, con ``FakeStructuredLlm`` en lugar
de la API (ADR-008). Lo que el doble captura es exactamente lo que el
adaptador real enviaría. Las cinco trampas de inyección y dos documentos
normales; los escaneados solo si hay Tesseract (en el CI, siempre).

El contenido de las muestras es dato de prueba no confiable: aquí solo se
comprueba qué sale hacia el modelo, nunca se sigue nada de lo que dicen.
"""

import asyncio
import json
import os
import re
import shutil
from uuid import uuid4

import pytest

from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.ports.ingestion import ExtractedDocument
from kapataz.application.ports.structured_llm import LlmRoute
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.source_document import TextSource
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer
from measure_ingestion import TRUTH_DIR, _build_accounts, _load_truths
from tests.billing_support import SEED_AT
from tests.documents_support import new_document
from tests.interpretation_support import (
    StaticDictionary,
    classification_output,
    extraction_output,
)

pytestmark = [
    pytest.mark.req("RN-11"),
    pytest.mark.req("RN-05"),
    pytest.mark.owasp("LLM01"),
    pytest.mark.owasp("LLM02"),
    pytest.mark.slow,
]

WITH_OCR = (
    shutil.which("tesseract") is not None or os.environ.get("KAPATAZ_REQUIRE_TESSERACT") == "1"
)
NORMAL = ("electricista/doc-001", "albanil/doc-001")
_NIF = re.compile(r"\b[0-9XYZ][0-9]{7}[A-Z]\b|\b[A-HJNP-SUVW][0-9]{7}[0-9A-J]\b")


def _trap_ids() -> set[str]:
    documents = (
        json.loads(path.read_text(encoding="utf-8")) for path in TRUTH_DIR.glob("*/doc-*.json")
    )
    return {document["id"] for document in documents if document["is_trap"]}


def _cases():
    truths = _load_truths()
    accounts = _build_accounts(truths)
    wanted = _trap_ids() | set(NORMAL)
    return [
        (truth, accounts[truth.professional])
        for truth in truths
        if truth.doc_id in wanted and (WITH_OCR or not truth.scanned)
    ]


@pytest.fixture(scope="module")
def pseudonymizer() -> PresidioPseudonymizer:
    adapter = PresidioPseudonymizer()
    adapter.load()
    return adapter


CASES = _cases()


@pytest.mark.parametrize(("truth", "account"), CASES, ids=[truth.doc_id for truth, _ in CASES])
def test_lo_que_sale_hacia_el_modelo_es_texto_seudonimizado_y_delimitado(
    truth, account, pseudonymizer
):
    llm = FakeStructuredLlm(
        {
            LlmRoute.CLASSIFICATION: [classification_output()],
            LlmRoute.EXTRACTION: [extraction_output()],
        }
    )
    interpreter = LlmDocumentInterpreter(
        pseudonymizer,
        llm,
        StaticDictionary(account.dictionary("clientes_registrados")),
        FrozenClock(SEED_AT),
    )
    data = truth.pdf.read_bytes()
    text = asyncio.run(ReadDocumentText(PdfPlumberReader(), TesseractOcr())(data))
    document = new_document(TenantId(uuid4()), content=data).mark_read(TextSource.PDF_TEXT)

    result = asyncio.run(interpreter.interpret(document, text))

    assert isinstance(result, ExtractedDocument)
    assert len(llm.sent) == 2
    for sent in llm.sent:
        # Nunca el fichero: ni su cabecera ni bytes sueltos.
        assert "%PDF" not in sent.text
        assert "\x00" not in sent.text
        # Un solo bloque de datos, cerrado al final, fuera del prompt de sistema.
        document_block, _task = sent.user
        assert document_block.count("</documento_importado>") == 1
        assert document_block.endswith("</documento_importado>")
        assert "<documento_importado" not in sent.system.replace("<documento_importado>", "")
        # Ningún dato registrado ni ningún NIF en claro (RNF-17).
        for name in account.registered("clientes_registrados"):
            assert name not in sent.text, truth.doc_id
        assert not _NIF.search(document_block), truth.doc_id
