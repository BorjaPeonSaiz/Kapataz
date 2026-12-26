"""/api/purchases y /api/suppliers: lo comprado y a quién (RF-CM-01, ``docs/10`` §8).

Solo lectura: una compra nace al aprobar su documento y se retira al excluirlo.
"""

from datetime import date
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Query

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.purchases import (
    PurchaseKindValue,
    PurchasePageOut,
    SupplierListOut,
    cursor_in,
    purchase_page_out,
    supplier_summary_out,
)
from kapataz.application.use_cases.purchases.list_purchases import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
)
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.model import PurchaseKind

router = APIRouter(tags=["compras"])


def _bind(use_case: str) -> None:
    structlog.contextvars.bind_contextvars(use_case=use_case)


@router.get(
    "/purchases",
    response_model=PurchasePageOut,
    summary="Las compras, de la más reciente a la más antigua, con el total del periodo",
    description=(
        "Filtros por proveedor, clase y periodo (las dos fechas, incluidas, o ninguna). El total "
        "solo suma facturas, con los abonos restando (RN-16), y no depende de `kind`. Un "
        "proveedor de otra cuenta da la lista vacía, como uno que no existe. 422 "
        "`/problemas/periodo-no-valido` si falta una de las dos fechas o están al revés, y "
        "`/problemas/cursor-no-valido`."
    ),
    responses=problem_openapi_responses(401, 422),
)
async def list_purchases(
    user: CurrentUser,
    services: Services,
    supplier_id: Annotated[UUID | None, Query()] = None,
    kind: Annotated[PurchaseKindValue | None, Query()] = None,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> PurchasePageOut:
    _bind("list_purchases")
    page = await services.list_purchases.execute(
        user.tenant_id,
        supplier_id=None if supplier_id is None else SupplierId(supplier_id),
        kind=None if kind is None else PurchaseKind(kind),
        start=start,
        end=end,
        after=None if cursor is None else cursor_in(cursor),
        limit=limit,
    )
    return purchase_page_out(page)


@router.get(
    "/suppliers",
    response_model=SupplierListOut,
    summary="Busca proveedores por nombre, sin acentos ni mayúsculas, o por su NIF",
    description=(
        "El nombre, por cualquier parte; el NIF, completo. Sin `q`, los primeros por orden "
        "alfabético. Como mucho 20."
    ),
    responses=problem_openapi_responses(401, 422),
)
async def search_suppliers(
    user: CurrentUser,
    services: Services,
    # Sin NUL: PostgreSQL no lo admite en un texto.
    q: Annotated[str | None, Query(max_length=MAX_PARTY_NAME_LENGTH, pattern=r"^[^\x00]*$")] = None,
) -> SupplierListOut:
    _bind("search_suppliers")
    found = await services.search_suppliers.execute(user.tenant_id, q)
    return SupplierListOut(items=[supplier_summary_out(supplier) for supplier in found])
