"""/api/professional: «Mis datos», los datos del emisor de las facturas (``docs/08`` §4)."""

import structlog
from fastapi import APIRouter

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.professional import (
    ProfessionalIn,
    ProfessionalOut,
    professional_data,
    professional_out,
)

router = APIRouter(prefix="/professional", tags=["mis datos"])


def _bind(use_case: str) -> None:
    structlog.contextvars.bind_contextvars(use_case=use_case)


@router.get(
    "",
    response_model=ProfessionalOut,
    summary="Los datos del profesional",
    description=(
        "Con qué no se puede cambiar, el número que tendría la próxima factura y si la serie "
        "choca con las facturas importadas de este año. Sin nada guardado, los valores por "
        "defecto y `name` a `null`."
    ),
    responses=problem_openapi_responses(401),
)
async def get_professional(user: CurrentUser, services: Services) -> ProfessionalOut:
    _bind("get_professional")
    return professional_out(await services.get_professional.execute(user.tenant_id))


@router.put(
    "",
    response_model=ProfessionalOut,
    summary="Guarda los datos del profesional",
    description=(
        "Lo que hace falta para emitir se exige al emitir (RN-F-06). 409 "
        "`/problemas/datos-modificados` si otro dispositivo guardó antes, "
        "`/problemas/nif-con-facturas-emitidas` o `/problemas/serie-no-disponible`. 422 con el "
        "problema del dato que no vale. 403 `/problemas/suscripcion-inactiva` (RN-12)."
    ),
    responses=problem_openapi_responses(401, 403, 409, 422),
)
async def save_professional(
    body: ProfessionalIn, user: CurrentUser, services: Services
) -> ProfessionalOut:
    _bind("save_professional")
    view = await services.save_professional.execute(
        user.tenant_id, professional_data(body), lock_version=body.lock_version
    )
    return professional_out(view)
