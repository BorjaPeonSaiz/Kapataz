"""IngestDocument con un documento de fotos: conversión, borrado y «Repite la foto» (RF-IN-10).

ADR-010: las fotos se convierten en el PDF del documento y se borran. Solo se
conservan entre los reintentos automáticos: al darlo por fallido también se
borran, y subirlas otra vez lo reactiva. Una vez convertidas, sigue como un
escaneado, y una página que el OCR lee con poca confianza deja el documento
fallido sin llamar a Claude.
"""

import asyncio
from uuid import uuid4

import pytest

from kapataz.application.ports.photos import PhotoRejectionReason
from kapataz.application.use_cases.import_document import (
    ImportDocument,
    photos_file_key,
    source_file_key,
)
from kapataz.application.use_cases.ingest_document import (
    MIN_PHOTO_OCR_CONFIDENCE,
    IngestDocument,
    IngestionResult,
    RetryIngestionError,
)
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.errors import DuplicateDocumentError
from kapataz.domain.documents.source_document import (
    DocumentOrigin,
    DocumentStatus,
    FailureReason,
    TextSource,
)
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from tests.billing_support import SEED_AT
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.unit.application.test_ingest_document import ScriptedInterpreter

pytestmark = pytest.mark.req("RF-IN-10")

PHOTOS = (b"\xff\xd8\xff hoja 1", b"\xff\xd8\xff hoja 2")
LOW = MIN_PHOTO_OCR_CONFIDENCE - 1


class FlakyConverter(FakePhotoConverter):
    """Falla de forma inesperada las primeras ``failures`` veces."""

    def __init__(self, failures: int) -> None:
        super().__init__()
        self.failures = failures

    async def to_pdf(self, photos):
        if self.failures:
            self.failures -= 1
            msg = "Fallo inesperado (simulado)."
            raise RuntimeError(msg)
        return await super().to_pdf(photos)


class Setup:
    def __init__(self, *, photos=None, ocr=None, pdf=None, converter=None) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.storage = MemoryFileStorage()
        self.tenant_id = TenantId(uuid4())
        self.interpreter = ScriptedInterpreter(None, None)
        self.converter = converter or FakePhotoConverter()
        self.importer = ImportDocument(self.factory, self.storage, FrozenClock(SEED_AT))
        self.document = self.upload(photos or PHOTOS)
        self.ingest = IngestDocument(
            self.factory,
            self.storage,
            ReadDocumentText(
                pdf or FakePdfText(["", ""], scanned=[1, 2]),
                ocr or FakeOcr({1: "FACTURA 2026-001", 2: "Total 121,00"}),
            ),
            self.interpreter,
            photos=self.converter,
        )

    def upload(self, photos=PHOTOS):
        return asyncio.run(self.importer.execute_photos(self.tenant_id, photos))

    def give_up(self, reason=FailureReason.INTERNAL):
        """Lo que hace el worker tras el último intento, un corte o el tiempo agotado."""
        return asyncio.run(self.ingest.record_failure(self.tenant_id, self.document.id, reason))

    def run(self, *, tenant_id=None, final_attempt: bool = False):
        return asyncio.run(
            self.ingest.execute(
                tenant_id or self.tenant_id, self.document.id, final_attempt=final_attempt
            )
        )

    @property
    def stored(self):
        return self.factory.state.documents[self.document.id]

    @property
    def photos_left(self) -> bool:
        return photos_file_key(self.document) in self.storage.files

    @property
    def pdf(self) -> bytes | None:
        return self.storage.files.get(source_file_key(self.document))


def test_las_fotos_se_convierten_en_el_pdf_se_borran_y_se_leen_con_ocr():
    ocr = FakeOcr({1: "FACTURA 2026-001", 2: "Total 121,00"})
    setup = Setup(ocr=ocr)

    assert setup.run() == IngestionResult(DocumentStatus.READ)
    assert setup.converter.received == [PHOTOS]
    assert setup.pdf is not None
    assert setup.pdf.startswith(b"%PDF-")
    assert not setup.photos_left
    assert setup.stored.origin is DocumentOrigin.PHOTO
    assert setup.stored.text_source is TextSource.OCR
    # El OCR las lee como fotos, no como un escaneado.
    assert ocr.photos == [1, 2]
    assert setup.interpreter.calls == [(DocumentStatus.READ, "FACTURA 2026-001\fTotal 121,00")]


@pytest.mark.parametrize(
    ("reason", "failure"),
    [
        (PhotoRejectionReason.TOO_LARGE, FailureReason.PHOTO_TOO_LARGE),
        (PhotoRejectionReason.INVALID, FailureReason.PHOTO_INVALID),
    ],
)
def test_una_foto_rechazada_falla_a_la_primera_y_se_borra(reason, failure):
    setup = Setup(converter=FakePhotoConverter(reject=reason))

    assert setup.run(final_attempt=False) == IngestionResult(DocumentStatus.FAILED, failure)
    assert not setup.photos_left
    assert setup.pdf is None
    assert setup.interpreter.calls == []


