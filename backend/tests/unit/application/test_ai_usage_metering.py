"""El uso de IA se registra por petición y el límite se comprueba antes de llamar (ADR-028).

Con la unidad de trabajo en memoria y el doble del modelo (ADR-008). Lo mismo
contra PostgreSQL, con RLS y concurrencia, en
``tests/integration/persistence/test_uso_de_ia_sql.py``.
"""

import asyncio
import json
import math
from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.application.ai_usage.metering import (
    LIMIT_REACHED_MESSAGE,
    PENDING_TTL,
    REQUEST_OVERHEAD_TOKENS,
    RESERVATION_CHARS_PER_TOKEN,
    MeteredInterpreter,
    estimated_input_tokens,
    reserved_tokens,
)
from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.interpretation.schemas import output_json_schema
from kapataz.application.ports.ai_usage import AiUsageEntry, AiUsageStatus
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.pseudonymizer import AccountDictionary, AliasTable
from kapataz.application.ports.structured_llm import (
    DocumentPagePrompt,
    LlmInvalidOutputError,
    LlmLimitReachedError,
    LlmNotConfiguredError,
    LlmRoute,
    LlmUsage,
    render_document,
)
from kapataz.application.use_cases.import_document import ImportDocument
from kapataz.application.use_cases.ingest_document import IngestDocument, RetryIngestionError
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import TokenCount
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import DocumentStatus, FailureReason, TextSource
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.static_ai_settings import StaticAiSettings
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.ai_usage_support import (
    MAX_OUTPUT_TOKENS,
    NOW,
    RESERVED_TOKENS,
    USAGE,
    CountingLlm,
    classification_request,
    meter,
)
from tests.billing_support import save_issuer
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import AiUsageRecord, MemoryUnitOfWorkFactory
from tests.interpretation_support import INVOICE_PAGE, PROFESSIONAL_NIF, StaticDictionary

pytestmark = [pytest.mark.req("RF-UC-01"), pytest.mark.owasp("LLM10")]

TENANT = TenantId(uuid4())
OTHER = TenantId(uuid4())


def _generate(llm, request=None):
    return asyncio.run(llm.generate(request or classification_request()))


def _sanitized(chars: int):
    """Una página seudonimizada de ``chars`` caracteres, acuñada por el doble."""
    return asyncio.run(
        FakePseudonymizer().pseudonymize(
            "x" * chars, dictionary=AccountDictionary(), aliases=AliasTable()
        )
    )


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
    assert row.entry.reserved_tokens == RESERVED_TOKENS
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


def test_una_ruta_sin_configurar_no_reserva_ni_deja_una_fila_fallida():
    factory = MemoryUnitOfWorkFactory()
    llm = CountingLlm()
    settings = StaticAiSettings()

    with pytest.raises(LlmNotConfiguredError):
        _generate(meter(factory, settings=settings).bind(llm, TENANT))

    assert settings.reads == [LlmRoute.CLASSIFICATION]
    assert _rows(factory) == []
    assert llm.requests == []


def test_una_peticion_cancelada_por_el_tope_de_tiempo_se_cierra_y_la_cancelacion_sigue():
    # El tope de la ingesta (``asyncio.timeout``) cancela la llamada a mitad:
    # la entrada no se queda pendiente y la cancelación llega a quien la pidió.
    factory = MemoryUnitOfWorkFactory()
    llm = CountingLlm(delay_seconds=60)

    async def with_deadline():
        async with asyncio.timeout(0.01):
            await meter(factory).bind(llm, TENANT).generate(classification_request())

    with pytest.raises(TimeoutError):
        asyncio.run(with_deadline())

    [row] = _rows(factory)
    assert row.status is AiUsageStatus.FAILED
    assert row.model is None
    assert row.tokens == TokenCount()
    assert row.finished_at == NOW


def test_una_peticion_cancelada_otra_vez_mientras_se_cierra_termina_de_cerrarse():
    # Una segunda cancelación durante la escritura no la interrumpe.
    factory = MemoryUnitOfWorkFactory()
    llm = CountingLlm(delay_seconds=60)
    usage_meter = meter(factory)
    settle = usage_meter.settle
    settling = asyncio.Event()

    async def slow_settle(*args, **kwargs):
        settling.set()
        await asyncio.sleep(0.05)
        await settle(*args, **kwargs)

    usage_meter.settle = slow_settle  # type: ignore[method-assign]

    async def cancel_twice():
        task = asyncio.create_task(usage_meter.bind(llm, TENANT).generate(classification_request()))
        await asyncio.sleep(0.01)
        task.cancel()
        await settling.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.1)

    asyncio.run(cancel_twice())

    [row] = _rows(factory)
    assert row.status is AiUsageStatus.FAILED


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


