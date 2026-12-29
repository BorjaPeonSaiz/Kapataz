"""/api/documents: ingesta de documentos y su revisión (RF-IN-01 a RF-IN-09, RN-08, ADR-026).

Toda ruta trabaja con la cuenta de la sesión: un id de otra cuenta responde
404, igual que uno que no existe (RN-10). Las escrituras exigen la cabecera
CSRF (middleware) y las pide el usuario desde la pantalla de revisión: no hay
escritura del agente. Las reglas están en los casos de uso y en el dominio.
"""

from typing import Annotated, Final
from urllib.parse import quote
from uuid import UUID

import structlog
from fastapi import APIRouter, File, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse

from kapataz.api.dependencies import AiUser, CurrentUser, Services, authenticate_request
from kapataz.api.errors import (
    PROBLEM_TYPE_PREFIX,
    domain_problem,
    problem_openapi_responses,
)
from kapataz.api.schemas.document_mapping import (
    correction_in,
    cursor_in,
    cursor_text,
    customer_out,
    detail_out,
    summary_out,
    supplier_out,
)
from kapataz.api.schemas.documents import (
    AlreadyImportedOut,
    ApproveRequest,
    CorrectionRequest,
    CustomerCandidatesOut,
    DocumentDetailOut,
    DocumentKindValue,
    DocumentPageOut,
    DocumentStatusValue,
    ImportedOut,
    PhotoNoticeOut,
    ReclassifyRequest,
    RejectedOut,
    SupplierCandidatesOut,
    UploadItemOut,
    UploadOut,
)
from kapataz.api.sse import (
    PROGRESS_EVENT_SCHEMA,
    SSE_HEADERS,
    SSE_MEDIA_TYPE,
    progress_events,
)
from kapataz.application.services import AppServices
from kapataz.application.use_cases.documents.import_documents import (
    MAX_FILES_PER_UPLOAD,
    MAX_PDF_BYTES,
    AlreadyImported,
    Imported,
    ImportOutcome,
    Rejected,
)
from kapataz.application.use_cases.documents.import_photos import (
    MAX_PHOTO_BYTES,
    MAX_PHOTOS_PER_UPLOAD,
)
from kapataz.application.use_cases.documents.list_documents import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
)
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import ExtractionId, SourceDocumentId
from kapataz.domain.documents.review import ReviewReasonCode
from kapataz.domain.documents.source_document import DocumentStatus
from kapataz.domain.purchases.ids import SupplierId

router = APIRouter(prefix="/documents", tags=["documentos"])

UPLOAD_PATH: Final = "/api/documents"
# Espacio de las subidas (ADR-010, S4-01). Las tres cifras van juntas y las
# comprueba tests/security/test_subida_cabe_en_disco_temporal.py:
# - Cuerpo: lo que caben todos los ficheros de una subida, más las cabeceras de
#   cada parte (2 × 20 MiB + 1 MiB = 41 MiB), por debajo de los 50 MiB del
#   nginx (ADR-014).
# - Subidas a la vez en la api: el parser de Starlette pasa cada fichero de más
#   de 1 MiB al disco temporal (TMPDIR), así que como mucho ocupan
#   MAX_CONCURRENT_UPLOADS × MAX_UPLOAD_BODY_BYTES (164 MiB). El tmpfs de TMPDIR
#   del servicio kapataz (docker-compose.yml) es de 192 MiB. Las que esperan no
#   han leído nada; si no hay hueco en UPLOAD_SLOT_WAIT_SECONDS, 429.
# - Subidas a la vez de una cuenta (S4-13): 2, la mitad de los huecos, para que
#   una cuenta sola no los ocupe todos. El frontend sube sus tandas de una en
#   una, así que una pestaña usa un hueco y caben dos pestañas o dispositivos.
#   La que pasa de ahí, 429 sin esperar. Sin sesión, 401 sin leer el cuerpo.
# - La sesión se vuelve a comprobar con el cuerpo ya leído, justo antes de
#   importar: si la han cerrado mientras la subida esperaba hueco, 401 y no se
#   importa nada (S4-19, Borja, 30/11/2026).
MAX_UPLOAD_BODY_BYTES: Final = MAX_FILES_PER_UPLOAD * MAX_PDF_BYTES + 1024 * 1024
# Las fotos de un documento (ADR-010, Bloque 9b): 5 × 8 MiB + 1 MiB, el mismo
# cuerpo máximo que dos PDF, y con los mismos huecos (UploadSlotsMiddleware),
# así que el disco temporal no cambia.
PHOTOS_UPLOAD_PATH: Final = "/api/documents/photos"
MAX_PHOTOS_BODY_BYTES: Final = MAX_PHOTOS_PER_UPLOAD * MAX_PHOTO_BYTES + 1024 * 1024
MAX_CONCURRENT_UPLOADS: Final = 4
MAX_CONCURRENT_UPLOADS_PER_ACCOUNT: Final = 2
UPLOAD_SLOT_WAIT_SECONDS: Final = 30.0
PDF_MEDIA_TYPE: Final = "application/pdf"
_FALLBACK_FILENAME: Final = "documento.pdf"