def test_un_fichero_de_fotos_danado_es_una_foto_no_valida_y_se_borra():
    setup = Setup()
    setup.storage.files[photos_file_key(setup.document)] = b"no son fotos"

    assert setup.run() == IngestionResult(DocumentStatus.FAILED, FailureReason.PHOTO_INVALID)
    assert not setup.photos_left
    assert setup.converter.received == []


def test_un_fallo_pasajero_al_convertir_conserva_las_fotos_para_el_reintento():
    setup = Setup(converter=FlakyConverter(failures=1))

    with pytest.raises(RuntimeError):
        setup.run()
    assert setup.photos_left

    assert setup.run().status is DocumentStatus.READ
    assert setup.converter.received == [PHOTOS]
    assert not setup.photos_left


def test_un_fallo_al_guardar_el_pdf_conserva_las_fotos_para_el_reintento():
    setup = Setup()
    setup.storage.fail_on_save = True

    with pytest.raises(OSError, match="Disco lleno"):
        setup.run()
    assert setup.photos_left

    setup.storage.fail_on_save = False
    assert setup.run().status is DocumentStatus.READ
    assert not setup.photos_left


def test_al_darlo_por_fallido_sin_convertir_borra_las_fotos_y_pide_otras():
    """El worker murió o se agotaron los intentos: ni fotos en disco ni un reintento inútil."""
    setup = Setup()

    assert setup.give_up() == IngestionResult(DocumentStatus.FAILED, FailureReason.PHOTO_INVALID)
    assert not setup.photos_left


def test_ya_convertidas_un_fallo_interno_se_puede_reintentar():
    setup = Setup()
    setup.run()

    assert setup.give_up() == IngestionResult(DocumentStatus.FAILED, FailureReason.INTERNAL)
    assert setup.pdf is not None


def test_si_el_disco_no_deja_borrar_las_fotos_el_documento_falla_igual():
    setup = Setup()
    setup.storage.fail_on_delete = True

    assert setup.give_up().status is DocumentStatus.FAILED


def test_si_el_disco_no_responde_al_darlo_por_fallido_no_se_queda_pendiente():
    # S9b-11: pendiente y sin tarea no se podría ni reintentar ni volver a subir.
    setup = Setup()
    setup.storage.fail_on_delete = setup.storage.fail_on_exists = True

    assert setup.give_up() == IngestionResult(DocumentStatus.FAILED, FailureReason.PHOTO_INVALID)


def test_sin_fotos_ni_pdf_es_una_foto_no_valida():
    """Esperó en la cola más de lo que viven sus fotos."""
    setup = Setup()
    setup.storage.files.clear()

    assert setup.run() == IngestionResult(DocumentStatus.FAILED, FailureReason.PHOTO_INVALID)


@pytest.mark.req("RF-IN-07")
def test_subir_otra_vez_las_fotos_de_un_documento_fallido_lo_reactiva():
    setup = Setup(ocr=FakeOcr({1: "FACT", 2: "T0tal"}, confidence={1: LOW}))
    assert setup.run().failure is FailureReason.PHOTO_UNREADABLE
    assert source_file_key(setup.document) in setup.storage.files

    again = setup.upload()

    assert again.id == setup.document.id
    assert (again.status, again.failure) == (DocumentStatus.UPLOADED, None)
    assert setup.stored == again
    assert setup.photos_left
    # El PDF de antes se vuelve a hacer.
    assert setup.pdf is None
    assert len(setup.factory.state.queued) == 2
    assert setup.run().failure is FailureReason.PHOTO_UNREADABLE
    assert setup.converter.received == [PHOTOS, PHOTOS]


@pytest.mark.req("RF-IN-07")
def test_si_no_fallo_por_sus_fotos_sigue_siendo_un_duplicado():
    setup = Setup()
    with pytest.raises(DuplicateDocumentError):
        setup.upload()

    setup.run()
    setup.give_up()
    # Tiene su PDF: se reintenta con su botón, sin subir nada.
    with pytest.raises(DuplicateDocumentError):
        setup.upload()
    assert len(setup.factory.state.queued) == 1


def test_si_la_reactivacion_no_se_guarda_el_documento_sigue_fallido_y_sin_fotos(monkeypatch):
    setup = Setup(converter=FakePhotoConverter(reject=PhotoRejectionReason.INVALID))
    setup.run()

    setup.storage.fail_on_save = True
    with pytest.raises(OSError, match="Disco lleno"):
        setup.upload()

    assert setup.stored.failure is FailureReason.PHOTO_INVALID
    assert not setup.photos_left
    assert len(setup.factory.state.queued) == 1


