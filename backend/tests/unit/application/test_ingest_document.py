"""IngestDocument: la tarea de la cola lee, interpreta y deja cada fallo con su motivo (ADR-026)."""

import asyncio
from uuid import uuid4

import pytest

from kapataz.application.ports.ingestion import (
    DiscardAsOther,
    ExtractedDocument,
    InterpretationFailedError,
)
from kapataz.application.ports.pdf import PdfRejectionReason
from kapataz.application.use_cases.import_document import ImportDocument, source_file_key
from kapataz.application.use_cases.ingest_document import (
    IngestDocument,
    IngestionResult,
    RetryIngestionError,
    failure_for,
)
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.review import SuspiciousContent, SuspiciousContentSource
from kapataz.domain.documents.source_document import (
    DocumentStatus,
    FailureReason,
    OtherDocumentKind,
    TextSource,
)
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from tests.billing_support import SEED_AT
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.unit.domain.document_factories import extraction

pytestmark = pytest.mark.req("RF-IN-01")


class ScriptedInterpreter:
    """Devuelve (o lanza) lo que se le da, una vez por llamada, y apunta qué recibe."""

    def __init__(self, *outcomes: object) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[tuple[DocumentStatus, str]] = []

    async def interpret(self, document, text):
        self.calls.append((document.status, text.text))
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class Setup:
    def __init__(self, interpreter=None, *, pdf=None, ocr=None) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.storage = MemoryFileStorage()
        self.tenant_id = TenantId(uuid4())
        self.interpreter = interpreter or ScriptedInterpreter(None)
        importer = ImportDocument(self.factory, self.storage, FrozenClock(SEED_AT))
        self.document = asyncio.run(importer.execute(self.tenant_id, "Factura.pdf", b"%PDF-1.7"))
        self.ingest = IngestDocument(
            self.factory,
            self.storage,
            ReadDocumentText(
                pdf or FakePdfText(["Factura F-1", "Total 1.210,00"]), ocr or FakeOcr()
            ),
            self.interpreter,
            photos=FakePhotoConverter(),
        )

    def run(self, *, final_attempt: bool = False, tenant_id=None, document_id=None):
        return asyncio.run(
            self.ingest.execute(
                tenant_id or self.tenant_id,
                document_id or self.document.id,
                final_attempt=final_attempt,
            )
        )

    @property
    def stored(self):
        return self.factory.state.documents[self.document.id]


def test_sin_interprete_el_documento_queda_leido():
    setup = Setup()

    assert setup.run() == IngestionResult(DocumentStatus.READ)
    assert setup.stored.text_source is TextSource.PDF_TEXT
    # El intérprete recibe el documento ya leído y su texto.
    assert setup.interpreter.calls == [(DocumentStatus.READ, "Factura F-1\fTotal 1.210,00")]


def test_un_escaneado_queda_leido_por_ocr():
    ocr = FakeOcr({1: "Factura"})
    setup = Setup(pdf=FakePdfText(["", "Total"], scanned=[1]), ocr=ocr)
    setup.run()
    assert ocr.photos == []
    assert setup.stored.text_source is TextSource.OCR


@pytest.mark.req("RF-IN-03")
def test_con_la_extraccion_del_modelo_queda_en_revision_o_lista():
    found = (SuspiciousContent(SuspiciousContentSource.TEXT, 1),)
    setup = Setup(ScriptedInterpreter(ExtractedDocument(extraction(), found)))

    result = setup.run()

    # El contenido sospechoso siempre deja un motivo (RF-IN-05): en revisión.
    assert result == IngestionResult(DocumentStatus.NEEDS_REVIEW)
    assert setup.stored.extraction is not None
    assert setup.stored.suspicious_content == found


@pytest.mark.req("RF-IN-02")
def test_un_otro_se_descarta_con_su_motivo():
    setup = Setup(ScriptedInterpreter(DiscardAsOther(OtherDocumentKind.SUPPLIER_INVOICE)))

    assert setup.run().status is DocumentStatus.DISCARDED
    assert setup.stored.discard_reason == (
        "No se importa: es una factura de un proveedor: recibida, no emitida por ti."
    )