_log = structlog.get_logger(__name__)

_PROGRESS_DESCRIPTION = (
    "Stream `text/event-stream` con el progreso de la ingesta de la cuenta. Eventos: "
    "`ready` (`{}`) al quedar suscrito, momento de leer el listado; `document` "
    "(`DocumentProgressOut`: id, estado, clase, descarte y fallo; nunca el nombre ni el "
    "contenido) por cada documento que cambia; `resync` (`{}`) si hay que releer el "
    "listado; y el comentario `: ping` como latido. El servidor cierra el flujo cada "
    "10 minutos y el navegador vuelve a conectar solo."
)


def _bind(use_case: str) -> None:
    structlog.contextvars.bind_contextvars(use_case=use_case)


@router.post(
    "",
    response_model=UploadOut,
    summary="Sube uno o varios PDF",
    description=(
        f"multipart/form-data con 1 a {MAX_FILES_PER_UPLOAD} ficheros en `files`. Cada uno "
        "tiene su resultado: `imported`, `duplicate` (RF-IN-07: el documento que ya estaba) o "
        "`rejected` (`/problemas/no-es-un-pdf`, `/problemas/pdf-demasiado-grande`). El tipo "
        "se comprueba por el contenido. Un cuerpo de más de "
        f"{MAX_UPLOAD_BODY_BYTES} bytes se corta sin leerlo (413). Sin sesión, 401 sin leer "
        f"el cuerpo. Si la cuenta ya tiene {MAX_CONCURRENT_UPLOADS_PER_ACCOUNT} subidas en "
        "curso, 429 con `Retry-After` al momento. Si ya hay "
        f"{MAX_CONCURRENT_UPLOADS} subidas en curso, la petición espera su turno sin leer el "
        f"cuerpo; si no lo tiene en {UPLOAD_SLOT_WAIT_SECONDS:g} s, 429 con `Retry-After`."
    ),
    responses=problem_openapi_responses(401, 403, 413, 422, 429),
)
async def upload_documents(
    files: Annotated[list[UploadFile], File(description="Los PDF que se importan.")],
    request: Request,
    services: Services,
) -> UploadOut:
    _bind("import_documents")
    # S4-19: UploadSlotsMiddleware validó la sesión antes de esperar hueco y de
    # leer el cuerpo, que puede tardar. Se vuelve a validar contra la base de
    # datos justo antes de importar: una sesión cerrada entretanto no importa.
    user = await authenticate_request(request, services, recheck=True)
    user.ensure_ai_notice()
    outcomes = await services.import_documents.execute(user.tenant_id, files)
    _log.info(
        "documentos_subidos",
        importados=sum(isinstance(o, Imported) for o in outcomes),
        duplicados=sum(isinstance(o, AlreadyImported) for o in outcomes),
        rechazados=sum(isinstance(o, Rejected) for o in outcomes),
    )
    return UploadOut(items=[_upload_item(outcome) for outcome in outcomes])


