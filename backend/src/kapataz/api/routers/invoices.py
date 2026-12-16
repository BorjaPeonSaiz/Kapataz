"""/api/invoices: borradores y emisión de facturas (RF-FA-01 a RF-FA-03, ``docs/08`` §8 y §9).

Toda ruta trabaja con la cuenta de la sesión: un id de otra cuenta responde
404, igual que uno que no existe (RN-10). Las escrituras exigen la cabecera
CSRF (middleware) y la suscripción activa (RN-12), y llevan el
``lock_version`` que se leyó. Las reglas están en el dominio y en los casos de
uso; aquí solo se traducen formas.
"""

from typing import Annotated, Final
from uuid import UUID

import structlog
from fastapi import APIRouter, Query, status

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.invoice_mapping import (
    draft_in,
    invoice_out,
    issue_summary_out,
    phase_in,
    quote_billing_out,
    typed,
)
from kapataz.api.schemas.invoices import (
    InvoiceCreateIn,
    InvoiceDraftIn,
    InvoiceDraftsOut,
    InvoiceIssueIn,
    InvoiceOut,
    IssueSummaryOut,
    QuoteBillingOut,
    QuoteCloseBillingIn,
    QuoteInvoiceIn,
)
from kapataz.api.schemas.quote_mapping import money_in
from kapataz.application.use_cases.invoices.issue_summary import IssueConfirmation
from kapataz.domain.billing.ids import InvoiceId, QuoteId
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
    "/invoices/{invoice_id}",
    response_model=InvoiceOut,
    summary="Una factura o un borrador",
    description=_NOT_FOUND,
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_invoice(invoice_id: UUID, user: CurrentUser, services: Services) -> InvoiceOut:
    _bind("get_invoice")
    return invoice_out(await services.get_invoice.execute(user.tenant_id, InvoiceId(invoice_id)))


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


@router.post(
    "/invoices/{invoice_id}/issue",
    response_model=InvoiceOut,
    summary="Emite la factura: le da número y ya no cambia",
    description=(
        "Lleva lo que el usuario confirmó, también lo que supera lo pendiente del presupuesto "
        "(`accepted_excess`, RN-F-11). Si algo ya no es eso, no emite: 409 "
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
        accepted_excess=money_in(body.accepted_excess),
    )
    issued = await services.issue_invoice.execute(
        user.tenant_id, user.user_id, InvoiceId(invoice_id), confirmed
    )
    return invoice_out(issued.view)