@pytest.mark.parametrize("page", [1, 2])
def test_una_pagina_que_no_se_lee_bien_es_repite_la_foto_sin_llamar_a_claude(page):
    setup = Setup(ocr=FakeOcr({1: "FACT", 2: "T0tal"}, confidence={page: LOW}))

    result = setup.run(final_attempt=False)

    assert result == IngestionResult(DocumentStatus.FAILED, FailureReason.PHOTO_UNREADABLE)
    assert setup.interpreter.calls == []
    assert not setup.photos_left
    assert not FailureReason.PHOTO_UNREADABLE.is_retriable


def test_una_foto_que_agota_el_ocr_no_se_repite():
    # S9b-14: cinco intentos serían hasta 25 minutos de worker con cinco fotos.
    setup = Setup(ocr=FakeOcr(timeout=True))

    result = setup.run(final_attempt=False)

    assert result == IngestionResult(DocumentStatus.FAILED, FailureReason.PHOTO_UNREADABLE)
    assert setup.interpreter.calls == []


def test_otro_fallo_del_ocr_con_una_foto_se_reintenta():
    setup = Setup(ocr=FakeOcr(fail=True))

    with pytest.raises(RetryIngestionError) as raised:
        setup.run(final_attempt=False)

    assert raised.value.reason is FailureReason.INTERNAL


def test_en_el_umbral_la_foto_se_lee():
    setup = Setup(ocr=FakeOcr({1: "a", 2: "b"}, confidence={1: MIN_PHOTO_OCR_CONFIDENCE}))

    assert setup.run().status is DocumentStatus.READ


@pytest.mark.req("RF-IN-01")
def test_un_pdf_escaneado_con_poca_confianza_no_es_repite_la_foto():
    factory = MemoryUnitOfWorkFactory()
    storage = MemoryFileStorage()
    tenant_id = TenantId(uuid4())
    importer = ImportDocument(factory, storage, FrozenClock(SEED_AT))
    document = asyncio.run(importer.execute(tenant_id, "Escaneado.pdf", b"%PDF-1.7"))
    ingest = IngestDocument(
        factory,
        storage,
        ReadDocumentText(FakePdfText([""], scanned=[1]), FakeOcr({1: "x"}, confidence={1: 5.0})),
        ScriptedInterpreter(None),
        photos=FakePhotoConverter(),
    )

    result = asyncio.run(ingest.execute(tenant_id, document.id, final_attempt=False))

    assert result == IngestionResult(DocumentStatus.READ)
    assert factory.state.documents[document.id].origin is DocumentOrigin.SCAN


def test_si_el_pdf_ya_estaba_guardado_se_borran_las_fotos_y_sigue():
    """Un intento anterior guardó el PDF y se cortó antes de borrar las fotos."""
    setup = Setup()
    setup.storage.files[source_file_key(setup.document)] = b"%PDF-1.4 de antes"

    assert setup.run().status is DocumentStatus.READ
    assert setup.pdf == b"%PDF-1.4 de antes"
    assert not setup.photos_left


def test_ya_convertidas_no_se_vuelven_a_convertir():
    setup = Setup()
    setup.run()

    # La tarea repetida (o el rescate de un descartado) vuelve a leer el documento.
    assert setup.run().status is DocumentStatus.READ
    assert setup.converter.received == [PHOTOS]


@pytest.mark.req("RN-10")
def test_la_tarea_con_otra_cuenta_no_toca_el_documento_ni_sus_fotos():
    setup = Setup()

    assert setup.run(tenant_id=TenantId(uuid4())) == IngestionResult(None)
    assert setup.photos_left
    assert setup.converter.received == []
    assert setup.stored.status is DocumentStatus.UPLOADED


class VanishingConverter(FakePhotoConverter):
    """Mientras convierte las fotos, alguien borra el documento y sus ficheros (ADR-039)."""

    def __init__(self) -> None:
        super().__init__()
        self.setup: Setup | None = None

    async def to_pdf(self, photos):
        pdf = await super().to_pdf(photos)
        assert self.setup is not None
        self.setup.factory.state.documents.clear()
        self.setup.storage.files.clear()
        return pdf


@pytest.mark.req("RF-CF-04")
def test_si_el_documento_se_borra_a_mitad_no_queda_el_pdf_que_acaba_de_guardar():
    converter = VanishingConverter()
    setup = converter.setup = Setup(converter=converter)

    assert setup.run() == IngestionResult(status=None)
    assert setup.converter.received == [PHOTOS]
    assert setup.interpreter.calls == []
    assert setup.storage.files == {}
