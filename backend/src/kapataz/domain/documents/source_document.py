"""Agregado SourceDocument: un PDF importado y su paso por la ingesta (RF-IN-01 a RF-IN-09, RN-08).

Estados y transiciones::

    uploaded ──mark_read──▶ read ──discard_as_other──▶ discarded
       ▲  │                   │  ▲                        │
       │  └──fail──▶ failed ◀─┘  └──────reclassify───────┘
       └────retry────┘        │
                              └──record_extraction──▶ needs_review / ready
                                                         │   ▲  correct
                                                         ▼   │
                                  approved ◀──approve── needs_review / ready
                                     │                     │      ▲
                                     └──exclude──▶ excluded ◀─exclude
                                                      └──reopen──┘

    failed / discarded ──exclude──▶ excluded ──reopen──▶ failed / discarded

- ``needs_review`` («requiere revisión») tiene al menos un motivo; ``ready``
  («listo para aprobar»), ninguno. Los dos esperan al usuario: todo documento
  se revisa antes de contar (RF-IN-06), cuadre o no.
- No hay un estado «extraído»: al registrar la extracción se valida en el
  mismo paso (función pura), así que el documento sale ya en revisión o listo.
- ``discarded`` es lo que el clasificador da por «otro» (RF-IN-02), con un
  motivo visible. ``reclassify`` lo rescata si el clasificador se equivocó:
  el mismo PDF no se puede volver a subir, porque su hash ya está (RF-IN-07).
- ``excluded`` lo decide el usuario y retira el documento de todo (RN-08). Si
  estaba aprobado, el caso de uso borra su histórico en la misma transacción.
  ``reopen`` lo devuelve a revisión, y aprobarlo otra vez crea otro histórico:
  así un histórico nunca se modifica (RF-IN-09).
- También se excluye un ``failed`` o un ``discarded`` (Borja, 25/11/2026): un
  fallo definitivo no se reintenta y, sin excluirlo, se quedaría para siempre
  entre los que tienen problemas. El excluido conserva lo que traía (su
  extracción, su motivo de fallo o su descarte, nunca dos) y ``reopen`` lo
  devuelve a donde estaba: a revisión, a ``failed`` o a ``discarded``. Así
  reabrir deshace la exclusión, salvo la aprobación, que no se recupera:
  aprobar es siempre un paso del usuario que crea un histórico nuevo.
- **Emisor dudoso** (RN-14, ADR-036): al registrar la extracción, y al
  corregirla, se comparan sus NIF con el del profesional. La duda se guarda
  (``issuer_doubt``) y bloquea la aprobación hasta que casan o el usuario elige
  la clase (``kind_chosen``). Corregir otro campo no la da por resuelta.
- **Posible duplicado** (RF-IN-05): ``duplicate_of`` es otro documento de la
  cuenta con el mismo emisor, número y fecha. Lo busca el caso de uso al
  extraer, corregir, reabrir y aprobar, y lo apunta con ``with_duplicate``.
- Un documento de un proveedor se aprueba como los demás, pero acaba en una
  compra (``domain.purchases``), nunca en el histórico de ventas.
- ``failed`` es un fallo técnico, con su motivo. Solo se reintenta lo que
  puede salir bien la segunda vez (Claude caído, RNF-08; límite de IA).

Solo ``approved`` cuenta para consultas, precios y búsquedas (RN-08).
"""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Self
from uuid import UUID

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.duplicates import duplicate_key
from kapataz.domain.documents.errors import (
    ApprovalBlockedError,
    InvalidDocumentTransitionError,
    InvalidSourceDocumentError,
)
from kapataz.domain.documents.extraction import DocumentKind, Extraction, ExtractionOrigin
from kapataz.domain.documents.historical import (
    HistoricalInvoice,
    HistoricalQuote,
    historical_from,
)
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.issuer import IssuerDoubt, issuer_doubt
from kapataz.domain.documents.review import (
    ReviewReason,
    ReviewReasonCode,
    SuspiciousContent,
    pending_for_approval,
    review_reasons,
)
from kapataz.domain.redaction import masked_repr, name_repr
from kapataz.domain.spain_time import spain_date

