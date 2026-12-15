"""/api/customers: buscar y dar de alta clientes desde el formulario (§5.1 de ``docs/07``).

Mínimo para el Bloque 7: el buscador por nombre y el alta. La respuesta del
buscador no lleva el NIF ni el domicilio, solo si los tiene (para avisar
antes de facturar, RN-F-06).
"""

from typing import Annotated

import structlog
from fastapi import APIRouter, Query, status

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.document_mapping import customer_out
from kapataz.api.schemas.documents import CustomerOut
from kapataz.api.schemas.quote_mapping import customer_summary_out
from kapataz.api.schemas.quotes import CustomerIn, CustomerListOut
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.customers.tax_id import TaxId

router = APIRouter(prefix="/customers", tags=["clientes"])


def _bind(use_case: str) -> None:
    structlog.contextvars.bind_contextvars(use_case=use_case)


@router.get(
    "",
    response_model=CustomerListOut,
    summary="Busca clientes por nombre, sin acentos ni mayúsculas",
    description="Sin `q`, los primeros por orden alfabético. Como mucho 20.",
    responses=problem_openapi_responses(401, 422),
)
async def search_customers(
    user: CurrentUser,
    services: Services,
    q: Annotated[str | None, Query(max_length=MAX_PARTY_NAME_LENGTH)] = None,
) -> CustomerListOut:
    _bind("search_customers")
    found = await services.search_customers.execute(user.tenant_id, q)
    return CustomerListOut(items=[customer_summary_out(customer) for customer in found])


@router.post(
    "",
    response_model=CustomerOut,
    status_code=status.HTTP_201_CREATED,
    summary="Da de alta un cliente",
    description=(
        "Nombre obligatorio; NIF y domicilio, si se saben. 422 `/problemas/cliente-no-valido` "
        "o `/problemas/nif-no-valido`. 409 `/problemas/cliente-con-nif-repetido`. 403 "
        "`/problemas/suscripcion-inactiva` sin suscripción activa (RN-12)."
    ),
    responses=problem_openapi_responses(401, 403, 409, 422),
)
async def create_customer(body: CustomerIn, user: CurrentUser, services: Services) -> CustomerOut:
    _bind("create_customer")
    customer = await services.create_customer.execute(
        user.tenant_id,
        name=body.name,
        tax_id=None if body.tax_id is None else TaxId(body.tax_id),
        address=body.address,
    )
    return customer_out(customer)
