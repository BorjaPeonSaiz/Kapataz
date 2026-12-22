"""/api/invoices: borradores, emisión, cobros, rectificativas, PDF y libro (``docs/08``).

Toda ruta trabaja con la cuenta de la sesión: un id de otra cuenta responde
404, igual que uno que no existe (RN-10). Las escrituras exigen la cabecera
CSRF (middleware) y la suscripción activa (RN-12), y llevan el
``lock_version`` que se leyó. Las reglas están en el dominio y en los casos de
uso; aquí solo se traducen formas.
"""

from datetime import date
from typing import Annotated, Final
from uuid import UUID

import structlog
from fastapi import APIRouter, Query, Response, status

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.file_response import (
    CSV_MEDIA_TYPE,
    PDF_MEDIA_TYPE,
    XLSX_MEDIA_TYPE,
    file_openapi_response,
    file_response,
)
from kapataz.api.schemas.invoice_mapping import (
    claim_out,
    correction_in,
    correction_options_out,
    cursor_in,
    draft_in,
    invoice_book_out,
    invoice_history_out,
    invoice_out,
    invoice_page_out,
    issue_summary_out,
    movement_in,
    overdue_out,
    phase_in,
    quote_billing_out,
    typed,
)
from kapataz.api.schemas.invoices import (
    ClaimOut,
    CorrectionIn,
    CorrectionOptionsOut,
    CorrectiveDraftIn,
    InvoiceBookOut,
    InvoiceCreateIn,
    InvoiceDraftIn,
    InvoiceDraftsOut,
    InvoiceFilterValue,
    InvoiceHistoryOut,
    InvoiceIssueIn,
    InvoiceOut,
    InvoicePageOut,
    InvoicePartyIn,
    IssueSummaryOut,
    MovementIn,
    OverbillingCorrectionIn,
    OverdueOut,
    QuoteBillingOut,
    QuoteCloseBillingIn,
    QuoteInvoiceIn,
)
from kapataz.api.schemas.quote_mapping import money_in
from kapataz.application.ports.invoice_book import InvoiceBookFormat
from kapataz.application.ports.receivables import MAX_INVOICE_SEARCH_LENGTH, InvoiceFilter
from kapataz.application.use_cases.invoices.issue_summary import (
    IssueConfirmation,
    ShownParty,
)
from kapataz.application.use_cases.invoices.list_invoices import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from kapataz.domain.billing.ids import InvoiceId, PaymentId, QuoteId
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.customers.model import CustomerId

# Sin prefijo: facturar un presupuesto cuelga del presupuesto.
router = APIRouter(tags=["facturas"])

_NOT_FOUND: Final = (
    "404 `/problemas/factura-no-encontrada`: no existe o es de otra cuenta (no se distingue)."
)
_CHANGED: Final = (
    "409 `/problemas/factura-modificada`: otro cambio se guardó después de abrirla; hay que "
    "volver a cargarla."
)
_ISSUED: Final = "409 `/problemas/factura-emitida-inmutable` si ya está emitida (RN-F-02)."
_INACTIVE: Final = "403 `/problemas/suscripcion-inactiva` sin suscripción activa (RN-12)."


def _bind(use_case: str) -> None:
    structlog.contextvars.bind_contextvars(use_case=use_case)