# Nombre de fichero que se enseña en la lista y en la revisión. 255 es el
# límite habitual de un nombre de fichero en los sistemas de ficheros.
MAX_FILENAME_LENGTH = 255
_FORBIDDEN_FILENAME_CHARS = frozenset("/\\")


class DocumentStatus(StrEnum):
    UPLOADED = "uploaded"
    READ = "read"
    NEEDS_REVIEW = "needs_review"
    READY = "ready"
    APPROVED = "approved"
    DISCARDED = "discarded"
    EXCLUDED = "excluded"
    FAILED = "failed"


_IN_REVIEW = frozenset({DocumentStatus.NEEDS_REVIEW, DocumentStatus.READY})
# Estados que siempre tienen extracción; un excluido la tiene si venía de ellos.
_EXTRACTED = _IN_REVIEW | {DocumentStatus.APPROVED}
_WITH_TEXT = _EXTRACTED | {DocumentStatus.READ, DocumentStatus.DISCARDED, DocumentStatus.EXCLUDED}
# Lo que el usuario puede excluir (RN-08): lo extraído, lo fallido y lo descartado.
# Lo que aún está en la cola (uploaded, read) no: la tarea lo está cambiando.
_EXCLUDABLE = _EXTRACTED | {DocumentStatus.FAILED, DocumentStatus.DISCARDED}


class TextSource(StrEnum):
    """De dónde salió el texto: la capa de texto del PDF o el OCR de un escaneado."""

    PDF_TEXT = "pdf_text"
    OCR = "ocr"


class DocumentOrigin(StrEnum):
    """Cómo llegó el documento (RF-IN-01, ADR-010).

    ``photo`` se fija al subir fotos (``ImportPhotos``): el servidor las
    convierte en el PDF del documento y las borra (RF-IN-10). Un PDF se sube
    como ``pdf`` y pasa a ``scan`` al leerlo si su texto sale del OCR.
    """

    PDF = "pdf"
    SCAN = "scan"
    PHOTO = "photo"


# Hojas de un documento de fotos (RF-IN-01): una foto por hoja.
MAX_PHOTOS_PER_DOCUMENT = 5


class OtherDocumentKind(StrEnum):
    """Qué es un documento que no es propio ni de un proveedor (RF-IN-02).

    Lista cerrada, con los valores de la verdad de referencia (ADR-020): el
    motivo de descarte lo escribe el dominio, no el modelo, así que en la
    pantalla nunca aparece texto generado a partir del documento.
    """

    COMMUNITY_LETTER = "carta_comunidad"
    PURCHASE_ORDER = "hoja_de_pedido"
    WORK_REPORT = "parte_de_trabajo"
    UNKNOWN = "desconocido"

    @property
    def discard_message(self) -> str:
        return _DISCARD_MESSAGES[self]

    @property
    def discard_reason(self) -> str:
        """Motivo visible del descarte (RF-IN-02), como frase completa."""
        return f"No se importa: {self.discard_message}."


_DISCARD_MESSAGES = {
    OtherDocumentKind.COMMUNITY_LETTER: "es una carta de una comunidad de propietarios",
    OtherDocumentKind.PURCHASE_ORDER: "es una hoja de pedido",
    OtherDocumentKind.WORK_REPORT: "es un parte de trabajo",
    OtherDocumentKind.UNKNOWN: "no es una factura, un presupuesto ni un albarán",
}


