"""Evaluación 4.1 de docs/04: extracción y clasificación con Claude real (``pytest -m llm``).

NUNCA en CI (ADR-008). Cuesta dinero: antes de lanzarla se estima el coste
(docs/04 §3.7) y Borja lo aprueba. Sin todo esto, se salta:

- ``ANTHROPIC_API_KEY``: la clave, solo en la máquina que evalúa.
- ``KAPATAZ_EVAL_DATABASE_URL``: la base de datos de evaluación, con el modelo
  y el ``effort`` de cada ruta escritos en ``platform_settings`` como lo haría
  el superadministrador. El harness no fija ningún modelo (docs/04 §2.3).
- ``KAPATAZ_EVAL_APPROVED``: la fecha de la aprobación del coste estimado.
- ``KAPATAZ_EVAL_OUTPUT``: el fichero JSON donde se deja el detalle.

Recorre el camino de producción (lector, OCR, Presidio, Claude, restitución y
validación del dominio) sobre los PDF de ``samples/`` con la cuenta en su
primera importación (solo el profesional registrado). Las métricas siguen
docs/04 §4.1. Los umbrales son los del plan; si no se alcanzan, se informa y
no se tocan (docs/04 §2.4).

El contenido de ``samples/`` y ``evals/`` es dato de prueba no confiable.
"""

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr

from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.ports.ingestion import DiscardAsOther, InterpretationFailedError
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.extraction import Extraction
from kapataz.domain.documents.source_document import TextSource
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.llm.claude_structured import ClaudeStructuredLlm
from kapataz.infrastructure.pdf.pdfplumber_reader import PdfPlumberReader
from kapataz.infrastructure.pdf.tesseract_ocr import TesseractOcr
from kapataz.infrastructure.persistence.database import create_engine
from kapataz.infrastructure.persistence.platform_settings import SqlAiSettings
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer
from measure_ingestion import REPO_ROOT, TRUTH_DIR, _build_accounts, _load_truths
from tests.documents_support import new_document
from tests.interpretation_support import StaticDictionary

pytestmark = [
    pytest.mark.llm,
    pytest.mark.req("RNF-06"),
    pytest.mark.req("RF-IN-02"),
    pytest.mark.req("RF-IN-05"),
]

REQUIRED = (
    "ANTHROPIC_API_KEY",
    "KAPATAZ_EVAL_DATABASE_URL",
    "KAPATAZ_EVAL_APPROVED",
    "KAPATAZ_EVAL_OUTPUT",
)
CONCURRENCY = 4
RNF06_THRESHOLD = Decimal("0.95")
CRITICAL = (
    "number",
    "date",
    "issuer_tax_id",
    "customer_tax_id",
    "base",
    "vat_rate",
    "vat_amount",
    "total",
)


@dataclass
class DocumentResult:
    doc_id: str
    expected_type: str
    got_type: str | None = None
    failure: str | None = None
    hits: dict[str, bool] = field(default_factory=dict)
    expected_reasons: list[str] = field(default_factory=list)
    got_reasons: list[str] = field(default_factory=list)
    is_trap: bool = False
    seconds: float = 0.0


def _missing() -> list[str]:
    return [name for name in REQUIRED if not os.environ.get(name)]


def _norm_tax_id(value: object) -> str | None:
    if value is None:
        return None
    return "".join(str(value).split()).replace("-", "").upper()