@router.post(
    "/photos",
    response_model=UploadOut,
    summary="Sube las fotos de un documento",
    description=(
        f"multipart/form-data con 1 a {MAX_PHOTOS_PER_UPLOAD} fotos en `photos`, en el orden "
        "de las hojas: forman un solo documento, con una página por foto (RF-IN-01). Responde "
        "como la subida de PDF, con un solo elemento: `imported` o `duplicate` (las mismas "
        "fotos en el mismo orden, RF-IN-07). Una foto que no vale rechaza la subida entera: "
        "`/problemas/foto-no-admitida` (415, no es JPEG ni PNG por su contenido), "
        f"`/problemas/foto-demasiado-grande` (413, más de {MAX_PHOTO_BYTES} bytes) o "
        "`/problemas/demasiadas-fotos` (422). El servidor convierte las fotos en el PDF del "
        "documento, sin sus metadatos, y las borra (RF-IN-10). Comparte los huecos de la "
        f"subida de PDF; un cuerpo de más de {MAX_PHOTOS_BODY_BYTES} bytes se corta sin "
        "leerlo (413)."
    ),
    responses=problem_openapi_responses(401, 403, 413, 415, 422, 429),
)
async def upload_photos(
    photos: Annotated[list[UploadFile], File(description="Las fotos, una por hoja y en orden.")],
    request: Request,
    services: Services,
) -> UploadOut:
    _bind("import_photos")
    # Igual que la subida de PDF (S4-19): la sesión, otra vez con el cuerpo leído.
    user = await authenticate_request(request, services, recheck=True)
    user.ensure_ai_notice()
    outcome = await services.import_photos.execute(user.tenant_id, photos)
    _log.info(
        "fotos_subidas",
        fotos=len(photos),
        duplicado=isinstance(outcome, AlreadyImported),
    )
    return UploadOut(items=[_upload_item(outcome)])


@router.get(
    "/photos/notice",
    response_model=PhotoNoticeOut,
    summary="Si toca avisar de que la foto no sustituye al papel",
    description=(
        "`pending` hasta que la cuenta sube su primer documento de fotos, desde cualquier "
        "dispositivo. Se enseña antes de subirlo."
    ),
    responses=problem_openapi_responses(401),
)
async def photo_notice(user: CurrentUser, services: Services) -> PhotoNoticeOut:
    _bind("check_photo_notice")
    return PhotoNoticeOut(pending=await services.check_photo_notice.execute(user.tenant_id))


def _upload_item(outcome: ImportOutcome) -> UploadItemOut:
    match outcome:
        case Imported(filename=filename, document=document):
            return ImportedOut(filename=filename, document=summary_out(document))
        case AlreadyImported(filename=filename, error=error):
            return AlreadyImportedOut(
                filename=filename,
                existing_document_id=error.existing_id,
                existing_uploaded_at=error.uploaded_at,
            )
        case Rejected(filename=filename, error=error):
            _, slug, title = domain_problem(error)
            return RejectedOut(filename=filename, type=f"{PROBLEM_TYPE_PREFIX}{slug}", title=title)


