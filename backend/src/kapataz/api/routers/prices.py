"""/api/prices: precio habitual y precio propuesto de un concepto (RN-06, RN-07, ADR-023).

Las dos rutas leen las mismas muestras que la herramienta ``precio_habitual``
del agente: las 200 más recientes de los últimos 36 meses, de facturas
emitidas ordinarias y del histórico aprobado (RN-08), y con ``unit`` solo
las de una unidad compatible. Así el chat y el editor dan la misma cifra.
Solo leen: no hace falta suscripción activa.
"""

from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Query

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.quote_mapping import price_proposal_out, usual_price_out
from kapataz.api.schemas.quotes import VISIBLE_TEXT, PriceProposalOut, UsualPriceOut
from kapataz.application.use_cases.prices.propose_quote_lines import LinePriceRequest
from kapataz.application.use_cases.queries.usual_price import MAX_CONCEPT_LENGTH
from kapataz.domain.billing.line_item import MAX_LINE_DESCRIPTION_LENGTH
from kapataz.domain.catalog.model import MAX_UNIT_LENGTH, CatalogItemId

router = APIRouter(prefix="/prices", tags=["precios"])

_UNIT = Query(
    max_length=MAX_UNIT_LENGTH,
    description="Unidad de la línea («ud», «m2», «h»): solo cuentan las muestras de una unidad "
    "compatible y las que no traen unidad. Sin ella, cuentan todas.",
)


@router.get(
    "/usual",
    response_model=UsualPriceOut,
    summary="Lo que sueles cobrar por un concepto",
    description=(
        "Muestras de las facturas emitidas y del histórico aprobado (RN-08) cuyo concepto tiene "
        "todas las palabras pedidas: las 200 más recientes de los últimos 36 meses. `price` es "
        "`null` sin muestras; con menos de 3, `reliable` es falso (RN-07). 422 "
        "`/problemas/unidad-no-valida` con espacios en los bordes."
    ),
    responses=problem_openapi_responses(401, 422, 503),
)
async def usual_price(
    user: CurrentUser,
    services: Services,
    concept: Annotated[
        str, Query(min_length=1, max_length=MAX_CONCEPT_LENGTH, pattern=VISIBLE_TEXT)
    ],
    unit: Annotated[str | None, _UNIT] = None,
) -> UsualPriceOut:
    structlog.contextvars.bind_contextvars(use_case="get_usual_price")
    result = await services.get_usual_price.execute(user.tenant_id, concept, unit=unit)
    return usual_price_out(result)


@router.get(
    "/proposal",
    response_model=PriceProposalOut,
    summary="El precio que se propone para una línea y de dónde sale",
    description=(
        "La misma regla que `use_proposal` al guardar una línea: el concepto del catálogo "
        "(`catalog_item_id` o, sin él, el activo que se llama igual) y, si no hay, la mediana "
        "del histórico con 3 o más muestras (ADR-023). Sin origen, `unit_price` es `null` y "
        "`usual` dice cuántas muestras hay. No guarda nada. 422 "
        "`/problemas/concepto-de-linea-no-encontrado` si el concepto del catálogo no es de la "
        "cuenta y `/problemas/unidad-no-valida`."
    ),
    responses=problem_openapi_responses(401, 422, 503),
)
async def price_proposal(
    user: CurrentUser,
    services: Services,
    concept: Annotated[
        str, Query(min_length=1, max_length=MAX_LINE_DESCRIPTION_LENGTH, pattern=VISIBLE_TEXT)
    ],
    unit: Annotated[str | None, _UNIT] = None,
    catalog_item_id: Annotated[
        UUID | None, Query(description="El concepto del catálogo elegido para la línea.")
    ] = None,
) -> PriceProposalOut:
    structlog.contextvars.bind_contextvars(use_case="propose_quote_lines")
    request = LinePriceRequest(
        description=concept,
        unit=unit,
        catalog_item_id=None if catalog_item_id is None else CatalogItemId(catalog_item_id),
    )
    [result] = await services.propose_quote_lines.execute(user.tenant_id, [request])
    return price_proposal_out(result)