@pytest.mark.parametrize(
    ("reason", "failure"),
    [
        (PdfRejectionReason.ENCRYPTED, FailureReason.ENCRYPTED),
        (PdfRejectionReason.TOO_MANY_PAGES, FailureReason.TOO_LARGE),
        (PdfRejectionReason.MALFORMED, FailureReason.UNREADABLE),
        (PdfRejectionReason.TOO_COMPLEX, FailureReason.UNREADABLE),
    ],
)
def test_un_pdf_que_no_se_lee_falla_a_la_primera_con_su_motivo(reason, failure):
    setup = Setup(pdf=FakePdfText(reject=reason))

    result = setup.run(final_attempt=False)

    assert result == IngestionResult(DocumentStatus.FAILED, failure)
    assert not failure.is_retriable
    assert setup.interpreter.calls == []


def test_cada_rechazo_del_pdf_tiene_un_motivo_definitivo():
    for reason in PdfRejectionReason:
        assert not failure_for(reason).is_retriable


@pytest.mark.parametrize(
    "ocr", [FakeOcr(fail=True), FakeOcr(timeout=True)], ids=["fallo", "tiempo"]
)
def test_un_fallo_del_ocr_se_reintenta_y_en_el_ultimo_intento_queda_fallido(ocr):
    setup = Setup(pdf=FakePdfText(["", "x"], scanned=[1]), ocr=ocr)

    with pytest.raises(RetryIngestionError) as raised:
        setup.run(final_attempt=False)
    assert raised.value.reason is FailureReason.INTERNAL
    # Entre intentos, el usuario no ve un fallo: el documento sigue pendiente.
    assert setup.stored.status is DocumentStatus.UPLOADED

    assert setup.run(final_attempt=True) == IngestionResult(
        DocumentStatus.FAILED, FailureReason.INTERNAL
    )


@pytest.mark.req("RNF-08")
def test_la_ia_caida_se_reintenta_desde_leido_y_al_final_queda_fallido():
    setup = Setup(
        ScriptedInterpreter(
            InterpretationFailedError(FailureReason.AI_UNAVAILABLE),
            InterpretationFailedError(FailureReason.AI_UNAVAILABLE),
        )
    )

    with pytest.raises(RetryIngestionError):
        setup.run()
    assert setup.stored.status is DocumentStatus.READ

    # El reintento vuelve a leer el texto y no repite el paso a leído.
    result = setup.run(final_attempt=True)
    assert result == IngestionResult(DocumentStatus.FAILED, FailureReason.AI_UNAVAILABLE)
    assert [status for status, _ in setup.interpreter.calls] == [DocumentStatus.READ] * 2


def test_una_extraccion_invalida_no_se_reintenta_en_la_cola():
    # Cada intento son llamadas de pago que casi seguro fallan igual (Borja, 24/11/2026).
    setup = Setup(ScriptedInterpreter(InterpretationFailedError(FailureReason.INVALID_EXTRACTION)))

    assert setup.run(final_attempt=False) == IngestionResult(
        DocumentStatus.FAILED, FailureReason.INVALID_EXTRACTION
    )
    assert len(setup.interpreter.calls) == 1


def test_un_fallo_definitivo_de_la_ia_no_se_reintenta():
    setup = Setup(ScriptedInterpreter(InterpretationFailedError(FailureReason.UNREADABLE)))
    assert setup.run().failure is FailureReason.UNREADABLE


def test_sin_el_fichero_se_reintenta_como_fallo_interno():
    setup = Setup()
    asyncio.run(setup.storage.delete(source_file_key(setup.document)))

    with pytest.raises(RetryIngestionError):
        setup.run()
    assert setup.run(final_attempt=True).failure is FailureReason.INTERNAL


def test_una_tarea_repetida_no_vuelve_a_procesar_el_documento():
    setup = Setup(ScriptedInterpreter(DiscardAsOther(OtherDocumentKind.UNKNOWN)))
    setup.run()

    assert setup.run() == IngestionResult(DocumentStatus.DISCARDED)
    assert len(setup.interpreter.calls) == 1


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_una_tarea_con_el_documento_de_otra_cuenta_no_lo_ve_ni_lo_toca():
    setup = Setup()

    result = setup.run(tenant_id=TenantId(uuid4()))

    assert result == IngestionResult(status=None)
    assert setup.stored.status is DocumentStatus.UPLOADED
    assert setup.interpreter.calls == []


def test_record_failure_solo_cambia_un_documento_pendiente():
    setup = Setup(ScriptedInterpreter(DiscardAsOther(OtherDocumentKind.UNKNOWN)))
    setup.run()

    result = asyncio.run(
        setup.ingest.record_failure(setup.tenant_id, setup.document.id, FailureReason.INTERNAL)
    )

    assert result == IngestionResult(DocumentStatus.DISCARDED)
