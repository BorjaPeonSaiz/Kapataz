"""/api/quotes: presupuestos desde el formulario (RF-PR-01 a RF-PR-08, ADR-034, ``docs/07``).

Toda ruta trabaja con la cuenta de la sesión: un id de otra cuenta responde
404, igual que uno que no existe (RN-10). Las escrituras exigen la cabecera
CSRF (middleware) y la suscripción activa (RN-12), y llevan el
``lock_version`` que se leyó: si otro cambio se guardó antes, 409
``presupuesto-modificado``. Las reglas están en el dominio y en los casos de
uso; aquí solo se traducen formas.
"""

from typing import Annotated, Final
from uuid import UUID

import structlog
from fastapi import APIRouter, Path, Query, Response, status

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.quote_mapping import (
    content_in,
    counts_out,
    cursor_in,
    cursor_text,
    quote_out,
    send_summary_out,
    summary_out,
    version_out,
)
from kapataz.api.schemas.quotes import (
    QuoteCreateIn,
    QuoteDraftIn,
    QuoteDuplicateIn,
    QuoteLockIn,
    QuoteOut,
    QuotePageOut,
    QuoteSendSummaryOut,
    QuoteStatusValue,
    QuoteVersionOut,
)
from kapataz.application.ports.repositories import MAX_QUOTE_SEARCH_LENGTH
from kapataz.application.use_cases.quotes.list_quotes_page import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.customers.model import CustomerId

router = APIRouter(prefix="/quotes", tags=["presupuestos"])

_NOT_FOUND = (
    "404 `/problemas/presupuesto-no-encontrado`: no existe o es de otra cuenta (no se distingue)."
)
_CHANGED = (
    "409 `/problemas/presupuesto-modificado`: otro cambio se guardó después de abrirlo; hay "
    "que volver a cargarlo."
)
_INACTIVE = "403 `/problemas/suscripcion-inactiva` sin suscripción activa (RN-12)."
_MISSING = {422: "MissingSendDataProblem"}
PDF_MEDIA_TYPE: Final = "application/pdf"


def _bind(use_case: str) -> None:
    structlog.contextvars.bind_contextvars(use_case=use_case)


@router.get(
    "",
    response_model=QuotePageOut,
    summary="Lista los presupuestos, del más reciente al más antiguo",
    description=(
        "Filtro por uno o varios `status` (Facturados: `partially_invoiced` e `invoiced`), "
        "búsqueda `q` en el número, el cliente y el asunto (sin acentos ni mayúsculas) y "
        "paginación por `cursor` (el `next_cursor` de la página anterior). `counts` da cuántos "
        "hay de cada estado con esa búsqueda. 422 `/problemas/cursor-no-valido`."
    ),
    responses=problem_openapi_responses(401, 422),
)
async def list_quotes(
    user: CurrentUser,
    services: Services,
    status_filter: Annotated[list[QuoteStatusValue] | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=MAX_QUOTE_SEARCH_LENGTH)] = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> QuotePageOut:
    _bind("list_quotes")
    page = await services.list_quotes.execute(
        user.tenant_id,
        statuses=frozenset(QuoteStatus(value) for value in status_filter or ()),
        search=q,
        after=None if cursor is None else cursor_in(cursor),
        limit=limit,
    )
    return QuotePageOut(
        items=[summary_out(item) for item in page.items],
        next_cursor=None if page.next_cursor is None else cursor_text(page.next_cursor),
        counts=counts_out(page.counts),
    )