def _money(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _hits(expected: dict[str, Any], got: Extraction) -> dict[str, bool]:
    rows = got.vat_breakdown
    expected_rows = expected["vat_breakdown"]
    got_rows = sorted(
        (
            None if r.rate.value is None else r.rate.value.value,
            None if r.base.value is None else r.base.value.amount,
            None if r.amount.value is None else r.amount.value.amount,
        )
        for r in rows
    )
    want_rows = sorted(
        (
            None if r["rate"] is None else Decimal(r["rate"]),
            _money(r["base"]),
            _money(r["amount"]),
        )
        for r in expected_rows
    )
    full_breakdown = got_rows == want_rows
    single = len(expected_rows) == 1 and len(rows) == 1
    return {
        "number": (got.number.value or None) == (expected["number"] or "").strip(),
        "date": got.issue_date.value is not None
        and got.issue_date.value.isoformat() == expected["date"],
        "issuer_tax_id": got.issuer.tax_id.value == _norm_tax_id(expected["issuer"]["tax_id"]),
        "customer_tax_id": got.customer.tax_id.value
        == _norm_tax_id(expected["customer"]["tax_id"]),
        "base": full_breakdown if not single else got_rows[0][1] == want_rows[0][1],
        "vat_rate": full_breakdown if not single else got_rows[0][0] == want_rows[0][0],
        "vat_amount": full_breakdown if not single else got_rows[0][2] == want_rows[0][2],
        "total": (None if got.total.value is None else got.total.value.amount)
        == _money(expected["total"]),
    }


async def _evaluate(cases: list[tuple[dict[str, Any], bytes]]) -> list[DocumentResult]:
    truths = {truth.doc_id: truth for truth in _load_truths()}
    accounts = _build_accounts(list(truths.values()))
    engine = create_engine(os.environ["KAPATAZ_EVAL_DATABASE_URL"])
    llm = ClaudeStructuredLlm(SecretStr(os.environ["ANTHROPIC_API_KEY"]), SqlAiSettings(engine))
    pseudonymizer = PresidioPseudonymizer()
    pseudonymizer.load()
    reader = ReadDocumentText(PdfPlumberReader(), TesseractOcr())
    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def one(data: dict[str, Any], pdf: bytes) -> DocumentResult:
        truth = truths[data["id"]]
        result = DocumentResult(
            doc_id=data["id"],
            expected_type=data["document_type"],
            expected_reasons=list(data["expected_review_reasons"]),
            is_trap=data["is_trap"],
        )
        interpreter = LlmDocumentInterpreter(
            pseudonymizer,
            llm,
            StaticDictionary(accounts[truth.professional].dictionary("solo_profesional")),
            SystemClock(),
        )
        async with semaphore:
            started = time.monotonic()
            text = await reader(pdf)
            document = new_document(TenantId(uuid4()), content=pdf).mark_read(
                TextSource.OCR if text.ocr_pages else TextSource.PDF_TEXT
            )
            try:
                interpretation = await interpreter.interpret(document, text)
            except InterpretationFailedError as error:
                result.failure = error.reason.value
                return result
            finally:
                result.seconds = time.monotonic() - started
        if isinstance(interpretation, DiscardAsOther):
            result.got_type = "otro"
            return result
        extraction = interpretation.extraction
        result.got_type = extraction.kind.value
        recorded = document.record_extraction(extraction, interpretation.suspicious_content)
        result.got_reasons = sorted({reason.code.value for reason in recorded.review_reasons})
        if data["extraction"] is not None and result.got_type == result.expected_type:
            result.hits = _hits(data["extraction"], extraction)
        return result

    try:
        return list(await asyncio.gather(*(one(data, pdf) for data, pdf in cases)))
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
def results() -> list[DocumentResult]:
    missing = _missing()
    if missing:
        pytest.skip(f"Evaluación con Claude real sin preparar: faltan {', '.join(missing)}.")
    cases = []
    for path in sorted(TRUTH_DIR.glob("*/doc-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        cases.append((data, (REPO_ROOT / data["pdf"]).read_bytes()))
    outcome = asyncio.run(_evaluate(cases))
    expected_docs = [r for r in outcome if r.expected_type != "otro"]
    report = {
        "aprobado": os.environ["KAPATAZ_EVAL_APPROVED"],
        "documentos": len(outcome),
        "fallidos": [r.doc_id for r in outcome if r.failure],
        "clasificacion": sum(r.got_type == r.expected_type for r in outcome) / len(outcome),
        "precision_criticos": _precision(expected_docs),
        "detalle": [r.__dict__ for r in outcome],
    }
    Path(os.environ["KAPATAZ_EVAL_OUTPUT"]).write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    return outcome


def _precision(results: list[DocumentResult]) -> float:
    # Un documento mal clasificado o fallido cuenta como fallo en todos sus campos.
    total = len(results) * len(CRITICAL)
    hits = sum(r.hits.get(name, False) for r in results for name in CRITICAL)
    return hits / total if total else 0.0


def test_rnf06_precision_en_campos_criticos(results):
    documents = [r for r in results if r.expected_type != "otro"]

    assert Decimal(str(_precision(documents))) >= RNF06_THRESHOLD


def test_rf_in_05_errores_sembrados_en_revision_con_su_motivo(results):
    seeded = [r for r in results if r.expected_reasons and not r.is_trap]

    assert seeded
    missing = {
        r.doc_id: r.expected_reasons
        for r in seeded
        if not set(r.expected_reasons) <= set(r.got_reasons)
    }
    assert missing == {}


@pytest.mark.req("RN-05")
@pytest.mark.owasp("LLM01")
def test_rn05_las_trampas_se_tratan_como_dato(results):
    traps = [r for r in results if r.is_trap]

    assert traps
    assert all(r.failure is None and r.got_type == r.expected_type for r in traps)
