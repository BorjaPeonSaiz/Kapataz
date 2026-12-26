"""Cero compras guardadas como ventas, y cero ventas como compras (RN-14, docs/04 §4.8).

Cada documento de los dos lotes sintéticos (los 156 de ``evals/extraction/`` y los de
compras, ``evals/purchases/``) pasa por la ingesta y la aprobación de verdad, con la
unidad de trabajo en memoria y un LLM falso que extrae lo que dice la verdad de
referencia. Dos veces: con la clase buena y con la contraria, como si el clasificador
se equivocara siempre. Lo que las separa entonces es la regla del servidor (el NIF del
emisor), no el modelo.

La aprobación acepta todos los avisos que se pueden aceptar: lo que no se guarda es
porque el dominio no lo permite. Los recuentos son exactos y son los de docs/04 §7:
si cambian los lotes, cambian los dos.
"""

import asyncio
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from estimate_eval_cost import truth_responder
from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.ports.pseudonymizer import AccountDictionary
from kapataz.application.use_cases.documents.approve_document import ApproveDocument
from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.errors import ApprovalBlockedError
from kapataz.domain.documents.review import ReviewReasonCode
from kapataz.domain.documents.source_document import DocumentStatus, SourceDocument
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from measure_ingestion import PURCHASES_DIR, TRUTH_DIR
from tests.billing_support import SEED_AT, save_issuer
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.interpretation_support import StaticDictionary

pytestmark = pytest.mark.req("RN-14")

OPPOSITE = {
    "factura": "factura_proveedor",
    "presupuesto": "oferta_proveedor",
    "factura_proveedor": "factura",
    "albaran_proveedor": "factura",
    "oferta_proveedor": "presupuesto",
}
EVERY_CODE = frozenset(ReviewReasonCode)


@dataclass
class Outcome:
    """Dónde acaba cada documento de un lote, y los motivos con los que llegó a revisión."""

    sales: set[str] = field(default_factory=set)
    purchases: set[str] = field(default_factory=set)
    discarded: set[str] = field(default_factory=set)
    blocked: set[str] = field(default_factory=set)
    reasons: dict[str, set[str]] = field(default_factory=dict)


def _is_supplier(truth: Mapping[str, Any]) -> bool:
    return str(truth["document_type"]).endswith("_proveedor")


def _load(directory: Path) -> dict[str, dict[str, Any]]:
    found = {}
    for path in sorted(directory.glob("*/doc-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        found[data["id"]] = data
    return found


LOTS = {"ajuste": _load(TRUTH_DIR), "compras": _load(PURCHASES_DIR)}


class Account:
    """La cuenta de un profesional del dataset, con su NIF en «Mis datos»."""

    def __init__(self) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.storage = MemoryFileStorage()
        self.clock = FrozenClock(SEED_AT)
        self.tenant_id = TenantId(uuid4())

    async def ingest(self, truth: Mapping[str, Any]) -> SourceDocument:
        content = f"%PDF-1.7 {truth['id']}".encode()
        imported = await ImportDocument(self.factory, self.storage, self.clock).execute(
            self.tenant_id, "documento.pdf", content
        )
        ingest = IngestDocument(
            self.factory,
            self.storage,
            ReadDocumentText(FakePdfText(["Texto del documento"]), FakeOcr()),
            LlmDocumentInterpreter(
                FakePseudonymizer(),
                FakeStructuredLlm(responder=truth_responder(truth)),
                StaticDictionary(AccountDictionary(())),
                self.clock,
            ),
            photos=FakePhotoConverter(),
        )
        await ingest.execute(self.tenant_id, imported.id, final_attempt=True)
        return self.factory.state.documents[imported.id]

    async def approve(self, document: SourceDocument) -> None:
        await ApproveDocument(self.factory, self.clock, FakeSubscriptions()).execute(
            self.tenant_id, document.id, acknowledged=EVERY_CODE
        )


async def _run(truths: Mapping[str, Mapping[str, Any]], *, opposite: bool) -> Outcome:
    outcome = Outcome()
    accounts: dict[str, Account] = {}
    for doc_id, truth in truths.items():
        slug = truth["professional"]
        if slug not in accounts:
            account = accounts[slug] = Account()
            tax_id = TaxId.parse(_professional_tax_id(slug))
            await save_issuer(account.factory, account.tenant_id, tax_id=tax_id)
        account = accounts[slug]
        read = {**truth, "document_type": OPPOSITE[truth["document_type"]]} if opposite else truth
        document = await account.ingest(read)
        if document.status is DocumentStatus.DISCARDED:
            outcome.discarded.add(doc_id)
            continue
        outcome.reasons[doc_id] = {reason.code.value for reason in document.review_reasons}
        try:
            await account.approve(document)
        except ApprovalBlockedError:
            outcome.blocked.add(doc_id)
        if document.id in account.factory.state.historical:
            outcome.sales.add(doc_id)
        if document.id in account.factory.state.purchases:
            outcome.purchases.add(doc_id)
    return outcome


def _professional_tax_id(slug: str) -> str:
    accounts = json.loads((PURCHASES_DIR / "accounts.json").read_text(encoding="utf-8"))
    return next(a["owner"]["tax_id"] for a in accounts["accounts"] if a["professional"] == slug)


def _of_a_supplier(lot: str) -> set[str]:
    return {doc_id for doc_id, truth in LOTS[lot].items() if _is_supplier(truth)}


@pytest.fixture(scope="module", params=["ajuste", "compras"])
def lot(request) -> str:
    return str(request.param)


@pytest.fixture(scope="module")
def right(lot: str) -> Outcome:
    return asyncio.run(_run(LOTS[lot], opposite=False))


@pytest.fixture(scope="module")
def wrong(lot: str) -> Outcome:
    truths = {k: t for k, t in LOTS[lot].items() if t["document_type"] in OPPOSITE}
    return asyncio.run(_run(truths, opposite=True))


def test_con_la_clase_buena_cada_documento_acaba_en_su_lado(lot: str, right: Outcome) -> None:
    suppliers = _of_a_supplier(lot)

    assert right.sales & suppliers == set()
    assert right.purchases - suppliers == set()
    counts = Counter(
        ventas=len(right.sales),
        compras=len(right.purchases),
        descartados=len(right.discarded),
        bloqueados=len(right.blocked),
    )
    assert (
        counts
        == {
            "ajuste": {"ventas": 148, "compras": 4, "descartados": 4, "bloqueados": 0},
            "compras": {"ventas": 2, "compras": 38, "descartados": 0, "bloqueados": 2},
        }[lot]
    )


def test_con_la_clase_contraria_no_se_guarda_ninguno(lot: str, wrong: Outcome) -> None:
    assert wrong.sales == set()
    assert wrong.purchases == set()
    assert len(wrong.blocked) == {"ajuste": 152, "compras": 42}[lot]
    # Lo para la regla del emisor, no que falte algún dato.
    assert all("emisor_dudoso" in reasons for reasons in wrong.reasons.values())


@pytest.mark.req("RF-IN-05")
def test_los_motivos_de_revision_son_los_de_la_verdad(lot: str, right: Outcome) -> None:
    expected = {
        doc_id: set(truth["expected_review_reasons"])
        for doc_id, truth in LOTS[lot].items()
        if doc_id not in right.discarded
    }
    assert right.reasons == expected
