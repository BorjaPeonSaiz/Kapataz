"""Ingesta de un documento importado: la tarea de la cola (ADR-026, RF-IN-01 a RF-IN-05).

Pasos, con el documento de la cuenta de la tarea (RLS, ADR-024):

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

from collections.abc import Callable
from dataclasses import dataclass

from kapataz.application.ports.file_storage import FileStoragePort, StoredFileNotFoundError
from kapataz.application.ports.ingestion import (
    DiscardAsOther,
    DocumentInterpreterPort,
    Interpretation,
    InterpretationFailedError,
)
from kapataz.application.ports.pdf import (
    DocumentText,
    OcrError,
    PdfRejectedError,
    PdfRejectionReason,
)
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.import_document import source_file_key
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import (
    DocumentStatus,
    FailureReason,
    SourceDocument,
    TextSource,
)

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
    ) -> None:
        self._uow_factory = uow_factory
        self._storage = storage
        self._read_text = read_text
        self._interpreter = interpreter

    async def execute(
        self, tenant_id: TenantId, document_id: SourceDocumentId, *, final_attempt: bool
    ) -> IngestionResult:
        """Procesa el documento. Lanza ``RetryIngestionError`` si hay que repetirlo."""
        document = await self._load(tenant_id, document_id)
        if document is None or document.status not in _PENDING:
            # Otra cuenta (no se ve), borrado o ya procesado: nada que hacer.
            return _result(document)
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
                    return _result(document)
            interpretation = await self._interpreter.interpret(document, text)
        except (_IngestionFailedError, InterpretationFailedError) as failure:
            if failure.reason.is_retried_automatically and not final_attempt:
                raise RetryIngestionError(failure.reason) from failure
            return await self.record_failure(tenant_id, document_id, failure.reason)
        if interpretation is None:
            return _result(document)
        return _result(
            await self._change(
                tenant_id,
                document_id,
                {DocumentStatus.READ},
                lambda current: _interpreted(current, interpretation),
            )
        )

    async def record_failure(
        self, tenant_id: TenantId, document_id: SourceDocumentId, reason: FailureReason
    ) -> IngestionResult:
        """Deja el documento en ``failed`` con su motivo, si aún estaba pendiente."""
        return _result(
            await self._change(
                tenant_id, document_id, _PENDING, lambda current: current.fail(reason)
            )
        )

    async def _load(
        self, tenant_id: TenantId, document_id: SourceDocumentId
    ) -> SourceDocument | None:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.documents.get(document_id)

    async def _text(self, document: SourceDocument) -> DocumentText:
        try:
            content = await self._storage.read(source_file_key(document))
        except StoredFileNotFoundError as error:
            raise _IngestionFailedError(FailureReason.INTERNAL) from error
        try:
            return await self._read_text(content)
        except PdfRejectedError as error:
            raise _IngestionFailedError(failure_for(error.reason)) from error
        except OcrError as error:
            # Sin binario, sin idioma o sin tiempo: puede salir bien otra vez.
            raise _IngestionFailedError(FailureReason.INTERNAL) from error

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


def _interpreted(document: SourceDocument, interpretation: Interpretation) -> SourceDocument:
    if isinstance(interpretation, DiscardAsOther):
        return document.discard_as_other(interpretation.other)
    return document.record_extraction(interpretation.extraction, interpretation.suspicious_content)


def _result(document: SourceDocument | None) -> IngestionResult:
    if document is None:
        return IngestionResult(status=None)
    return IngestionResult(status=document.status, failure=document.failure)
