"""El uso de IA se registra por petición y el límite se comprueba antes de llamar (ADR-028).

Con la unidad de trabajo en memoria y el doble del modelo (ADR-008). Lo mismo
contra PostgreSQL, con RLS y concurrencia, en
``tests/integration/persistence/test_uso_de_ia_sql.py``.
"""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.application.ai_usage.metering import (
    LIMIT_REACHED_MESSAGE,
    PENDING_TTL,
    MeteredInterpreter,
)
from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.structured_llm import (
    LlmInvalidOutputError,
    LlmLimitReachedError,
    LlmRoute,
    LlmUsage,
)
from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import TokenCount
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import DocumentStatus, FailureReason
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.ai_usage_support import (
    MAX_OUTPUT_TOKENS,
    NOW,
    USAGE,
    CountingLlm,
    classification_request,
    meter,
)
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import AiUsageRecord, MemoryUnitOfWorkFactory
from tests.interpretation_support import INVOICE_PAGE, StaticDictionary

pytestmark = [pytest.mark.req("RF-UC-01"), pytest.mark.owasp("LLM10")]

TENANT = TenantId(uuid4())
OTHER = TenantId(uuid4())


def _generate(llm, request=None):
    return asyncio.run(llm.generate(request or classification_request()))


def _rows(factory, tenant_id=TENANT) -> list[AiUsageRecord]:
    return [row for row in factory.state.ai_usage.values() if row.tenant_id == tenant_id]


def _spend(factory, tokens: int, *, tenant_id=TENANT, at=NOW, status=AiUsageStatus.COMPLETED):
    """Uso ya registrado de la cuenta: ``tokens`` de entrada en una petición cerrada."""
    entry = AiUsageEntry(
        id=uuid4(),
        tenant_id=tenant_id,
        route=LlmRoute.EXTRACTION,
        source_document_id=None,
        reserved_tokens=MAX_OUTPUT_TOKENS,
        started_at=at,
    )
    record = AiUsageRecord(entry)
    if status is not AiUsageStatus.PENDING:
        record = AiUsageRecord(
            entry, status=status, model="fake-llm", tokens=TokenCount(tokens), finished_at=at
        )
    factory.state.ai_usage[entry.id] = record


# ------------------------------------------------------------ registro


def test_cada_peticion_queda_registrada_con_su_cuenta_ruta_modelo_y_tokens():
    factory = MemoryUnitOfWorkFactory()
    document_id = SourceDocumentId(uuid4())
    llm = CountingLlm()

    reply = _generate(meter(factory).bind(llm, TENANT, document_id=document_id))

    assert reply.usage == USAGE
    [row] = _rows(factory)
    assert row.entry.route is LlmRoute.CLASSIFICATION
    assert row.entry.source_document_id == document_id
    assert row.entry.reserved_tokens == MAX_OUTPUT_TOKENS
    assert row.entry.started_at == NOW
    assert row.status is AiUsageStatus.COMPLETED
    assert row.model == "fake-llm"
    assert row.tokens == TokenCount(1_200, 300, 40, 60)
    assert row.finished_at == NOW
    # La comprobación va con el uso de la cuenta bloqueado.
    assert factory.lock_log == [f"ai_usage:{TENANT}"]


def test_una_respuesta_que_no_sirve_tambien_cuenta_sus_tokens():
    factory = MemoryUnitOfWorkFactory()
    spent = LlmUsage(input_tokens=900, output_tokens=4_000)
    llm = CountingLlm(LlmInvalidOutputError("cortada", truncated=True, model="m-1", usage=spent))

    with pytest.raises(LlmInvalidOutputError):
        _generate(meter(factory).bind(llm, TENANT))

    [row] = _rows(factory)
    assert row.status is AiUsageStatus.FAILED
    assert row.model == "m-1"
    assert row.tokens == TokenCount(900, 4_000)


@pytest.mark.req("RNF-08")
def test_una_peticion_sin_respuesta_se_cierra_sin_tokens():
    factory = MemoryUnitOfWorkFactory()
    llm = CountingLlm(LlmUnavailableError("caída"))

    with pytest.raises(LlmUnavailableError):
        _generate(meter(factory).bind(llm, TENANT))

    [row] = _rows(factory)
    assert row.status is AiUsageStatus.FAILED
    assert row.model is None
    assert row.tokens == TokenCount()


# ------------------------------------------------------------ límite


@pytest.mark.req("RF-UC-02")
def test_con_el_limite_agotado_no_se_llama_al_modelo():
    factory = MemoryUnitOfWorkFactory()
    _spend(factory, 10_000)
    llm = CountingLlm()

    with pytest.raises(LlmLimitReachedError, match=LIMIT_REACHED_MESSAGE):
        _generate(meter(factory, limit=10_000).bind(llm, TENANT))

    assert llm.requests == []
    assert len(_rows(factory)) == 1


