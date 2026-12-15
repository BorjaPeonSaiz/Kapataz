"""/api/catalog-items: catálogo de conceptos (RF-CF-02, §9 de ``docs/07``).

Cuenta de la sesión en toda ruta: un concepto de otra cuenta responde 404
(RN-10). Archivar no borra y es reversible; no hay «Eliminar» en este bloque.
Las sugerencias desde el histórico (§9.4, D9) solo entran si el usuario las
acepta, con el precio que vuelve a calcular el servidor.
"""

from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Query, Response, status

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.quote_mapping import (
    catalog_item_out,
    catalog_suggestion_out,
    money_in,
)
from kapataz.api.schemas.quotes import (
    CatalogItemIn,
    CatalogItemListOut,
    CatalogItemOut,
    CatalogSuggestionAcceptIn,
    CatalogSuggestionDismissIn,
    CatalogSuggestionListOut,
)
from kapataz.application.use_cases.catalog.common import CatalogItemInput
from kapataz.domain.catalog.model import MAX_CONCEPT_LENGTH, CatalogItemId

router = APIRouter(prefix="/catalog-items", tags=["catalogo"])

_NOT_FOUND = "404 `/problemas/concepto-no-encontrado`: no existe o es de otra cuenta."
_DUPLICATE = (
    "409 `/problemas/concepto-repetido`: ya hay un concepto activo con ese nombre (sin "
    "distinguir mayúsculas)."
)
_INACTIVE = "403 `/problemas/suscripcion-inactiva` sin suscripción activa (RN-12)."


def _bind(use_case: str) -> None:
    structlog.contextvars.bind_contextvars(use_case=use_case)


def _input(body: CatalogItemIn) -> CatalogItemInput:
    return CatalogItemInput(
        concept=body.concept,
        unit=body.unit,
        reference_price=money_in(body.reference_price),
        is_material=body.is_material,
    )


@router.get(
    "",
    response_model=CatalogItemListOut,
    summary="Conceptos activos (o archivados), por orden alfabético",
    responses=problem_openapi_responses(401, 422),
)
async def list_catalog_items(
    user: CurrentUser,
    services: Services,
    *,
    archived: bool = False,
    q: Annotated[str | None, Query(max_length=MAX_CONCEPT_LENGTH)] = None,
) -> CatalogItemListOut:
    _bind("list_catalog_items")
    items = await services.list_catalog_items.execute(user.tenant_id, archived=archived, search=q)
    return CatalogItemListOut(items=[catalog_item_out(item) for item in items])


@router.get(
    "/suggestions",
    response_model=CatalogSuggestionListOut,
    summary="Conceptos frecuentes de tu histórico que aún no están en el catálogo",
    description=(
        "Los que se repiten 3 o más veces en lo facturado de los últimos 36 meses (facturas "
        "emitidas y del histórico aprobado, RN-08) y no están en el catálogo, ni activos ni "
        "archivados, ni se han descartado, con la mediana sin atípicos, su rango y sus "
        "muestras (RN-07). No se "
        "guardan: excluir un documento las recalcula."
    ),
    responses=problem_openapi_responses(401, 503),
)
async def list_catalog_suggestions(
    user: CurrentUser, services: Services
) -> CatalogSuggestionListOut:
    _bind("list_catalog_suggestions")
    suggestions = await services.list_catalog_suggestions.execute(user.tenant_id)
    return CatalogSuggestionListOut(items=[catalog_suggestion_out(item) for item in suggestions])


@router.post(
    "/suggestions/accept",
    response_model=CatalogItemOut,
    status_code=status.HTTP_201_CREATED,
    summary="Añade al catálogo una sugerencia del histórico",
    description=(
        "Crea el concepto con `origin = history` y, como precio de referencia, la mediana que "
        "el servidor vuelve a calcular en este momento para ese concepto y esa unidad: la "
        "petición no lleva ninguna cifra. 409 `/problemas/sugerencia-no-disponible` si ya no "
        f"hay 3 muestras que cuenten. {_DUPLICATE} 422 `/problemas/concepto-no-valido` o "
        f"`/problemas/unidad-no-valida`. {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 409, 422, 503),
)
async def accept_catalog_suggestion(
    body: CatalogSuggestionAcceptIn, user: CurrentUser, services: Services
) -> CatalogItemOut:
    _bind("accept_catalog_suggestion")
    item = await services.accept_catalog_suggestion.execute(
        user.tenant_id, concept=body.concept, unit=body.unit
    )
    return catalog_item_out(item)


@router.post(
    "/suggestions/dismiss",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Descarta una sugerencia: no vuelve a salir en la cuenta",
    description=(
        "Vale para el concepto sin distinguir mayúsculas ni tildes y para su unidad. Repetirlo "
        "no cambia nada, y el concepto se puede añadir a mano. 422 "
        f"`/problemas/concepto-no-valido` o `/problemas/unidad-no-valida`. {_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 422),
)
async def dismiss_catalog_suggestion(
    body: CatalogSuggestionDismissIn, user: CurrentUser, services: Services
) -> Response:
    _bind("dismiss_catalog_suggestion")
    await services.dismiss_catalog_suggestion.execute(
        user.tenant_id, concept=body.concept, unit=body.unit
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "",
    response_model=CatalogItemOut,
    status_code=status.HTTP_201_CREATED,
    summary="Añade un concepto al catálogo",
    description=(
        f"422 `/problemas/concepto-no-valido` o `/problemas/importe-no-valido`. {_DUPLICATE} "
        f"{_INACTIVE}"
    ),
    responses=problem_openapi_responses(401, 403, 409, 422),
)
async def create_catalog_item(
    body: CatalogItemIn, user: CurrentUser, services: Services
) -> CatalogItemOut:
    _bind("create_catalog_item")
    item = await services.create_catalog_item.execute(user.tenant_id, _input(body))
    return catalog_item_out(item)


@router.put(
    "/{item_id}",
    response_model=CatalogItemOut,
    summary="Edita un concepto; los presupuestos que lo citan no cambian",
    description=f"{_NOT_FOUND} {_DUPLICATE} {_INACTIVE}",
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def update_catalog_item(
    item_id: UUID, body: CatalogItemIn, user: CurrentUser, services: Services
) -> CatalogItemOut:
    _bind("update_catalog_item")
    item = await services.update_catalog_item.execute(
        user.tenant_id, CatalogItemId(item_id), _input(body)
    )
    return catalog_item_out(item)


@router.post(
    "/{item_id}/archive",
    response_model=CatalogItemOut,
    summary="Archiva un concepto: deja de proponerse, pero no se borra",
    description=f"Archivar dos veces devuelve lo mismo. {_NOT_FOUND} {_INACTIVE}",
    responses=problem_openapi_responses(401, 403, 404, 422),
)
async def archive_catalog_item(
    item_id: UUID, user: CurrentUser, services: Services
) -> CatalogItemOut:
    _bind("archive_catalog_item")
    item = await services.archive_catalog_item.execute(user.tenant_id, CatalogItemId(item_id))
    return catalog_item_out(item)


@router.post(
    "/{item_id}/restore",
    response_model=CatalogItemOut,
    summary="Restaura un concepto archivado",
    description=f"{_NOT_FOUND} {_DUPLICATE} {_INACTIVE}",
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def restore_catalog_item(
    item_id: UUID, user: CurrentUser, services: Services
) -> CatalogItemOut:
    _bind("restore_catalog_item")
    item = await services.restore_catalog_item.execute(user.tenant_id, CatalogItemId(item_id))
    return catalog_item_out(item)