@router.get(
    "",
    response_model=DocumentPageOut,
    summary="Documentos de la cuenta, del más reciente al más antiguo",
    responses=problem_openapi_responses(401, 422),
)
async def list_documents(
    user: CurrentUser,
    services: Services,
    status: Annotated[
        list[DocumentStatusValue] | None, Query(description="Filtra por uno o varios estados.")
    ] = None,
    kind: Annotated[
        list[DocumentKindValue] | None,
        Query(description="Filtra por una o varias clases, con cualquier estado."),
    ] = None,
    cursor: Annotated[
        str | None, Query(max_length=200, description="`next_cursor` de la página anterior.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> DocumentPageOut:
    _bind("list_documents")
    page = await services.list_documents.execute(
        user.tenant_id,
        statuses=frozenset(DocumentStatus(value) for value in status or ()),
        kinds=frozenset(DocumentKind(value) for value in kind or ()),
        after=None if cursor is None else cursor_in(cursor),
        limit=limit,
    )
    return DocumentPageOut(
        items=[summary_out(item) for item in page.items],
        next_cursor=None if page.next_cursor is None else cursor_text(page.next_cursor),
    )


@router.get(
    "/events",
    summary="Progreso de la ingesta de la cuenta en streaming (SSE)",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": _PROGRESS_DESCRIPTION,
            "content": {SSE_MEDIA_TYPE: {"schema": PROGRESS_EVENT_SCHEMA}},
        },
        **problem_openapi_responses(401),
    },
)
async def document_events(user: CurrentUser, services: Services) -> StreamingResponse:
    _bind("watch_document_progress")
    events = services.watch_document_progress.stream(user.tenant_id)
    return StreamingResponse(
        progress_events(events), media_type=SSE_MEDIA_TYPE, headers=dict(SSE_HEADERS)
    )


@router.get(
    "/{document_id}",
    response_model=DocumentDetailOut,
    summary="Detalle de un documento para revisarlo",
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_document(
    document_id: UUID, user: CurrentUser, services: Services
) -> DocumentDetailOut:
    _bind("get_document")
    return await _detail(services, user, document_id)


@router.get(
    "/{document_id}/file",
    summary="El PDF original del documento",
    response_class=Response,
    responses={
        200: {
            "description": "El PDF tal como se subió, como descarga.",
            "content": {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        },
        **problem_openapi_responses(401, 404, 422),
    },
)
async def get_document_file(document_id: UUID, user: CurrentUser, services: Services) -> Response:
    _bind("get_document_file")
    document_file = await services.get_document_file.execute(
        user.tenant_id, SourceDocumentId(document_id)
    )
    return Response(
        document_file.content,
        media_type=PDF_MEDIA_TYPE,
        headers={
            # Siempre como descarga y con el tipo fijo: nunca se interpreta como
            # una página (T-28). La pantalla de revisión lo pinta con pdf.js.
            "Content-Disposition": content_disposition(document_file.filename),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def content_disposition(filename: str) -> str:
    """``attachment`` con el nombre en ASCII y, aparte, en UTF-8 (RFC 6266)."""
    fallback = "".join(
        char for char in filename if char.isascii() and char.isprintable() and char not in '"\\'
    ).strip()
    return (
        f'attachment; filename="{fallback or _FALLBACK_FILENAME}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )


@router.get(
    "/{document_id}/customer-candidates",
    response_model=CustomerCandidatesOut,
    summary="Clientes con los que enlazar el documento al aprobarlo (RF-IN-08)",
    responses=problem_openapi_responses(401, 404, 422),
)
async def customer_candidates(
    document_id: UUID, user: CurrentUser, services: Services
) -> CustomerCandidatesOut:
    _bind("propose_customers")
    proposal = await services.propose_customers.execute(
        user.tenant_id, SourceDocumentId(document_id)
    )
    return CustomerCandidatesOut(
        same_tax_id=None if proposal.same_tax_id is None else customer_out(proposal.same_tax_id),
        similar=[customer_out(customer) for customer in proposal.similar],
    )


@router.get(
    "/{document_id}/supplier-candidates",
    response_model=SupplierCandidatesOut,
    summary="Proveedores con los que enlazar la compra al aprobarla (RF-CM-02)",
    description="Vacío si el documento no es de un proveedor.",
    responses=problem_openapi_responses(401, 404, 422),
)
async def supplier_candidates(
    document_id: UUID, user: CurrentUser, services: Services
) -> SupplierCandidatesOut:
    _bind("propose_suppliers")
    proposal = await services.propose_suppliers.execute(
        user.tenant_id, SourceDocumentId(document_id)
    )
    return SupplierCandidatesOut(
        same_tax_id=None if proposal.same_tax_id is None else supplier_out(proposal.same_tax_id),
        similar=[supplier_out(supplier) for supplier in proposal.similar],
    )


@router.put(
    "/{document_id}/extraction",
    response_model=DocumentDetailOut,
    summary="Corrige la extracción (crea otra; la anterior se conserva)",
    description=(
        "Con `kind`, el usuario elige además la clase (RN-14): pasar de propio a proveedor, o "
        "al revés, vuelve a validar el documento."
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def correct_extraction(
    document_id: UUID, body: CorrectionRequest, user: CurrentUser, services: Services
) -> DocumentDetailOut:
    _bind("correct_extraction")
    await services.correct_extraction.execute(
        user.tenant_id, SourceDocumentId(document_id), correction_in(body)
    )
    return await _detail(services, user, document_id)


@router.post(
    "/{document_id}/approve",
    response_model=DocumentDetailOut,
    summary="Aprueba el documento: el propio pasa al histórico y el de un proveedor, a compras",
    description=(
        "Uno propio cuenta para las consultas de lo facturado; uno de un proveedor es una compra "
        "y no cuenta como venta (RN-14). "
        "Con motivos pendientes responde 409 `/problemas/aprobacion-bloqueada` con "
        "`pending_reasons` (código, gravedad y campo de cada uno; `ApprovalBlockedProblem`). "
        "Con `quick_extraction_id`, 409 `/problemas/confirmacion-rapida-no-admitida` si hay que "
        "revisarlo o si su extracción ya es otra. "
        "Los demás 409 son un `Problem` sin extensiones."
    ),
    responses=problem_openapi_responses(
        401, 403, 404, 409, 422, extended={409: "ApprovalBlockedProblem"}
    ),
)
async def approve_document(
    document_id: UUID, body: ApproveRequest, user: CurrentUser, services: Services
) -> DocumentDetailOut:
    _bind("approve_document")
    await services.approve_document.execute(
        user.tenant_id,
        SourceDocumentId(document_id),
        acknowledged=frozenset(ReviewReasonCode(code) for code in body.acknowledged),
        customer_id=None if body.customer_id is None else CustomerId(body.customer_id),
        supplier_id=None if body.supplier_id is None else SupplierId(body.supplier_id),
        quick=(
            None if body.quick_extraction_id is None else ExtractionId(body.quick_extraction_id)
        ),
    )
    return await _detail(services, user, document_id)


@router.post(
    "/{document_id}/exclude",
    response_model=DocumentDetailOut,
    summary="Excluye el documento: deja de contar y pierde su histórico o su compra",
    description=(
        "Se excluye un documento en revisión, aprobado, fallido o descartado (RN-08); uno que "
        "aún está en la cola responde 409. Solo el aprobado tiene un histórico o una compra que "
        "retirar. El excluido conserva su extracción, su motivo de fallo o su descarte."
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def exclude_document(
    document_id: UUID, user: CurrentUser, services: Services
) -> DocumentDetailOut:
    _bind("exclude_document")
    await services.exclude_document.execute(user.tenant_id, SourceDocumentId(document_id))
    return await _detail(services, user, document_id)


@router.delete(
    "/{document_id}",
    status_code=204,
    summary="Borra un documento descartado o fallido, con su PDF",
    description=(
        "No se puede deshacer (S4-11). En cualquier otro estado responde 409 "
        "`/problemas/cambio-de-estado-de-documento-no-permitido`: uno aprobado o en revisión se "
        "excluye (RN-08). El mismo PDF se puede volver a subir."
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def delete_document(document_id: UUID, user: CurrentUser, services: Services) -> None:
    _bind("delete_document")
    await services.delete_document.execute(user.tenant_id, SourceDocumentId(document_id))


@router.post(
    "/{document_id}/reopen",
    response_model=DocumentDetailOut,
    summary="Reabre un documento excluido: vuelve al estado del que salió",
    description=(
        "Con extracción, a `needs_review` o `ready` según las reglas actuales (un aprobado no "
        "recupera la aprobación: se aprueba otra vez y crea otro histórico). Un fallido vuelve "
        "a `failed` y un descartado a `discarded`, con su motivo. Si no está excluido, 409."
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def reopen_document(
    document_id: UUID, user: CurrentUser, services: Services
) -> DocumentDetailOut:
    _bind("reopen_document")
    await services.reopen_document.execute(user.tenant_id, SourceDocumentId(document_id))
    return await _detail(services, user, document_id)


@router.post(
    "/{document_id}/retry",
    response_model=DocumentDetailOut,
    summary="Reintenta un documento fallido",
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def retry_document(document_id: UUID, user: AiUser, services: Services) -> DocumentDetailOut:
    _bind("retry_document")
    await services.retry_document.execute(user.tenant_id, SourceDocumentId(document_id))
    return await _detail(services, user, document_id)


@router.post(
    "/{document_id}/reclassify",
    response_model=DocumentDetailOut,
    summary="Rescata un documento descartado indicando de qué clase es, propio o de un proveedor",
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def reclassify_document(
    document_id: UUID, body: ReclassifyRequest, user: AiUser, services: Services
) -> DocumentDetailOut:
    _bind("reclassify_document")
    await services.reclassify_document.execute(
        user.tenant_id, SourceDocumentId(document_id), DocumentKind(body.kind)
    )
    return await _detail(services, user, document_id)


async def _detail(
    services: AppServices, user: AuthenticatedUser, document_id: UUID
) -> DocumentDetailOut:
    view = await services.get_document.execute(user.tenant_id, SourceDocumentId(document_id))
    return detail_out(view)