class FailureReason(StrEnum):
    """Por qué no se pudo procesar un documento. No es un motivo de revisión: no hay datos."""

    ENCRYPTED = "encrypted"
    UNREADABLE = "unreadable"
    TOO_LARGE = "too_large"
    PSEUDONYMIZATION_FAILED = "pseudonymization_failed"
    AI_UNAVAILABLE = "ai_unavailable"
    AI_LIMIT_REACHED = "ai_limit_reached"
    INVALID_EXTRACTION = "invalid_extraction"
    INTERNAL = "internal"
    # Solo de un documento de fotos (RF-IN-10). Definitivos: las fotos ya se
    # han borrado y el usuario hace otra, o vuelve a subir las mismas
    # (``reupload_photos``).
    PHOTO_UNREADABLE = "photo_unreadable"
    PHOTO_TOO_LARGE = "photo_too_large"
    PHOTO_INVALID = "photo_invalid"

    @property
    def is_photo_failure(self) -> bool:
        return self in _PHOTO_FAILURES

    @property
    def is_retriable(self) -> bool:
        """Un PDF cifrado, ilegible o enorme lo seguirá siendo; lo demás puede salir bien."""
        return self not in _PERMANENT_FAILURES

    @property
    def is_retried_automatically(self) -> bool:
        """La cola lo repite sola. Una extracción inválida o el límite de IA agotado, no:
        cada intento son llamadas de pago que casi seguro fallan igual, y un límite
        mensual no se recupera en minutos. El usuario puede reintentarlo a mano
        (Borja, 24/11/2026). Un 400 de la API (petición mal hecha) también acaba
        en extracción inválida (Borja, 29/11/2026)."""
        return self.is_retriable and self not in _NOT_RETRIED_AUTOMATICALLY

    @property
    def message(self) -> str:
        return _FAILURE_MESSAGES[self]


