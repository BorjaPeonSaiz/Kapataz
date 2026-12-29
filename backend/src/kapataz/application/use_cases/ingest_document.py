"""Ingesta de un documento importado: la tarea de la cola (ADR-026, RF-IN-01 a RF-IN-05).

Pasos, con el documento de la cuenta de la tarea (RLS, ADR-024):

0. Si es un documento de fotos (RF-IN-10, ADR-010), convertirlas en su PDF con
   ``PhotoConverterPort`` y borrarlas. Solo se conservan entre los reintentos
   automáticos: al dar el documento por fallido también se borran. Después
   sigue como un escaneado, y si alguna página se lee con una confianza media
   por debajo de ``MIN_PHOTO_OCR_CONFIDENCE`` o agota el OCR, queda fallido con
   ``photo_unreadable`` («Repite la foto») sin llamar a Claude.
1. Leer el PDF de ``FileStoragePort`` y su texto con ``ReadDocumentText``
   (capa de texto u OCR). El documento pasa a ``read``.
2. Interpretarlo con ``DocumentInterpreterPort``: descartarlo como «otro»
   (RF-IN-02) o registrar la extracción del modelo, que lo deja en revisión o
   listo para aprobar (RF-IN-03 a RF-IN-05). Es el enganche de la fase 3; sin
   intérprete, el documento se queda leído.

Cada cambio de estado es su propia transacción, con el documento bloqueado:
leer, hacer OCR o llamar a la IA tarda, y no se hace con una transacción
abierta. Así, además, cada paso se ve en el progreso (SSE) en cuanto ocurre. Si
el documento ya no está en el estado esperado (la tarea llega repetida o el
usuario lo ha cambiado), la tarea no hace nada.

Fallos (RF-IN-01; un PDF que falla no detiene los demás):

- Lo que no va a salir bien al repetir (PDF cifrado, ilegible o enorme, o con
  más texto del que se envía a Claude) deja el documento en ``failed`` con su
  motivo, a la primera.
- Una extracción inválida (la IA rehúsa o no devuelve lo pedido, o la API
  rechaza la petición con un 400) o el límite de IA agotado tampoco se repiten
  solos: quedan en ``failed`` y el usuario puede reintentarlo a mano.
- Lo que puede salir bien más tarde (OCR, IA no disponible) se reintenta:
  ``RetryIngestionError`` le pide a la cola que lo repita con espera. En el
  último intento, el documento queda en ``failed`` con su motivo.
- Un error inesperado lo trata quien llama (el worker): lo registra, lo
  reintenta y, en el último intento, lo apunta con ``record_failure``.
"""

import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from kapataz.application.photo_bundle import unpack_photos
from kapataz.application.ports.file_storage import (
    FileKey,
    FileNamespace,
    FileStoragePort,
    StoredFileAlreadyExistsError,
    StoredFileNotFoundError,
)
from kapataz.application.ports.ingestion import (
    DiscardAsOther,
    DocumentInterpreterPort,
    Interpretation,
    InterpretationFailedError,
)
from kapataz.application.ports.pdf import (
    DocumentText,
    OcrError,
    OcrTimeoutError,
    PdfRejectedError,
    PdfRejectionReason,
)
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.photos import (
    PhotoConverterPort,
    PhotoRejectedError,
    PhotoRejectionReason,
)
from kapataz.application.use_cases.documents.common import check_duplicate, professional_tax_id
from kapataz.application.use_cases.import_document import photos_file_key, source_file_key
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import (
    DocumentOrigin,
    DocumentStatus,
    FailureReason,
    SourceDocument,
    TextSource,
)

# Confianza media del OCR (0 a 100) por debajo de la cual una página de una
# foto no se lee bien (RF-IN-10). Fijada con 200 fotos simuladas (docs/04
# §7.10); se revisa con las reales (D8).
MIN_PHOTO_OCR_CONFIDENCE: Final = 79.0

_PHOTO_REJECTIONS = {
    PhotoRejectionReason.TOO_LARGE: FailureReason.PHOTO_TOO_LARGE,
    PhotoRejectionReason.INVALID: FailureReason.PHOTO_INVALID,
}

_PENDING = frozenset({DocumentStatus.UPLOADED, DocumentStatus.READ})

# Por qué no se lee un PDF, en los motivos del documento. Los tres son
# definitivos: el mismo PDF fallará igual.
_REJECTIONS = {
    PdfRejectionReason.ENCRYPTED: FailureReason.ENCRYPTED,
    PdfRejectionReason.TOO_LARGE: FailureReason.TOO_LARGE,
    PdfRejectionReason.TOO_MANY_PAGES: FailureReason.TOO_LARGE,
    PdfRejectionReason.PAGE_TOO_LARGE: FailureReason.TOO_LARGE,
    PdfRejectionReason.TOO_MUCH_TEXT: FailureReason.TOO_LARGE,
    PdfRejectionReason.NOT_A_PDF: FailureReason.UNREADABLE,
    PdfRejectionReason.MALFORMED: FailureReason.UNREADABLE,
    PdfRejectionReason.NO_PAGES: FailureReason.UNREADABLE,
    PdfRejectionReason.TOO_COMPLEX: FailureReason.UNREADABLE,
}


