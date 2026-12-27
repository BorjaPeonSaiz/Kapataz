"""GET /api/usage: el uso de IA del mes, para Ajustes (RF-UC-01, ADR-028, ``docs/11`` §4)."""

from fastapi import APIRouter

from kapataz.api.dependencies import CurrentUser, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.schemas.usage import UsageOut

router = APIRouter(tags=["cuentas"])


@router.get(
    "/usage",
    response_model=UsageOut,
    summary="Uso de IA de la cuenta en el mes",
    description=(
        "Lo consumido por la cuenta y su demostración, que comparten el límite. No incluye las "
        "peticiones en curso ni dice nada del tope de la plataforma."
    ),
    responses=problem_openapi_responses(401),
)
async def usage(user: CurrentUser, services: Services) -> UsageOut:
    status = await services.monthly_usage.status(user.tenant_id)
    return UsageOut(
        percent_used=status.percent_used,
        near_limit=status.near_limit,
        limit_reached=status.limit_reached,
        period_end=status.period_end,
        used_tokens=status.used_tokens,
        limit_tokens=status.limit_tokens,
    )