_PHOTO_FAILURES = frozenset(
    {FailureReason.PHOTO_UNREADABLE, FailureReason.PHOTO_TOO_LARGE, FailureReason.PHOTO_INVALID},
)
_PERMANENT_FAILURES = (
    frozenset({FailureReason.ENCRYPTED, FailureReason.UNREADABLE, FailureReason.TOO_LARGE})
    | _PHOTO_FAILURES
)
_NOT_RETRIED_AUTOMATICALLY = frozenset(
    {FailureReason.INVALID_EXTRACTION, FailureReason.AI_LIMIT_REACHED},
)
_FAILURE_MESSAGES = {
    FailureReason.ENCRYPTED: "el PDF está protegido con contraseña",
    FailureReason.UNREADABLE: "no se ha podido leer el PDF",
    FailureReason.TOO_LARGE: "el PDF es demasiado grande",
    # RN-11: si la seudonimización falla, no se envía nada a Claude.
    FailureReason.PSEUDONYMIZATION_FAILED: (
        "no se han podido proteger los datos personales antes de usar la IA"
    ),
    FailureReason.AI_UNAVAILABLE: "la IA no está disponible ahora mismo",
    FailureReason.AI_LIMIT_REACHED: "se ha agotado el límite de uso de IA de la cuenta",
    FailureReason.INVALID_EXTRACTION: "la IA no ha devuelto una extracción válida",
    FailureReason.INTERNAL: "ha fallado el procesado del documento",
    FailureReason.PHOTO_UNREADABLE: "la foto no se lee bien: hay que repetirla",
    FailureReason.PHOTO_TOO_LARGE: "la foto tiene demasiados píxeles",
    FailureReason.PHOTO_INVALID: "no se ha podido usar la foto",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class SourceDocument:
    """Documento fuente (``SourceDocument``): un PDF importado del histórico.

    ``kind`` es la clase del documento: None hasta clasificarlo, o la que fija
    el usuario al rescatar un descartado. ``kind_chosen`` es que la ha elegido en
    la revisión, con lo leído delante.
    ``issuer_doubt`` es la duda sobre el emisor que queda sin resolver (RN-14).
    ``extraction`` es la extracción vigente; las anteriores (la del modelo y
    las correcciones) las conserva el repositorio.

    El estado ``needs_review``/``ready`` se decide al registrar o corregir la
    extracción y no se recalcula al leer: si cambian las reglas de revisión, un
    documento guardado sigue cargándose. Aprobar siempre recalcula los motivos.
    """

    id: SourceDocumentId
    tenant_id: TenantId
    filename: str
    content_hash: ContentHash
    uploaded_at: datetime
    status: DocumentStatus
    origin: DocumentOrigin = DocumentOrigin.PDF
    kind: DocumentKind | None = None
    text_source: TextSource | None = None
    discarded_as: OtherDocumentKind | None = None
    failure: FailureReason | None = None
    extraction: Extraction | None = None
    suspicious_content: tuple[SuspiciousContent, ...] = ()
    approved_at: datetime | None = None
    kind_chosen: bool = False
    issuer_doubt: IssuerDoubt | None = None
    duplicate_of: SourceDocumentId | None = None

    def __post_init__(self) -> None:
        _check_filename(self.filename)
        if self.uploaded_at.tzinfo is None:
            raise InvalidSourceDocumentError("La fecha de subida debe llevar zona horaria.")
        self._check_state()

    def __repr__(self) -> str:
        # El nombre del fichero lo pone el usuario y suele llevar el del cliente
        # («Factura-ruiz.pdf»): sale como un nombre, con la inicial.
        return masked_repr(self, filename=name_repr)

    def _check_state(self) -> None:
        status = self.status
        if not self._kept(self.discarded_as, DocumentStatus.DISCARDED):
            raise InvalidSourceDocumentError("Solo un descartado, y siempre, dice qué es.")
        if (self.discarded_as is not None) != (self.kind is DocumentKind.OTHER):
            raise InvalidSourceDocumentError("Solo un descartado es de clase «otro».")
        if not self._kept(self.failure, DocumentStatus.FAILED):
            raise InvalidSourceDocumentError("Solo un fallido, y siempre, lleva su motivo.")
        self._check_origin()
        if not self._kept(self.extraction, *_EXTRACTED):
            raise InvalidSourceDocumentError("Solo un documento extraído tiene extracción.")
        origins = (self.extraction, self.failure, self.discarded_as)
        if status is DocumentStatus.EXCLUDED and sum(o is not None for o in origins) != 1:
            msg = "Un excluido conserva de dónde venía: su extracción, su fallo o su descarte."
            raise InvalidSourceDocumentError(msg)
        if self.extraction is not None and self.kind is not self.extraction.kind:
            raise InvalidSourceDocumentError("La clase del documento es la de su extracción.")
        if self.suspicious_content and self.extraction is None:
            raise InvalidSourceDocumentError("El contenido sospechoso va con su extracción.")
        self._check_doubt()
        self._check_duplicate()
        # Un fallido (también excluido) puede haber fallado antes o después de leerse.
        if status in _WITH_TEXT and self.failure is None and self.text_source is None:
            raise InvalidSourceDocumentError("Un documento leído sabe de dónde salió su texto.")
        if status is DocumentStatus.UPLOADED and self.text_source is not None:
            raise InvalidSourceDocumentError("Un documento sin leer no tiene texto.")
        if (status is DocumentStatus.APPROVED) != (self.approved_at is not None):
            raise InvalidSourceDocumentError("Solo un aprobado, y siempre, lleva su fecha.")
        if self.approved_at is not None and self.approved_at.tzinfo is None:
            raise InvalidSourceDocumentError("La fecha de aprobación debe llevar zona horaria.")

    def _check_doubt(self) -> None:
        if self.issuer_doubt is None:
            return
        if self.extraction is None or self.kind_chosen:
            msg = "Solo es dudoso un documento extraído cuya clase no ha elegido el usuario."
            raise InvalidSourceDocumentError(msg)
        if self.status in (DocumentStatus.READY, DocumentStatus.APPROVED):
            raise InvalidSourceDocumentError("Un documento de emisor dudoso va a revisión.")

    def _check_duplicate(self) -> None:
        if self.duplicate_of is None:
            return
        if self.extraction is None:
            raise InvalidSourceDocumentError("Solo un documento extraído puede ser un duplicado.")
        if self.duplicate_of == self.id:
            raise InvalidSourceDocumentError("Un documento no es un duplicado de sí mismo.")

    def _check_origin(self) -> None:
        if (
            self.failure is not None
            and self.failure.is_photo_failure
            and self.origin is not DocumentOrigin.PHOTO
        ):
            raise InvalidSourceDocumentError("Solo un documento de fotos falla por una foto.")
        if self.origin is DocumentOrigin.SCAN and self.text_source is TextSource.PDF_TEXT:
            raise InvalidSourceDocumentError("Un escaneado se lee con OCR.")

    def _kept(self, value: object, *own: DocumentStatus) -> bool:
        """``value`` está en sus estados (``own``) y en ninguno más, salvo en un excluido.

        El excluido conserva lo que traía del estado del que salió.
        """
        return self.status is DocumentStatus.EXCLUDED or (value is not None) == (self.status in own)

    # ------------------------------------------------------------ alta y lectura

    @classmethod
    def upload(
        cls,
        *,
        id: SourceDocumentId,  # noqa: A002 - el campo del agregado se llama id
        tenant_id: TenantId,
        filename: str,
        content_hash: ContentHash,
        at: datetime,
        origin: DocumentOrigin = DocumentOrigin.PDF,
    ) -> Self:
        """Documento recién subido (RF-IN-01). El duplicado (RF-IN-07) lo detecta el caso de uso."""
        if origin is DocumentOrigin.SCAN:
            raise InvalidSourceDocumentError("Un escaneado se sube como PDF y se sabe al leerlo.")
        return cls(
            id=id,
            tenant_id=tenant_id,
            filename=filename,
            content_hash=content_hash,
            uploaded_at=at,
            status=DocumentStatus.UPLOADED,
            origin=origin,
        )

    def mark_read(self, text_source: TextSource) -> Self:
        """Texto leído. Un PDF cuyo texto sale del OCR pasa a ser un escaneado."""
        self._require(DocumentStatus.UPLOADED)
        origin = self.origin
        if origin is DocumentOrigin.PDF and text_source is TextSource.OCR:
            origin = DocumentOrigin.SCAN
        return replace(self, status=DocumentStatus.READ, text_source=text_source, origin=origin)

    def fail(self, reason: FailureReason) -> Self:
        """Un fallo de un documento no detiene los demás: queda aquí con su motivo."""
        self._require(DocumentStatus.UPLOADED, DocumentStatus.READ)
        return replace(self, status=DocumentStatus.FAILED, failure=reason)

    def retry(self) -> Self:
        self._require(DocumentStatus.FAILED)
        if self.failure is not None and not self.failure.is_retriable:
            msg = f"No se reintenta: {self.failure.message}."
            raise InvalidDocumentTransitionError(msg)
        return replace(self, status=DocumentStatus.UPLOADED, failure=None, text_source=None)

    @property
    def awaits_photos(self) -> bool:
        """Falló por sus fotos, que ya no están: subirlas otra vez lo reactiva (ADR-010)."""
        return (
            self.status is DocumentStatus.FAILED
            and self.failure is not None
            and self.failure.is_photo_failure
        )

    def reupload_photos(self) -> Self:
        """El usuario sube otra vez las mismas fotos: el documento vuelve a empezar."""
        if not self.awaits_photos:
            raise InvalidDocumentTransitionError("El documento no espera otra vez sus fotos.")
        return replace(self, status=DocumentStatus.UPLOADED, failure=None, text_source=None)

    # ------------------------------------------------------------ clasificación (RF-IN-02)

    def discard_as_other(self, other: OtherDocumentKind) -> Self:
        """El clasificador lo da por «otro»: se descarta con un motivo visible."""
        self._require(DocumentStatus.READ)
        if self.kind is not None:
            # El usuario ya dijo qué es al rescatarlo: no se vuelve a descartar.
            raise InvalidDocumentTransitionError("La clase de este documento la fijó el usuario.")
        return replace(
            self,
            status=DocumentStatus.DISCARDED,
            kind=DocumentKind.OTHER,
            discarded_as=other,
        )

    def reclassify(self, kind: DocumentKind) -> Self:
        """El usuario rescata un descartado: vuelve a la cola para extraerlo como ``kind``.

        No cuenta como elegir la clase en la revisión (``kind_chosen``): aún no
        se han leído los NIF, y «es una factura» no dice de quién. Si después no
        casan con ``kind``, el emisor es dudoso como en cualquier otro (RN-14).
        """
        self._require(DocumentStatus.DISCARDED)
        if kind is DocumentKind.OTHER:
            raise InvalidDocumentTransitionError("Ya está descartado como «otro».")
        return replace(self, status=DocumentStatus.READ, kind=kind, discarded_as=None)

    @property
    def discard_reason(self) -> str | None:
        """Motivo visible del descarte (RF-IN-02)."""
        if self.discarded_as is None:
            return None
        return self.discarded_as.discard_reason

    # ------------------------------------------------------------ extracción y revisión

    def record_extraction(
        self,
        extraction: Extraction,
        suspicious_content: tuple[SuspiciousContent, ...] = (),
        *,
        professional_tax_id: TaxId | None,
    ) -> Self:
        """Registra la extracción del modelo y la valida (RF-IN-03 a RF-IN-05, RN-14).

        ``professional_tax_id`` es el NIF de «Mis datos», o None si no lo tiene.
        """
        self._require(DocumentStatus.READ)
        if extraction.origin is not ExtractionOrigin.MODEL:
            raise InvalidDocumentTransitionError("La primera extracción es la del modelo.")
        if self.kind is not None and extraction.kind is not self.kind:
            msg = "La extracción no es de la clase que fijó el usuario."
            raise InvalidDocumentTransitionError(msg)
        return self._with_extraction(
            extraction,
            suspicious_content,
            professional_tax_id=professional_tax_id,
            kind_chosen=False,
        )

    def correct(
        self,
        extraction: Extraction,
        *,
        professional_tax_id: TaxId | None,
        kind_chosen: bool = False,
    ) -> Self:
        """Sustituye la extracción por la corregida en la revisión (RF-IN-06) y revalida.

        ``kind_chosen`` es que el usuario ha elegido la clase en esta
        corrección, que es lo que resuelve un emisor dudoso (RN-14). Una vez
        elegida, las correcciones siguientes la conservan.
        """
        self._require(*_IN_REVIEW)
        if extraction.origin is not ExtractionOrigin.REVIEW:
            raise InvalidDocumentTransitionError("Una corrección es una extracción de revisión.")
        if self.extraction is not None and extraction.id == self.extraction.id:
            raise InvalidDocumentTransitionError("Una corrección es una extracción nueva.")
        if extraction.kind is not self.kind and not kind_chosen:
            raise InvalidDocumentTransitionError("La clase solo la cambia el usuario al elegirla.")
        return self._with_extraction(
            extraction,
            self.suspicious_content,
            professional_tax_id=professional_tax_id,
            kind_chosen=self.kind_chosen or kind_chosen,
        )

    def _with_extraction(
        self,
        extraction: Extraction,
        suspicious_content: tuple[SuspiciousContent, ...],
        *,
        professional_tax_id: TaxId | None,
        kind_chosen: bool,
    ) -> Self:
        # El posible duplicado se quita: lo leído ha cambiado y lo vuelve a
        # buscar el caso de uso.
        doubt = None if kind_chosen else _doubt(extraction, professional_tax_id)
        reasons = review_reasons(extraction, suspicious_content, doubt)
        return replace(
            self,
            status=DocumentStatus.NEEDS_REVIEW if reasons else DocumentStatus.READY,
            kind=extraction.kind,
            extraction=extraction,
            suspicious_content=suspicious_content,
            kind_chosen=kind_chosen,
            issuer_doubt=doubt,
            duplicate_of=None,
        )

    @property
    def is_in_review(self) -> bool:
        """Espera al usuario, con motivos de revisión o sin ellos."""
        return self.status in _IN_REVIEW

    @property
    def duplicate_key(self) -> str | None:
        """Con lo que se buscan sus posibles duplicados (``duplicates.duplicate_key``)."""
        return None if self.extraction is None else duplicate_key(self.extraction)

    def with_duplicate(self, duplicate_of: SourceDocumentId | None) -> Self:
        """Apunta su posible duplicado, o que ya no lo tiene (RF-IN-05). Fuera de revisión, nada."""
        return self._rechecked(duplicate_of, self.issuer_doubt)

    def with_issuer_checked(self, professional_tax_id: TaxId | None) -> Self:
        """Vuelve a comparar los NIF con el de «Mis datos» de ahora (RN-14).

        Pudo cambiar después de leerlo, o el documento es anterior a esta
        comprobación. No cambia nada si el usuario ya eligió la clase en la
        revisión, ni fuera de ella.
        """
        if self.kind_chosen or self.extraction is None:
            return self
        return self._rechecked(self.duplicate_of, _doubt(self.extraction, professional_tax_id))

    def _rechecked(
        self, duplicate_of: SourceDocumentId | None, issuer_doubt: IssuerDoubt | None
    ) -> Self:
        if not self.is_in_review:
            return self
        checked = replace(
            self,
            status=DocumentStatus.NEEDS_REVIEW,
            duplicate_of=duplicate_of,
            issuer_doubt=issuer_doubt,
        )
        if checked.review_reasons:
            return checked
        return replace(checked, status=DocumentStatus.READY)

    @property
    def quick_confirm(self) -> bool:
        return allows_quick_confirm(
            self.status, self.origin, self.review_reasons, extraction=self.extraction
        )

    @property
    def review_reasons(self) -> tuple[ReviewReason, ...]:
        """Motivos de revisión de la extracción vigente, calculados con las reglas actuales."""
        if self.extraction is None:
            return ()
        return review_reasons(
            self.extraction,
            self.suspicious_content,
            self.issuer_doubt,
            duplicate=self.duplicate_of is not None,
        )

    # ------------------------------------------------------------ aprobación y exclusión

    def approve(
        self,
        *,
        historical_id: UUID,
        customer_id: CustomerId,
        acknowledged: frozenset[ReviewReasonCode] = frozenset(),
        at: datetime,
    ) -> tuple[Self, HistoricalInvoice | HistoricalQuote]:
        """Aprueba la extracción y produce su histórico (RF-IN-06, RF-IN-09, ADR-017).

        Antes recalcula los motivos: no basta con que el estado diga «listo».
        ``acknowledged`` son los motivos que el usuario acepta mantener tal
        como están. ``customer_id`` es el cliente ya enlazado o creado por el
        caso de uso (RF-IN-08). El histórico no toca series, contadores ni
        registros de facturación (RN-F-08).

        Solo para un documento propio. Uno de un proveedor se confirma con
        ``confirm`` y produce una compra (``purchase_from``).
        """
        approved, extraction = self.confirm(acknowledged=acknowledged, at=at)
        historical = historical_from(
            extraction,
            historical_id=historical_id,
            tenant_id=self.tenant_id,
            source_document_id=self.id,
            customer_id=customer_id,
            approved_at=at,
        )
        return approved, historical

    def confirm(
        self, *, acknowledged: frozenset[ReviewReasonCode] = frozenset(), at: datetime
    ) -> tuple[Self, Extraction]:
        """El documento aprobado y la extracción confirmada, sea propio o de un proveedor."""
        self._require(*_IN_REVIEW)
        pending = pending_for_approval(self.review_reasons, acknowledged)
        if pending:
            raise ApprovalBlockedError(pending)
        if self.extraction is None:  # pragma: no cover - lo garantiza _check_state
            raise InvalidSourceDocumentError("Un documento en revisión tiene extracción.")
        approved = replace(self, status=DocumentStatus.APPROVED, approved_at=at)
        return approved, self.extraction

    def exclude(self) -> Self:
        """El usuario lo retira de todo (RN-08); si estaba aprobado, se borra su histórico.

        Un fallido o un descartado también se excluyen: no tienen histórico y
        conservan su motivo para poder reabrirlos.
        """
        self._require(*_EXCLUDABLE)
        return replace(self, status=DocumentStatus.EXCLUDED, approved_at=None)

    def reopen(self) -> Self:
        """Deshace la exclusión: vuelve al estado del que salió el documento.

        Con extracción, a revisión con las reglas de revisión actuales (también
        si estaba aprobado: aprobar otra vez crea otro histórico); con su motivo
        de fallo, a ``failed``; con su descarte, a ``discarded``.
        """
        self._require(DocumentStatus.EXCLUDED)
        if self.failure is not None:
            return replace(self, status=DocumentStatus.FAILED)
        if self.discarded_as is not None:
            return replace(self, status=DocumentStatus.DISCARDED)
        status = DocumentStatus.NEEDS_REVIEW if self.review_reasons else DocumentStatus.READY
        return replace(self, status=status)

    def ensure_deletable(self) -> None:
        """Solo se borra un descartado o un fallido: nunca han tenido histórico ni compra (S4-11).

        Los demás se excluyen (RN-08).
        """
        self._require(DocumentStatus.DISCARDED, DocumentStatus.FAILED)

    @property
    def counts_for_queries(self) -> bool:
        """RN-08: solo lo revisado y aprobado cuenta para consultas, precios y búsquedas."""
        return self.status is DocumentStatus.APPROVED

    def _require(self, *allowed: DocumentStatus) -> None:
        if self.status not in allowed:
            msg = f"No se puede pasar desde el estado «{self.status}»."
            raise InvalidDocumentTransitionError(msg)


def allows_quick_confirm(
    status: DocumentStatus,
    origin: DocumentOrigin,
    reasons: tuple[ReviewReason, ...],
    *,
    extraction: Extraction | None,
) -> bool:
    """RF-IN-06: un PDF con texto y sin ningún motivo se puede confirmar desde su resumen.

    Una foto o un escaneado, nunca: el OCR puede leer mal un importe que cuadra.
    Sin el NIF de la otra parte (el proveedor de una compra o el cliente de un
    documento propio), tampoco: se daría de alta una nueva, o se enlazaría por el
    nombre, sin que el usuario lo vea (RF-CM-02, RF-IN-08).
    """
    if extraction is None:
        return False
    other_party = extraction.issuer if extraction.kind.is_supplier else extraction.customer
    if other_party.tax_id.value is None:
        return False
    return status is DocumentStatus.READY and origin is DocumentOrigin.PDF and not reasons


def _doubt(extraction: Extraction, professional_tax_id: TaxId | None) -> IssuerDoubt | None:
    side = extraction.kind.side
    if side is None:  # pragma: no cover - una extracción nunca es de clase «otro»
        return None
    return issuer_doubt(
        side,
        issuer_tax_id=extraction.issuer.tax_id.value,
        recipient_tax_id=extraction.customer.tax_id.value,
        professional_tax_id=professional_tax_id,
    )


def photo_document_filename(at: datetime, sheets: int) -> str:
    """Nombre de un documento de fotos (``docs/10`` §4, C4): las de la cámara no traen uno útil.

    «Foto del 23-12-2026, 2 hojas», con la fecha de España. Con guiones y no
    con barras: el nombre no admite ``/`` (``_check_filename``), porque también
    es el de la descarga del PDF.
    """
    if not 1 <= sheets <= MAX_PHOTOS_PER_DOCUMENT:
        msg = f"Un documento lleva de 1 a {MAX_PHOTOS_PER_DOCUMENT} fotos."
        raise InvalidSourceDocumentError(msg)
    count = "1 hoja" if sheets == 1 else f"{sheets} hojas"
    return f"Foto del {spain_date(at):%d-%m-%Y}, {count}"


def _check_filename(filename: str) -> None:
    if (
        not filename.strip()
        or filename != filename.strip()
        or len(filename) > MAX_FILENAME_LENGTH
        or any(char in _FORBIDDEN_FILENAME_CHARS or not char.isprintable() for char in filename)
    ):
        # Sin rutas ni caracteres de control: el nombre se enseña tal cual y
        # nunca se usa para guardar el fichero (eso es de FileStoragePort).
        msg = (
            "El nombre del fichero no puede estar vacío ni llevar rutas o caracteres de "
            f"control, y admite {MAX_FILENAME_LENGTH} caracteres."
        )
        raise InvalidSourceDocumentError(msg)