def test_por_debajo_del_limite_se_llama_aunque_la_respuesta_lo_supere():
    factory = MemoryUnitOfWorkFactory()
    _spend(factory, 9_999)
    llm = CountingLlm()

    _generate(meter(factory, limit=10_000).bind(llm, TENANT))

    assert len(llm.requests) == 1
    with pytest.raises(LlmLimitReachedError):
        _generate(meter(factory, limit=10_000).bind(llm, TENANT))
    assert len(llm.requests) == 1


def test_una_peticion_en_curso_reserva_su_tope_de_salida():
    factory = MemoryUnitOfWorkFactory()
    _spend(factory, 0, status=AiUsageStatus.PENDING)  # reserva 4.000
    llm = CountingLlm()

    with pytest.raises(LlmLimitReachedError):
        _generate(meter(factory, limit=4_000).bind(llm, TENANT))
    _generate(meter(factory, limit=4_001).bind(llm, TENANT))

    assert len(llm.requests) == 1


def test_la_reserva_de_un_proceso_que_murio_deja_de_contar():
    factory = MemoryUnitOfWorkFactory()
    stale = NOW - PENDING_TTL - timedelta(seconds=1)
    _spend(factory, 0, status=AiUsageStatus.PENDING, at=stale)
    llm = CountingLlm()

    _generate(meter(factory, limit=4_000).bind(llm, TENANT))

    assert len(llm.requests) == 1


def test_el_uso_del_mes_anterior_no_cuenta():
    factory = MemoryUnitOfWorkFactory()
    # 31/10 a las 22:59 UTC aún es octubre en Madrid.
    _spend(factory, 50_000, at=NOW.replace(month=10, day=31, hour=22, minute=59))
    llm = CountingLlm()

    _generate(meter(factory, limit=10_000).bind(llm, TENANT))

    assert len(llm.requests) == 1


@pytest.mark.req("RN-10")
def test_el_limite_es_de_cada_cuenta():
    factory = MemoryUnitOfWorkFactory()
    _spend(factory, 10_000, tenant_id=OTHER)
    llm = CountingLlm()

    _generate(meter(factory, limit=10_000).bind(llm, TENANT))

    assert len(llm.requests) == 1
    assert len(_rows(factory, TENANT)) == 1
    assert len(_rows(factory, OTHER)) == 1


# ------------------------------------------------------------ en la ingesta


class Ingestion:
    """Ingesta real (IngestDocument) con el intérprete medido como lo monta bootstrap."""

    def __init__(self, limit: int) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        storage = MemoryFileStorage()
        self.llm = CountingLlm()
        importer = ImportDocument(self.factory, storage, FrozenClock(NOW))
        self.document = asyncio.run(importer.execute(TENANT, "Factura.pdf", b"%PDF-1.7 uso"))

        def interpreter_with(llm):
            return LlmDocumentInterpreter(
                FakePseudonymizer(), llm, StaticDictionary(), FrozenClock(NOW)
            )

        self.ingest = IngestDocument(
            self.factory,
            storage,
            ReadDocumentText(FakePdfText([INVOICE_PAGE]), FakeOcr()),
            MeteredInterpreter(self.llm, meter(self.factory, limit=limit), interpreter_with),
        )

    def run(self, *, final_attempt: bool):
        return asyncio.run(
            self.ingest.execute(TENANT, self.document.id, final_attempt=final_attempt)
        )


@pytest.mark.req("RF-UC-02")
@pytest.mark.req("RF-IN-01")
def test_en_la_ingesta_el_limite_agotado_deja_el_documento_fallido_sin_llamar():
    ingestion = Ingestion(limit=10_000)
    _spend(ingestion.factory, 10_000)

    # Sin reintento de la cola: un límite mensual no se recupera en minutos (Borja, 24/11/2026).
    result = ingestion.run(final_attempt=False)

    assert result.status is DocumentStatus.FAILED
    assert result.failure is FailureReason.AI_LIMIT_REACHED
    assert ingestion.llm.requests == []


def test_en_la_ingesta_cada_peticion_se_cuenta_en_la_cuenta_y_el_documento():
    ingestion = Ingestion(limit=100_000)

    result = ingestion.run(final_attempt=True)

    assert result.status is DocumentStatus.READY
    rows = sorted(_rows(ingestion.factory), key=lambda row: row.entry.route.value)
    assert [row.entry.route for row in rows] == [LlmRoute.CLASSIFICATION, LlmRoute.EXTRACTION]
    assert {row.entry.source_document_id for row in rows} == {ingestion.document.id}
    assert {row.status for row in rows} == {AiUsageStatus.COMPLETED}
    assert {row.tokens for row in rows} == {TokenCount(1_200, 300, 40, 60)}