def test_la_reserva_cuenta_la_entrada_estimada_ademas_del_tope_de_salida():
    request = classification_request()
    chars = (
        len(request.system.text)
        + len(render_document(request.document))
        + len(request.task.text)
        + len(
            json.dumps(
                output_json_schema(request.output), ensure_ascii=False, separators=(",", ":")
            )
        )
    )

    estimated = estimated_input_tokens(request)

    assert estimated == math.ceil(chars / RESERVATION_CHARS_PER_TOKEN) + REQUEST_OVERHEAD_TOKENS
    # Ponderada (Bloque 6): la salida cuesta 5 veces la entrada (CostWeights).
    assert reserved_tokens(request) == estimated + 5 * MAX_OUTPUT_TOKENS
    # El factor es prudente: más tokens que el escenario pesimista de docs/04 (1,7).
    assert RESERVATION_CHARS_PER_TOKEN < 1.7


def test_la_entrada_estimada_crece_con_el_documento():
    page = DocumentPagePrompt(1, TextSource.PDF_TEXT, _sanitized(15_000))

    small = estimated_input_tokens(classification_request())
    big = estimated_input_tokens(classification_request(document=(page,)))

    assert big - small >= 15_000 / RESERVATION_CHARS_PER_TOKEN


@pytest.mark.req("RF-UC-02")
def test_un_documento_grande_en_curso_frena_a_la_siguiente_peticion():
    # Con solo el tope de salida (4.000), la segunda cabría en 8.000; con la
    # entrada del documento, no.
    factory = MemoryUnitOfWorkFactory()
    page = DocumentPagePrompt(1, TextSource.PDF_TEXT, _sanitized(6_000))
    request = classification_request(document=(page,))
    llm = CountingLlm(delay_seconds=0.2)
    metered = meter(factory, limit=8_000).bind(llm, TENANT)

    async def together():
        return await asyncio.gather(
            metered.generate(request), metered.generate(request), return_exceptions=True
        )

    results = asyncio.run(together())

    assert reserved_tokens(request) > 8_000
    assert len(llm.requests) == 1
    assert sum(isinstance(result, LlmLimitReachedError) for result in results) == 1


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

    def __init__(self, limit: int, *, global_limit: int | None = None) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        storage = MemoryFileStorage()
        self.llm = CountingLlm()
        # El NIF que emite la factura del intérprete: sin él sería de emisor dudoso (RN-14).
        asyncio.run(save_issuer(self.factory, TENANT, tax_id=TaxId(PROFESSIONAL_NIF)))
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
            MeteredInterpreter(
                self.llm,
                meter(self.factory, limit=limit, global_limit=global_limit),
                interpreter_with,
            ),
            photos=FakePhotoConverter(),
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


@pytest.mark.req("RF-UC-02")
@pytest.mark.req("RF-IN-01")
@pytest.mark.req("RNF-08")
def test_en_la_ingesta_el_tope_global_deja_la_ia_no_disponible_sin_llamar_ni_contar():
    # La cuenta no ha gastado su límite: el documento no lo dice (Borja,
    # 08/12/2026). Se trata como una caída del modelo: la cola lo repite, sin
    # llamar a Claude ni contar uso, y en el último intento queda reintentable.
    ingestion = Ingestion(limit=100_000, global_limit=50_000)
    _spend(ingestion.factory, 50_000, tenant_id=OTHER)

    with pytest.raises(RetryIngestionError) as raised:
        ingestion.run(final_attempt=False)
    assert raised.value.reason is FailureReason.AI_UNAVAILABLE

    result = ingestion.run(final_attempt=True)

    assert result.status is DocumentStatus.FAILED
    assert result.failure is FailureReason.AI_UNAVAILABLE
    assert result.failure.is_retriable
    assert ingestion.llm.requests == []
    assert _rows(ingestion.factory) == []


@pytest.mark.req("RF-UC-02")
@pytest.mark.req("RF-IN-01")
def test_en_la_ingesta_con_los_dos_limites_alcanzados_manda_el_de_la_cuenta():
    ingestion = Ingestion(limit=10_000, global_limit=10_000)
    _spend(ingestion.factory, 10_000)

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
