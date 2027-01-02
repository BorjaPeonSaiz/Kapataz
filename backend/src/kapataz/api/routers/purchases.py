"""/api/purchases y /api/suppliers: lo comprado y a quién (RF-CM-01, ``docs/10`` §8).

Las compras son de solo lectura: nacen al aprobar su documento y se retiran al
excluirlo. Un proveedor nace con su primera compra, y después se corrige, se
fusiona con otro o se borra (RF-CM-02, ``docs/11`` §6.3).
"""

from datetime import date
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, HTTPException, Query, status

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.purchases import (
    NO_NUL,
    PurchaseKindValue,
    PurchasePageOut,
    SupplierDetailOut,
    SupplierListOut,
    SupplierMergeIn,
    SupplierUpdateIn,
    cursor_in,
    purchase_page_out,
    supplier_detail_out,
    supplier_summary_out,
)
from kapataz.application.use_cases.documents.common import SupplierNotFoundError
from kapataz.application.use_cases.purchases.list_purchases import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
)
from kapataz.application.use_cases.purchases.manage_suppliers import AbsorbedSupplierNotFoundError
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.purchases.model import PurchaseKind
from kapataz.domain.purchases.supplier import SupplierTaxId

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
    q: Annotated[str | None, Query(max_length=MAX_PARTY_NAME_LENGTH, pattern=NO_NUL)] = None,
) -> SupplierListOut:
    _bind("search_suppliers")
    found = await services.search_suppliers.execute(user.tenant_id, q)
    return SupplierListOut(items=[supplier_summary_out(supplier) for supplier in found])


@router.get(
    "/suppliers/{supplier_id}",
    response_model=SupplierDetailOut,
    summary="Un proveedor con sus datos y cuántas compras tiene",
    responses=problem_openapi_responses(401, 404, 422),
)
async def get_supplier(
    supplier_id: UUID, user: CurrentUser, services: Services
) -> SupplierDetailOut:
    _bind("get_supplier")
    try:
        detail = await services.get_supplier.execute(user.tenant_id, SupplierId(supplier_id))
    except SupplierNotFoundError as exc:
        raise _no_such_supplier() from exc
    return supplier_detail_out(detail)


@router.put(
    "/suppliers/{supplier_id}",
    response_model=SupplierDetailOut,
    summary="Corrige el nombre, el NIF y el domicilio de un proveedor",
    description=(
        "Sus documentos no cambian. El NIF puede ser extranjero. 409 "
        "`/problemas/datos-modificados` si cambió desde que se leyó, o "
        "`/problemas/proveedor-con-nif-repetido`. 422 `/problemas/proveedor-no-valido` o "
        "`/problemas/nif-no-valido`. 403 `/problemas/suscripcion-inactiva` (RN-12)."
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def update_supplier(
    supplier_id: UUID, body: SupplierUpdateIn, user: CurrentUser, services: Services
) -> SupplierDetailOut:
    _bind("update_supplier")
    try:
        detail = await services.update_supplier.execute(
            user.tenant_id,
            SupplierId(supplier_id),
            name=body.name,
            tax_id=None if body.tax_id is None else SupplierTaxId.parse(body.tax_id),
            address=body.address,
            lock_version=body.lock_version,
        )
    except SupplierNotFoundError as exc:
        raise _no_such_supplier() from exc
    return supplier_detail_out(detail)


@router.post(
    "/suppliers/{supplier_id}/merge",
    response_model=SupplierDetailOut,
    summary="Fusiona otro proveedor en este. No se puede deshacer",
    description=(
        "Las compras del otro pasan a este, y el otro se borra. Este conserva sus datos y solo "
        "toma del otro el NIF o el domicilio que le falten. 409 `/problemas/datos-modificados` si "
        "alguno de los dos cambió desde que se leyó. 422 `/problemas/fusion-no-valida` consigo "
        "mismo, o `/problemas/proveedor-no-encontrado` si el otro no existe. 403 "
        "`/problemas/suscripcion-inactiva` (RN-12)."
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def merge_suppliers(
    supplier_id: UUID, body: SupplierMergeIn, user: CurrentUser, services: Services
) -> SupplierDetailOut:
    _bind("merge_suppliers")
    try:
        detail = await services.merge_suppliers.execute(
            user.tenant_id,
            SupplierId(supplier_id),
            SupplierId(body.absorbed_id),
            lock_version=body.lock_version,
            absorbed_lock_version=body.absorbed_lock_version,
        )
    except AbsorbedSupplierNotFoundError:
        raise
    except SupplierNotFoundError as exc:
        raise _no_such_supplier() from exc
    return supplier_detail_out(detail)


@router.delete(
    "/suppliers/{supplier_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Borra un proveedor sin compras",
    description=(
        "409 `/problemas/proveedor-con-compras` si tiene alguna, o `/problemas/datos-modificados` "
        "si cambió desde que se leyó. 403 `/problemas/suscripcion-inactiva` (RN-12)."
    ),
    responses=problem_openapi_responses(401, 403, 404, 409, 422),
)
async def delete_supplier(
    supplier_id: UUID,
    user: CurrentUser,
    services: Services,
    lock_version: Annotated[int, Query(ge=0, description="El `lock_version` que se leyó.")],
) -> None:
    _bind("delete_supplier")
    try:
        await services.delete_supplier.execute(
            user.tenant_id, SupplierId(supplier_id), lock_version=lock_version
        )
    except SupplierNotFoundError as exc:
        raise _no_such_supplier() from exc


def _no_such_supplier() -> HTTPException:
    """El proveedor es el recurso de la ruta: 404. Como dato de otro cuerpo, el error da 422."""
    return HTTPException(status.HTTP_404_NOT_FOUND)