def failure_for(reason: PdfRejectionReason) -> FailureReason:
    return _REJECTIONS[reason]


class RetryIngestionError(Exception):
    """Fallo que puede salir bien más tarde: la cola repite la tarea con espera."""

    def __init__(self, reason: FailureReason) -> None:
        self.reason = reason
        super().__init__(reason.message)


class _IngestionFailedError(Exception):
    def __init__(self, reason: FailureReason) -> None:
        self.reason = reason
        super().__init__(reason.message)


@dataclass(frozen=True, slots=True)
class IngestionResult:
    """Cómo queda el documento: ``status`` None si no existe en la cuenta de la tarea."""

    status: DocumentStatus | None
    failure: FailureReason | None = None


class IngestDocument:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        storage: FileStoragePort,
        read_text: ReadDocumentText,
        interpreter: DocumentInterpreterPort,
        *,
        photos: PhotoConverterPort,
    ) -> None:
        self._uow_factory = uow_factory
        self._storage = storage
        self._read_text = read_text
        self._interpreter = interpreter
        self._photos = photos

    async def execute(
        self, tenant_id: TenantId, document_id: SourceDocumentId, *, final_attempt: bool
    ) -> IngestionResult:
        """Procesa el documento. Lanza ``RetryIngestionError`` si hay que repetirlo."""
        document = await self._load(tenant_id, document_id)
        if document is None or document.status not in _PENDING:
            # Otra cuenta (no se ve), borrado o ya procesado: nada que hacer.
            return await self._stopped(document, tenant_id, document_id)
        try:
            text = await self._text(document)
            if document.status is DocumentStatus.UPLOADED:
                source = TextSource.OCR if text.ocr_pages else TextSource.PDF_TEXT
                document = await self._change(
                    tenant_id,
                    document_id,
                    {DocumentStatus.UPLOADED},
                    lambda current: current.mark_read(source),
                )
                if document is None or document.status is not DocumentStatus.READ:
                    return await self._stopped(document, tenant_id, document_id)
            interpretation = await self._interpreter.interpret(document, text)
        except (_IngestionFailedError, InterpretationFailedError) as failure:
            if failure.reason.is_retried_automatically and not final_attempt:
                raise RetryIngestionError(failure.reason) from failure
            return await self.record_failure(tenant_id, document_id, failure.reason)
        if interpretation is None:
            return _result(document)
        return _result(await self._record(tenant_id, document_id, interpretation))

    async def _record(
        self, tenant_id: TenantId, document_id: SourceDocumentId, interpretation: Interpretation
    ) -> SourceDocument | None:
        """Descarta el documento o registra su extracción, con el emisor (RN-14) y el duplicado.

        El NIF del profesional se lee en la misma transacción: el que cuenta es
        el que hay al registrarla, no el de cuando empezó la tarea.
        """
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.documents.get_for_update(document_id)
            if current is None or current.status is not DocumentStatus.READ:
                return current
            if isinstance(interpretation, DiscardAsOther):
                changed = current.discard_as_other(interpretation.other)
            else:
                extracted = current.record_extraction(
                    interpretation.extraction,
                    interpretation.suspicious_content,
                    professional_tax_id=await professional_tax_id(uow),
                )
                changed = await check_duplicate(uow, extracted)
            await uow.documents.save(changed)
            await uow.commit()
        return changed

    async def record_failure(
        self, tenant_id: TenantId, document_id: SourceDocumentId, reason: FailureReason
    ) -> IngestionResult:
        """Deja el documento en ``failed`` con su motivo, si aún estaba pendiente.

        Las fotos sin convertir se borran con el documento bloqueado y antes de
        confirmar: si el usuario las sube otra vez, no se borran las nuevas.
        """
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.documents.get_for_update(document_id)
            if current is None or current.status not in _PENDING:
                return await self._stopped(current, tenant_id, document_id)
            if current.origin is DocumentOrigin.PHOTO:
                reason = await self._discard_photos(current, reason)
            failed = current.fail(reason)
            await uow.documents.save(failed)
            await uow.commit()
        return _result(failed)

    async def _stopped(
        self,
        document: SourceDocument | None,
        tenant_id: TenantId,
        document_id: SourceDocumentId,
    ) -> IngestionResult:
        """La tarea no tiene nada que hacer. Si el documento ya no existe, borra sus ficheros.

        Al vaciar la demostración (ADR-039), esta tarea puede guardar el PDF de unas
        fotos después de borrarse la carpeta, y nadie más sabría que está ahí.
        """
        if document is None:
            for namespace in FileNamespace:
                with contextlib.suppress(OSError):
                    await self._storage.delete(FileKey(tenant_id, namespace, document_id))
        return _result(document)

    async def _discard_photos(
        self, document: SourceDocument, reason: FailureReason
    ) -> FailureReason:
        """Borra las fotos de un documento que falla y da el motivo que le queda (RF-IN-10).

        Sin fotos ni PDF, reintentarlo no lleva a nada: el motivo pasa a ser
        ``photo_invalid``, que se resuelve subiéndolas otra vez.
        """
        # Si el disco no deja borrarlas, el documento falla igual y las recoge
        # ``SweepOrphanPhotos``.
        with contextlib.suppress(OSError):
            await self._storage.delete(photos_file_key(document))
        if reason.is_photo_failure:
            return reason
        # Si el disco no responde, se da por perdido el PDF: volver a subir las
        # fotos lo rehace, y el documento no se queda pendiente sin tarea.
        with contextlib.suppress(OSError):
            if await self._storage.exists(source_file_key(document)):
                return reason
        return FailureReason.PHOTO_INVALID

    async def _load(
        self, tenant_id: TenantId, document_id: SourceDocumentId
    ) -> SourceDocument | None:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.documents.get(document_id)

    async def _text(self, document: SourceDocument) -> DocumentText:
        photo = document.origin is DocumentOrigin.PHOTO
        if photo:
            await self._convert_photos(document)
        try:
            content = await self._storage.read(source_file_key(document))
        except StoredFileNotFoundError as error:
            # Un documento de fotos sin fotos ni PDF no se arregla repitiendo:
            # esperó más de lo que viven sus fotos (``SweepOrphanPhotos``).
            reason = FailureReason.PHOTO_INVALID if photo else FailureReason.INTERNAL
            raise _IngestionFailedError(reason) from error
        try:
            text = await self._read_text(content, photo=photo)
        except PdfRejectedError as error:
            raise _IngestionFailedError(failure_for(error.reason)) from error
        except OcrError as error:
            # Una foto que agota el tiempo lo agotaría en cada reintento. Lo demás
            # (sin binario, sin idioma) puede salir bien otra vez.
            exhausted = photo and isinstance(error, OcrTimeoutError)
            reason = FailureReason.PHOTO_UNREADABLE if exhausted else FailureReason.INTERNAL
            raise _IngestionFailedError(reason) from error
        if photo and _unreadable(text):
            raise _IngestionFailedError(FailureReason.PHOTO_UNREADABLE)
        return text

    async def _convert_photos(self, document: SourceDocument) -> None:
        """Fotos → PDF del documento, y fuera las fotos (RF-IN-10).

        Si ya no están, ya se convirtieron en un intento anterior. Si la
        conversión falla, siguen ahí para el reintento automático, y si no hay
        otro, las borra ``record_failure``: un fallo no deja una foto con su
        ubicación GPS en el disco.
        """
        key = photos_file_key(document)
        try:
            bundle = await self._storage.read(key)
        except StoredFileNotFoundError:
            return
        try:
            photos = unpack_photos(bundle)
        except ValueError as error:
            raise _IngestionFailedError(FailureReason.PHOTO_INVALID) from error
        try:
            pdf = await self._photos.to_pdf(photos)
        except PhotoRejectedError as error:
            raise _IngestionFailedError(_PHOTO_REJECTIONS[error.reason]) from error
        # Si ya está, un intento anterior lo guardó y se cortó antes de borrar
        # las fotos.
        with contextlib.suppress(StoredFileAlreadyExistsError):
            await self._storage.save(source_file_key(document), pdf)
        await self._storage.delete(key)

    async def _change(
        self,
        tenant_id: TenantId,
        document_id: SourceDocumentId,
        expected: set[DocumentStatus] | frozenset[DocumentStatus],
        change: Callable[[SourceDocument], SourceDocument],
    ) -> SourceDocument | None:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            current = await uow.documents.get_for_update(document_id)
            if current is None or current.status not in expected:
                return current
            changed = change(current)
            await uow.documents.save(changed)
            await uow.commit()
        return changed


def _unreadable(text: DocumentText) -> bool:
    """Alguna página del OCR se lee con menos confianza de la mínima («Repite la foto»)."""
    return any(
        page.source is TextSource.OCR
        and page.ocr_confidence is not None
        and page.ocr_confidence < MIN_PHOTO_OCR_CONFIDENCE
        for page in text.pages
    )


def _result(document: SourceDocument | None) -> IngestionResult:
    if document is None:
        return IngestionResult(status=None)
    return IngestionResult(status=document.status, failure=document.failure)