@router.post(
    "/invoices",
    response_model=InvoiceOut,
    status_code=status.HTTP_201_CREATED,
    summary="Crea el borrador de una factura suelta",
    description=(
        "Con el cliente y, si se quiere, la descripción; lo demás se rellena en el borrador. No "
        "gasta número. 422 `/problemas/cliente-no-encontrado` si el cliente no es de la cuenta. "
        f"{_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 422),
)
async def create_invoice(
    body: InvoiceCreateIn, user: CurrentUser, services: Services
) -> InvoiceOut:
    _bind("create_invoice_draft")
    view = await services.create_invoice_draft.execute(
        user.tenant_id, user.user_id, CustomerId(body.customer_id), typed(body.description)
    )
    return invoice_out(view)


@router.post(
    "/quotes/{quote_id}/invoices",
    response_model=InvoiceDraftsOut,
    status_code=status.HTTP_201_CREATED,
    summary="Prepara la factura completa o una fase de un presupuesto aceptado",
    description=(
        "Todo de una vez, anticipo, certificación o final (RF-FA-10). Salen dos borradores si lo "
        "que se vende aparte va a otro tipo de IVA que la obra; por fases, con la final. 409 "
        "`/problemas/fase-no-disponible` con `reason`. 404 "
        "`/problemas/presupuesto-no-encontrado`. 422 `/problemas/linea-no-encontrada` si una "
        "línea certificada no es del presupuesto, `/problemas/lineas-con-otro-iva` si no es de "
        "la obra y `/problemas/tipo-de-iva-no-valido` si la inversión del sujeto pasivo no cabe. "
        f"{_INACTIVE}"
    ),
    responses=problem_openapi_responses(
        401, 403, 404, 409, 422, extended={409: "PhaseNotAvailableProblem"}
    ),
)
async def invoice_quote(
    quote_id: UUID, body: QuoteInvoiceIn, user: CurrentUser, services: Services
) -> InvoiceDraftsOut:
    _bind("invoice_quote")
    views = await services.invoice_quote.execute(
        user.tenant_id, user.user_id, QuoteId(quote_id), phase_in(body)
    )
    return InvoiceDraftsOut(items=[invoice_out(view) for view in views])


@router.get(
    "/quotes/{quote_id}/billing",
    response_model=QuoteBillingOut,
    summary="Lo facturado de un presupuesto y qué se puede facturar ahora",
    description=(
        "Presupuestado, facturado, pendiente y diferencia; las facturas y los borradores de la "
        "obra; cada fase, con el motivo si no se puede preparar; y lo certificado de cada línea. "
        "404 `/problemas/presupuesto-no-encontrado`."
    ),
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_quote_billing(
    quote_id: UUID, user: CurrentUser, services: Services
) -> QuoteBillingOut:
    _bind("get_quote_billing")
    view = await services.get_quote_billing.execute(user.tenant_id, QuoteId(quote_id))
    return quote_billing_out(view)


@router.post(
    "/quotes/{quote_id}/close-billing",
    response_model=QuoteBillingOut,
    summary="Da la obra por facturada cuando no queda nada por facturar",
    description=(
        "Con el borrador de la fase final a 0,00 € (`settled`): lo borra y el presupuesto pasa a "
        "facturado, sin emitir nada. 409 `/problemas/fase-no-disponible` con `reason` si aún "
        "queda algo, si se ha facturado de más o si hay otro borrador de la obra. 404 "
        f"`/problemas/presupuesto-no-encontrado`. {_NOT_FOUND} {_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(
        401, 403, 404, 409, 422, extended={409: "PhaseNotAvailableProblem"}
    ),
)
async def close_quote_billing(
    quote_id: UUID, body: QuoteCloseBillingIn, user: CurrentUser, services: Services
) -> QuoteBillingOut:
    _bind("close_quote_billing")
    view = await services.close_quote_billing.execute(
        user.tenant_id,
        user.user_id,
        QuoteId(quote_id),
        InvoiceId(body.final_draft_id),
        body.lock_version,
    )
    return quote_billing_out(view)


@router.get(
    "/invoices",
    response_model=InvoicePageOut,
    summary="Lista las facturas con su saldo",
    description=(
        "Borradores primero y después las emitidas, de la más reciente a la más antigua. Con los "
        "filtros de cobro sale una por saldo (ADR-037). Búsqueda `q` en el número y el cliente "
        "(sin acentos ni mayúsculas) y paginación por `cursor`. `counts` da cuántas hay en cada "
        "filtro con esa búsqueda. 422 `/problemas/cursor-no-valido`."
    ),
    responses=problem_openapi_responses(401, 422),
)
async def list_invoices(
    user: CurrentUser,
    services: Services,
    state: InvoiceFilterValue = "all",
    q: Annotated[str | None, Query(max_length=MAX_INVOICE_SEARCH_LENGTH)] = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> InvoicePageOut:
    _bind("list_invoices")
    page = await services.list_invoices.execute(
        user.tenant_id,
        wanted=InvoiceFilter(state),
        search=q,
        after=None if cursor is None else cursor_in(cursor),
        limit=limit,
    )
    return invoice_page_out(page)


# Antes que ``/invoices/{invoice_id}``, que si no se quedaría con la ruta.
@router.get(
    "/invoices/overdue",
    response_model=OverdueOut,
    summary="Cuántas facturas han vencido y cuánto suma lo vencido",
    description="Para el aviso al abrir la app (RF-FA-14).",
    responses=problem_openapi_responses(401),
)
async def get_overdue_summary(user: CurrentUser, services: Services) -> OverdueOut:
    _bind("get_overdue_summary")
    return overdue_out(await services.get_overdue_summary.execute(user.tenant_id))


_PERIOD: Final = (
    "Por fecha de expedición, con los dos días incluidos; sin `start` ni `end`, el trimestre en "
    "curso en España. Solo las emitidas con la app: ni borradores ni facturas importadas."
)
_BAD_PERIOD: Final = (
    "422 `/problemas/periodo-no-valido` si falta una de las dos fechas o están al revés, y "
    "`/problemas/consulta-demasiado-amplia` si hay demasiadas facturas para un solo fichero."
)
_StartDay = Annotated[date | None, Query(description="Primer día del periodo.")]
_EndDay = Annotated[date | None, Query(description="Último día del periodo.")]
_BOOK_MEDIA_TYPES: Final = {
    InvoiceBookFormat.XLSX: XLSX_MEDIA_TYPE,
    InvoiceBookFormat.CSV: CSV_MEDIA_TYPE,
}


@router.get(
    "/invoices/export",
    summary="Descarga el libro de facturas emitidas, en Excel o CSV",
    description=(
        f"{_PERIOD} El Excel lleva una fila de totales, que es lo facturado; el CSV, no. No "
        f"exige la suscripción activa (RN-12). {_BAD_PERIOD}"
    ),
    response_class=Response,
    responses={
        200: file_openapi_response("El fichero, como descarga.", XLSX_MEDIA_TYPE, CSV_MEDIA_TYPE),
        **problem_openapi_responses(401, 422),
    },
)
async def export_invoice_book(
    user: CurrentUser,
    services: Services,
    file_format: Annotated[InvoiceBookFormat, Query(alias="format")] = InvoiceBookFormat.XLSX,
    start: _StartDay = None,
    end: _EndDay = None,
) -> Response:
    _bind("export_invoice_book")
    exported = await services.export_invoice_book.execute(user.tenant_id, file_format, start, end)
    return file_response(exported.content, exported.filename, _BOOK_MEDIA_TYPES[file_format])


@router.get(
    "/invoices/export/summary",
    response_model=InvoiceBookOut,
    summary="Cuántas facturas entran en la exportación y cuánto suman",
    description=f"{_PERIOD} {_BAD_PERIOD}",
    responses=problem_openapi_responses(401, 422),
)
async def get_export_summary(
    user: CurrentUser, services: Services, start: _StartDay = None, end: _EndDay = None
) -> InvoiceBookOut:
    _bind("get_export_summary")
    return invoice_book_out(await services.get_invoice_book.execute(user.tenant_id, start, end))


@router.get(
    "/invoices/{invoice_id}",
    response_model=InvoiceOut,
    summary="Una factura o un borrador",
    description=_NOT_FOUND,
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_invoice(invoice_id: UUID, user: CurrentUser, services: Services) -> InvoiceOut:
    _bind("get_invoice")
    return invoice_out(await services.get_invoice.execute(user.tenant_id, InvoiceId(invoice_id)))


@router.get(
    "/invoices/{invoice_id}/pdf",
    summary="El PDF de una factura o la vista previa de su borrador",
    description=(
        "Se genera al pedirlo y no cambia nada. El de una emitida sale de lo que se guardó al "
        "emitirla, así que es siempre el mismo. El de un borrador lleva la marca «BORRADOR» y no "
        "tiene número: es solo para verlo (`Content-Disposition: inline`), no para compartirlo "
        "ni descargarlo. En la demostración, los dos llevan «Documento de demostración». No "
        f"exige la suscripción activa (RN-12). {_NOT_FOUND}"
    ),
    response_class=Response,
    responses={
        200: file_openapi_response("El PDF.", PDF_MEDIA_TYPE),
        **problem_openapi_responses(401, 404, 422),
    },
)
async def get_invoice_pdf(invoice_id: UUID, user: CurrentUser, services: Services) -> Response:
    _bind("render_invoice_pdf")
    invoice = await services.render_invoice_pdf.execute(user.tenant_id, InvoiceId(invoice_id))
    return file_response(
        invoice.pdf.content, invoice.pdf.filename, PDF_MEDIA_TYPE, inline=invoice.is_draft
    )


@router.put(
    "/invoices/{invoice_id}/draft",
    response_model=InvoiceOut,
    summary="Guarda el borrador que se está editando",
    description=(
        "Sustituye todo el contenido y vuelve a decidir el IVA de la obra (RN-F-13). Si sale de "
        "un presupuesto, el cliente, el destinatario y la vivienda son los suyos. 422 "
        "`/problemas/lineas-con-otro-iva` si lo que no es obra va a otro tipo: necesita su propia "
        "factura. 422 `/problemas/linea-no-encontrada` si una línea cita otra que no es del "
        "presupuesto. De una fase final se mandan los trabajos realizados: las restas de lo "
        f"facturado las pone el servidor. {_ISSUED} {_NOT_FOUND} {_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def update_invoice_draft(
    invoice_id: UUID, body: InvoiceDraftIn, user: CurrentUser, services: Services
) -> InvoiceOut:
    _bind("update_invoice_draft")
    view = await services.update_invoice_draft.execute(
        user.tenant_id, InvoiceId(invoice_id), body.lock_version, draft_in(body)
    )
    return invoice_out(view)


@router.delete(
    "/invoices/{invoice_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Borra un borrador",
    description=(
        "No se pierde ningún número. Si era de un presupuesto, se puede volver a facturar. "
        f"{_ISSUED} {_NOT_FOUND} {_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def delete_invoice_draft(
    invoice_id: UUID,
    user: CurrentUser,
    services: Services,
    lock_version: Annotated[int, Query(ge=0, description="El `lock_version` que se leyó.")],
) -> None:
    _bind("delete_invoice_draft")
    await services.delete_invoice_draft.execute(
        user.tenant_id, user.user_id, InvoiceId(invoice_id), lock_version
    )


@router.get(
    "/invoices/{invoice_id}/issue-summary",
    response_model=IssueSummaryOut,
    summary="Lo que hay que saber antes de emitir: número, fecha, total y lo que falta",
    description=(
        "Consulta sin efecto para la hoja de confirmación: no reserva el número. Con algo en "
        f"`missing` o con `series_clash`, `POST /issue` no emitiría. 409 "
        "`/problemas/fase-no-disponible` con `reason` si de una fase final no sale una factura. "
        f"{_ISSUED} {_NOT_FOUND}"
    ),
    responses=problem_openapi_responses(
        401, 404, 409, 422, extended={409: "PhaseNotAvailableProblem"}
    ),
)
async def get_issue_summary(
    invoice_id: UUID, user: CurrentUser, services: Services
) -> IssueSummaryOut:
    _bind("get_issue_summary")
    summary = await services.get_issue_summary.execute(user.tenant_id, InvoiceId(invoice_id))
    return issue_summary_out(summary)


def _shown(party: InvoicePartyIn | None) -> ShownParty | None:
    return None if party is None else ShownParty(**party.model_dump())


@router.post(
    "/invoices/{invoice_id}/issue",
    response_model=InvoiceOut,
    summary="Emite la factura: le da número y ya no cambia",
    description=(
        "Lleva lo que el usuario confirmó, también lo que supera lo pendiente del presupuesto "
        "(`accepted_excess`, RN-F-11), el vencimiento y las partes. Si algo ya no es eso, no "
        "emite: 409 "
        "`/problemas/resumen-de-emision-desactualizado` con el `summary` nuevo. 422 "
        "`/problemas/faltan-datos-obligatorios` con `missing` (RN-F-06). 409 "
        "`/problemas/serie-no-disponible` si la serie parece la de las facturas importadas de "
        "este año. 403 `/problemas/emision-solo-en-demostracion` fuera de la demostración "
        f"(RN-13). Con un error no se gasta ningún número. {_ISSUED} {_NOT_FOUND} {_CHANGED} "
        f"{_INACTIVE}"
    ),
    responses=problem_openapi_responses(
        401,
        403,
        404,
        409,
        422,
        extended={409: "IssueSummaryOutdatedProblem", 422: "MissingIssueDataProblem"},
    ),
)
async def issue_invoice(
    invoice_id: UUID, body: InvoiceIssueIn, user: CurrentUser, services: Services
) -> InvoiceOut:
    _bind("issue_invoice")
    confirmed = IssueConfirmation(
        lock_version=body.lock_version,
        number=DocumentNumber.parse(body.number),
        issue_date=body.issue_date,
        due_date=body.due_date,
        issuer=_shown(body.issuer),
        recipient=_shown(body.recipient),
        accepted_excess=money_in(body.accepted_excess),
    )
    issued = await services.issue_invoice.execute(
        user.tenant_id, user.user_id, InvoiceId(invoice_id), confirmed
    )
    return invoice_out(issued.view)


_NOT_ISSUED: Final = "409 `/problemas/factura-sin-emitir` si es un borrador."
_SUBSTITUTED: Final = (
    "409 `/problemas/factura-ya-sustituida` con `substituted_by`: se cobra y se corrige esa."
)


@router.post(
    "/invoices/{invoice_id}/payments",
    response_model=InvoiceOut,
    status_code=status.HTTP_201_CREATED,
    summary="Apunta un cobro o una devolución",
    description=(
        "Con un cobro mayor que lo pendiente, 409 `/problemas/cobro-superior-al-pendiente` con "
        "`pending` (RN-F-10); con una devolución mayor que lo cobrado de más, 409 "
        "`/problemas/devolucion-superior-a-lo-cobrado-de-mas` con `refundable`. Los topes son "
        "los del saldo que comparte con sus rectificativas (ADR-037). 422 "
        "`/problemas/cobro-no-valido` si el importe no es mayor que cero o la fecha es futura. "
        f"{_NOT_ISSUED} {_SUBSTITUTED} {_NOT_FOUND} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(
        401,
        403,
        404,
        409,
        422,
        extended={
            409: (
                "PaymentExceedsPendingProblem",
                "RefundExceedsOverpaidProblem",
                "InvoiceSubstitutedProblem",
            )
        },
    ),
)
async def register_movement(
    invoice_id: UUID, body: MovementIn, user: CurrentUser, services: Services
) -> InvoiceOut:
    _bind("register_movement")
    view = await services.register_movement.execute(
        user.tenant_id, user.user_id, InvoiceId(invoice_id), movement_in(body)
    )
    return invoice_out(view)


@router.post(
    "/invoices/{invoice_id}/payments/{payment_id}/void",
    response_model=InvoiceOut,
    summary="Anula un cobro o una devolución mal apuntados",
    description=(
        "Sigue a la vista, pero deja de contar. No tiene vuelta atrás: se apunta el bueno. 409 "
        "`/problemas/movimiento-ya-anulado`; 409 `/problemas/anulacion-no-permitida` si lo "
        "devuelto pasara a ser más que lo cobrado. 404 `/problemas/cobro-no-encontrado` si no "
        f"es de las facturas que comparten el saldo. {_NOT_ISSUED} {_NOT_FOUND} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def void_movement(
    invoice_id: UUID, payment_id: UUID, user: CurrentUser, services: Services
) -> InvoiceOut:
    _bind("void_movement")
    view = await services.void_movement.execute(
        user.tenant_id, user.user_id, InvoiceId(invoice_id), PaymentId(payment_id)
    )
    return invoice_out(view)


@router.get(
    "/invoices/{invoice_id}/claim",
    response_model=ClaimOut,
    summary="Mensaje para reclamar lo vencido",
    description=(
        "Texto sin IA que el usuario edita y envía; no se guarda. Pide lo vencido, no todo lo "
        "pendiente (RF-FA-14). 409 `/problemas/factura-no-vencida` si no hay nada vencido. "
        f"{_NOT_ISSUED} {_SUBSTITUTED} {_NOT_FOUND}"
    ),
    responses=problem_openapi_responses(
        401, 404, 409, 422, extended={409: "InvoiceSubstitutedProblem"}
    ),
)
async def get_claim(invoice_id: UUID, user: CurrentUser, services: Services) -> ClaimOut:
    _bind("get_claim")
    return claim_out(await services.get_claim.execute(user.tenant_id, InvoiceId(invoice_id)))


@router.get(
    "/invoices/{invoice_id}/history",
    response_model=InvoiceHistoryOut,
    summary="Lo que se ha hecho con una factura y con las que comparten su saldo",
    description=(
        "Del más reciente al más antiguo (RF-FA-08): preparar, emitir, cobrar, devolver y anular, "
        "también lo de sus rectificativas, y quién lo hizo. No exige la suscripción activa "
        f"(RN-12). {_NOT_FOUND}"
    ),
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_invoice_history(
    invoice_id: UUID, user: CurrentUser, services: Services
) -> InvoiceHistoryOut:
    _bind("get_invoice_history")
    history = await services.get_invoice_history.execute(user.tenant_id, InvoiceId(invoice_id))
    return invoice_history_out(history)


@router.get(
    "/invoices/{invoice_id}/corrections",
    response_model=CorrectionOptionsOut,
    summary="Qué se puede corregir de una factura emitida",
    description=(
        "Cada cosa que puede haber pasado, con la clase y el tipo de rectificativa que le "
        "corresponden y, si no se puede usar, el motivo. 409 "
        "`/problemas/correccion-no-disponible` con `reason` `difference_corrective` si es una "
        f"rectificativa por diferencias: se corrige la original. {_NOT_ISSUED} {_SUBSTITUTED} "
        f"{_NOT_FOUND}"
    ),
    responses=problem_openapi_responses(
        401,
        404,
        409,
        422,
        extended={409: ("CorrectionNotAvailableProblem", "InvoiceSubstitutedProblem")},
    ),
)
async def get_correction_options(
    invoice_id: UUID, user: CurrentUser, services: Services
) -> CorrectionOptionsOut:
    _bind("get_correction_options")
    options = await services.get_correction_options.execute(user.tenant_id, InvoiceId(invoice_id))
    return correction_options_out(options)


@router.post(
    "/invoices/{invoice_id}/corrections",
    response_model=InvoiceOut,
    status_code=status.HTTP_201_CREATED,
    summary="Prepara la rectificativa de una factura emitida",
    description=(
        "Se manda qué ha pasado y cómo tenía que ser; la clase, el tipo y las diferencias los "
        "pone el servidor (RF-FA-04, RN-F-03). Sale un borrador, que se emite como los demás. "
        "409 `/problemas/correccion-no-disponible` con `reason`; con `vat_increase`, también "
        "`extra_vat`, lo que tiene que ingresar el profesional (RN-F-13). 422 "
        "`/problemas/factura-no-valida` si lo que se manda no es de ese motivo o de esa factura. "
        f"{_NOT_ISSUED} {_SUBSTITUTED} {_NOT_FOUND} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(
        401,
        403,
        404,
        409,
        422,
        extended={409: ("CorrectionNotAvailableProblem", "InvoiceSubstitutedProblem")},
    ),
)
async def create_correction(
    invoice_id: UUID, body: CorrectionIn, user: CurrentUser, services: Services
) -> InvoiceOut:
    _bind("create_correction")
    view = await services.create_correction.execute(
        user.tenant_id, user.user_id, InvoiceId(invoice_id), correction_in(body)
    )
    return invoice_out(view)


@router.post(
    "/invoices/{invoice_id}/overbilling-corrections",
    response_model=InvoiceDraftsOut,
    status_code=status.HTTP_201_CREATED,
    summary="Prepara las rectificativas de una obra facturada de más",
    description=(
        "Sobre el borrador de la fase final con `outcome` `overbilled` (RN-F-12). Sale un "
        "borrador por tipo de IVA, con lo que no se ha hecho en el motivo. 409 "
        "`/problemas/correccion-no-disponible` con `reason` `not_overbilled` o `draft_exists`. "
        f"{_ISSUED} {_NOT_FOUND} {_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(
        401, 403, 404, 409, 422, extended={409: "CorrectionNotAvailableProblem"}
    ),
)
async def correct_overbilling(
    invoice_id: UUID, body: OverbillingCorrectionIn, user: CurrentUser, services: Services
) -> InvoiceDraftsOut:
    _bind("correct_overbilling")
    views = await services.correct_overbilling.execute(
        user.tenant_id, user.user_id, InvoiceId(invoice_id), body.lock_version
    )
    return InvoiceDraftsOut(items=[invoice_out(view) for view in views])


@router.put(
    "/invoices/{invoice_id}/corrective-draft",
    response_model=InvoiceOut,
    summary="Guarda el motivo y la descripción del borrador de una rectificativa",
    description=(
        "Es lo único que se edita: para cambiar las cantidades se borra y se empieza de nuevo. "
        f"422 `/problemas/factura-no-valida` si no es una rectificativa. {_ISSUED} {_NOT_FOUND} "
        f"{_CHANGED} {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def update_corrective_draft(
    invoice_id: UUID, body: CorrectiveDraftIn, user: CurrentUser, services: Services
) -> InvoiceOut:
    _bind("update_corrective_draft")
    view = await services.update_corrective_draft.execute(
        user.tenant_id,
        InvoiceId(invoice_id),
        body.lock_version,
        reason=body.reason.strip(),
        description=typed(body.description),
    )
    return invoice_out(view)