@router.post(
    "",
    response_model=QuoteOut,
    status_code=status.HTTP_201_CREATED,
    summary="Crea un presupuesto en borrador, ya numerado",
    description=(
        "El número (`P-AAAA-NNNN`) se asigna al crear y no cambia, igual que el cliente. Puede "
        "crearse con solo el cliente y el asunto. 422 `/problemas/cliente-no-encontrado` si el "
        "cliente no es de la cuenta; 422 `/problemas/concepto-de-linea-no-encontrado` si una línea "
        f"cita un concepto que no existe. {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 422, 503),
)
async def create_quote(body: QuoteCreateIn, user: CurrentUser, services: Services) -> QuoteOut:
    _bind("create_quote_draft")
    view = await services.create_quote_draft.execute(
        user.tenant_id, user.user_id, CustomerId(body.customer_id), content_in(body)
    )
    return quote_out(view)


@router.get(
    "/{quote_id}",
    response_model=QuoteOut,
    summary="Un presupuesto con su versión actual y la lista de versiones",
    description=_NOT_FOUND,
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_quote(quote_id: UUID, user: CurrentUser, services: Services) -> QuoteOut:
    _bind("get_quote")
    return quote_out(await services.get_quote.execute(user.tenant_id, QuoteId(quote_id)))


@router.get(
    "/{quote_id}/versions/{version}",
    response_model=QuoteVersionOut,
    summary="Una versión concreta de un presupuesto, en solo lectura",
    description=(
        "404 `/problemas/version-no-encontrada`: el presupuesto no tiene esa versión, no "
        "existe o es de otra cuenta."
    ),
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_quote_version(
    quote_id: UUID,
    version: Annotated[int, Path(ge=1, le=10_000)],
    user: CurrentUser,
    services: Services,
) -> QuoteVersionOut:
    _bind("get_quote_version")
    view, found = await services.get_quote_version.execute(
        user.tenant_id, QuoteId(quote_id), version
    )
    return version_out(view, found)


@router.get(
    "/{quote_id}/pdf",
    summary="El PDF del presupuesto: la versión actual o la que se pida",
    description=(
        "Se genera al pedirlo y no cambia nada: enviar es `POST /send`. Un borrador lleva la "
        "marca «BORRADOR» y las fechas que tendría si se enviara hoy; un enviado o posterior, "
        "no. En el espacio de demostración lleva siempre «Documento de demostración». El "
        "nombre del fichero es el número (`P-2026-0014.pdf`, y `-v2` desde la versión 2), sin "
        "datos del cliente. No exige la suscripción activa (RN-12). 404 "
        f"`/problemas/version-no-encontrada` si no tiene esa versión. {_NOT_FOUND}"
    ),
    response_class=Response,
    responses={
        200: {
            "description": "El PDF, como descarga.",
            "content": {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        },
        **problem_openapi_responses(401, 404, 422),
    },
)
async def get_quote_pdf(
    quote_id: UUID,
    user: CurrentUser,
    services: Services,
    version: Annotated[int | None, Query(ge=1, le=10_000)] = None,
) -> Response:
    _bind("render_quote_pdf")
    pdf = await services.render_quote_pdf.execute(user.tenant_id, QuoteId(quote_id), version)
    return Response(
        pdf.content,
        media_type=PDF_MEDIA_TYPE,
        headers={
            # El nombre es el número del presupuesto: ASCII y sin datos personales.
            "Content-Disposition": f'attachment; filename="{pdf.filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/{quote_id}/send-summary",
    response_model=QuoteSendSummaryOut,
    summary="Lo que hay que saber antes de enviar: total, validez y lo que falta",
    description=(
        "Consulta sin efecto para la hoja de confirmación. `valid_until` es hasta cuándo vale "
        f"si se envía hoy (en España); `missing`, lo mismo que daría el 422 de `POST /send`. "
        f"{_NOT_FOUND}"
    ),
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_quote_send_summary(
    quote_id: UUID, user: CurrentUser, services: Services
) -> QuoteSendSummaryOut:
    _bind("get_quote_send_summary")
    summary = await services.get_quote_send_summary.execute(user.tenant_id, QuoteId(quote_id))
    return send_summary_out(summary)


@router.put(
    "/{quote_id}/draft",
    response_model=QuoteOut,
    summary="Guarda el borrador que se está editando",
    description=(
        "Sustituye el contenido de la versión en borrador: cabecera y líneas. Una línea que "
        "sigue lleva su `id`; si su precio no cambia, conserva su origen, y si cambia, pasa a "
        "`manual` con la propuesta anterior en `replaced_proposal`. 409 "
        "`/problemas/presupuesto-no-editable` si no es un borrador. 422 "
        "`/problemas/linea-no-encontrada` si una línea ya no está. "
        f"{_NOT_FOUND} {_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422, 503),
)
async def update_quote_draft(
    quote_id: UUID, body: QuoteDraftIn, user: CurrentUser, services: Services
) -> QuoteOut:
    _bind("update_quote_draft")
    view = await services.update_quote_draft.execute(
        user.tenant_id, QuoteId(quote_id), body.lock_version, content_in(body)
    )
    return quote_out(view)


@router.post(
    "/{quote_id}/send",
    response_model=QuoteOut,
    summary="Marca el presupuesto como enviado (al compartirlo o descargarlo)",
    description=(
        "Fija la versión con la hora del envío, que es la fecha del presupuesto, y su validez "
        "desde ese día en España. No se revierte. 422 `/problemas/faltan-datos-para-enviar` con "
        "`missing` (`lines`, `line_price` con `line_id`, `recipient_type`, "
        "`dwelling_over_two_years`). 409 `/problemas/cambio-de-estado-no-permitido` si no es un "
        f"borrador. {_NOT_FOUND} {_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422, extended=_MISSING),
)
async def send_quote(
    quote_id: UUID, body: QuoteLockIn, user: CurrentUser, services: Services
) -> QuoteOut:
    _bind("send_quote")
    view = await services.send_quote.execute(
        user.tenant_id, user.user_id, QuoteId(quote_id), body.lock_version
    )
    return quote_out(view)


@router.post(
    "/{quote_id}/revise",
    response_model=QuoteOut,
    summary="Modifica un enviado: crea la versión siguiente en borrador",
    description=(
        "La versión enviada no cambia. 409 `/problemas/cambio-de-estado-no-permitido` si ya es "
        "un borrador; 409 `/problemas/presupuesto-no-editable` si está aceptado, rechazado, "
        f"caducado o facturado. {_NOT_FOUND} {_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def revise_quote(
    quote_id: UUID, body: QuoteLockIn, user: CurrentUser, services: Services
) -> QuoteOut:
    _bind("revise_quote")
    view = await services.revise_quote.execute(
        user.tenant_id, user.user_id, QuoteId(quote_id), body.lock_version
    )
    return quote_out(view)


@router.post(
    "/{quote_id}/accept",
    response_model=QuoteOut,
    summary="El cliente lo ha aceptado",
    description=(
        "Solo un enviado. 409 `/problemas/version-nueva-sin-enviar` si hay una versión nueva "
        "sin enviar (se envía o se descarta antes); 409 `/problemas/cambio-de-estado-no-permitido`"
        f" en otro estado. {_NOT_FOUND} {_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def accept_quote(
    quote_id: UUID, body: QuoteLockIn, user: CurrentUser, services: Services
) -> QuoteOut:
    _bind("accept_quote")
    view = await services.accept_quote.execute(
        user.tenant_id, user.user_id, QuoteId(quote_id), body.lock_version
    )
    return quote_out(view)


@router.post(
    "/{quote_id}/reject",
    response_model=QuoteOut,
    summary="El cliente lo ha rechazado",
    description=(
        "Como aceptar: solo un enviado y sin versión nueva sin enviar. "
        f"{_NOT_FOUND} {_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def reject_quote(
    quote_id: UUID, body: QuoteLockIn, user: CurrentUser, services: Services
) -> QuoteOut:
    _bind("reject_quote")
    view = await services.reject_quote.execute(
        user.tenant_id, user.user_id, QuoteId(quote_id), body.lock_version
    )
    return quote_out(view)


@router.post(
    "/{quote_id}/discard-version",
    response_model=QuoteOut,
    summary="Descarta la versión nueva sin enviar y vuelve la enviada",
    description=(
        "No borra el presupuesto ni su número. 409 `/problemas/cambio-de-estado-no-permitido` "
        f"si no hay versión nueva sin enviar. {_NOT_FOUND} {_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def discard_quote_version(
    quote_id: UUID, body: QuoteLockIn, user: CurrentUser, services: Services
) -> QuoteOut:
    _bind("discard_quote_version")
    view = await services.discard_quote_version.execute(
        user.tenant_id, QuoteId(quote_id), body.lock_version
    )
    return quote_out(view)


@router.post(
    "/{quote_id}/duplicate",
    response_model=QuoteOut,
    status_code=status.HTTP_201_CREATED,
    summary="Duplica un presupuesto en un borrador nuevo, para el mismo cliente u otro",
    description=(
        "Las líneas con precio citan el original como presupuesto parecido (RN-06). El "
        "destinatario y la vivienda solo se copian para el mismo cliente. 422 "
        f"`/problemas/cliente-no-encontrado` si el cliente no es de la cuenta. {_NOT_FOUND} "
        f"{_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 422),
)
async def duplicate_quote(
    quote_id: UUID, body: QuoteDuplicateIn, user: CurrentUser, services: Services
) -> QuoteOut:
    _bind("duplicate_quote")
    customer = None if body.customer_id is None else CustomerId(body.customer_id)
    view = await services.duplicate_quote.execute(
        user.tenant_id, user.user_id, QuoteId(quote_id), customer
    )
    return quote_out(view)
