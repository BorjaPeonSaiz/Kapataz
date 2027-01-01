"""/api/platform: la zona de superadministración (RF-SA-01 a RF-SA-08, ADR-031).

Se publica en un contrato aparte (``docs/api/openapi-plataforma.json``), para que
los tipos de la app de los clientes no la mencionen. Delante va
``PlatformGateMiddleware``: aquí solo llega quien tiene sesión de plataforma, salvo
al entrar.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from kapataz.api.dependencies import ClientIp, Csrf, Services
from kapataz.api.errors import problem_openapi_responses
from kapataz.api.platform_gate import PlatformCookies, admin_of
from kapataz.api.schemas.platform import (
    ActivateModelRequest,
    AllowedEmailsOut,
    AllowEmailRequest,
    ChangeAccountLimitRequest,
    ChangeSettingRequest,
    CreateCourtesyAccountRequest,
    CreatedOut,
    PlatformAccountsOut,
    PlatformChangesOut,
    PlatformLoginRequest,
    PlatformOverviewOut,
    PlatformSessionOut,
    PlatformSettingsOut,
    RevertModelRequest,
    cursor_in,
)
from kapataz.application.services import PlatformServices
from kapataz.application.use_cases.platform.access import AuthenticatedAdmin
from kapataz.domain.accounts.email_address import MAX_EMAIL_LENGTH
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import MonthlyTokenLimit
from kapataz.domain.platform.settings import PlatformSetting

router = APIRouter(prefix="/platform", tags=["superadministración"])


def _platform(services: Services) -> PlatformServices:
    return services.platform


def _cookies(request: Request) -> PlatformCookies:
    cookies: PlatformCookies = request.app.state.platform_cookies
    return cookies


Platform = Annotated[PlatformServices, Depends(_platform)]
ZoneCookies = Annotated[PlatformCookies, Depends(_cookies)]
Admin = Annotated[AuthenticatedAdmin, Depends(admin_of)]
Cursor = Annotated[
    str | None, Query(max_length=200, description="`next_cursor` de la página anterior.")
]

_CODE = "422 `/problemas/codigo-de-confirmacion-incorrecto` si el código no vale."


@router.post(
    "/session",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Entra en la zona",
    description=(
        "Email, contraseña y código, juntos. Lleva el CSRF de la app (`GET /api/auth/csrf`) y "
        "entrega el de la zona. Cualquier fallo, también el límite de intentos o un campo mal, "
        "es el 404 de una ruta que no existe."
    ),
    responses=problem_openapi_responses(403, 404),
)
async def enter(
    body: PlatformLoginRequest,
    services: Services,
    tokens: Csrf,
    cookies: ZoneCookies,
    ip: ClientIp,
) -> Response:
    issued = await services.platform.open_session.execute(
        body.email, body.password, body.code, ip=ip
    )
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    cookies.open(
        response,
        issued.token,
        tokens.issue(issued.token),
        lasts=issued.expires_at - services.clock.now(),
    )
    return response


@router.get(
    "/session",
    response_model=PlatformSessionOut,
    summary="Quién ha entrado",
    responses=problem_openapi_responses(404),
)
async def session(admin: Admin) -> PlatformSessionOut:
    return PlatformSessionOut.of(admin)


@router.delete(
    "/session",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Sale de la zona",
    responses=problem_openapi_responses(403, 404),
)
async def leave(admin: Admin, platform: Platform, cookies: ZoneCookies) -> Response:
    await platform.close_session.execute(admin)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    cookies.clear(response)
    return response


@router.get(
    "/overview",
    response_model=PlatformOverviewOut,
    summary="El gasto del mes y cuántas cuentas hay",
    responses=problem_openapi_responses(404),
)
async def overview(admin: Admin, platform: Platform) -> PlatformOverviewOut:
    return PlatformOverviewOut.of(await platform.view.overview(admin))


@router.get(
    "/settings",
    response_model=PlatformSettingsOut,
    summary="Los ajustes de la plataforma",
    responses=problem_openapi_responses(404),
)
async def settings(_admin: Admin, platform: Platform) -> PlatformSettingsOut:
    return PlatformSettingsOut.of(await platform.view.settings())


@router.put(
    "/settings/{setting}",
    response_model=PlatformSettingsOut,
    summary="Cambia un ajuste",
    description=(
        "Vale para todas las cuentas desde la petición siguiente, y queda registrado. Abrir el "
        "registro, cambiar el modelo, cambiar el soporte y subir un límite de IA piden el código. "
        f"{_CODE} Otros 422: `ajuste-de-plataforma-no-valido`, `modelo-no-permitido` y "
        "`pendientes-legales-sin-confirmar`."
    ),
    responses=problem_openapi_responses(403, 404, 422, 429),
)
async def change_setting(
    setting: PlatformSetting, body: ChangeSettingRequest, admin: Admin, platform: Platform
) -> PlatformSettingsOut:
    await platform.administer.change_setting(
        admin, setting, body.value, code=body.code, legal_closed=body.legal_closed
    )
    return PlatformSettingsOut.of(await platform.view.settings())


@router.post(
    "/models/activate",
    response_model=PlatformSettingsOut,
    summary="Permite un modelo, con sus precios, y lo usa",
    description=f"422 `/problemas/modelo-sin-revisar` sin `reviewed`. {_CODE}",
    responses=problem_openapi_responses(403, 404, 422, 429),
)
async def activate_model(
    body: ActivateModelRequest, admin: Admin, platform: Platform
) -> PlatformSettingsOut:
    await platform.administer.activate_model(
        admin, body.name, body.prices.to_domain(), reviewed=body.reviewed, code=body.code
    )
    return PlatformSettingsOut.of(await platform.view.settings())


@router.post(
    "/models/revert",
    response_model=PlatformSettingsOut,
    summary="Vuelve al modelo anterior",
    description=f"409 `/problemas/sin-modelo-anterior` si no lo hay. {_CODE}",
    responses=problem_openapi_responses(403, 404, 409, 422, 429),
)
async def revert_model(
    body: RevertModelRequest, admin: Admin, platform: Platform
) -> PlatformSettingsOut:
    await platform.administer.revert_model(admin, code=body.code)
    return PlatformSettingsOut.of(await platform.view.settings())


@router.get(
    "/accounts",
    response_model=PlatformAccountsOut,
    summary="Las cuentas y su gasto del mes",
    description=(
        "Metadatos y sumas, nunca datos de negocio (RF-SA-05). El gasto incluye el de su "
        "demostración. 422 `/problemas/cursor-no-valido`."
    ),
    responses=problem_openapi_responses(404, 422),
)
async def accounts(
    admin: Admin,
    platform: Platform,
    search: Annotated[
        str | None, Query(max_length=MAX_EMAIL_LENGTH, description="Parte del email.")
    ] = None,
    cursor: Cursor = None,
) -> PlatformAccountsOut:
    page = await platform.view.accounts(admin, search=search, after=cursor_in(cursor))
    return PlatformAccountsOut.of(page)


@router.post(
    "/accounts",
    status_code=status.HTTP_201_CREATED,
    response_model=CreatedOut,
    summary="Crea una cuenta de cortesía",
    description=(
        "Ya verificada, sin suscripción y sin pasar por el registro (RN-13). Devuelve el id de "
        f"su usuario. Pide el código. {_CODE} 409 `/problemas/email-ya-registrado`."
    ),
    responses=problem_openapi_responses(403, 404, 409, 422, 429),
)
async def create_courtesy_account(
    body: CreateCourtesyAccountRequest, admin: Admin, platform: Platform
) -> CreatedOut:
    return CreatedOut(
        id=await platform.administer.create_courtesy_account(
            admin, body.email, body.password, code=body.code
        )
    )


@router.put(
    "/accounts/{account_id}/ai-limit",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="El límite mensual de IA de una cuenta",
    description=(
        "Subirlo pide el código; bajarlo, no. Quitar un límite propio menor que el de la "
        f"plataforma también es subirlo. {_CODE} 404 `/problemas/no-existe-en-la-plataforma` si "
        "no es una cuenta que pague."
    ),
    responses=problem_openapi_responses(403, 404, 422, 429),
)
async def change_account_limit(
    account_id: UUID, body: ChangeAccountLimitRequest, admin: Admin, platform: Platform
) -> Response:
    limit = None if body.tokens is None else MonthlyTokenLimit(body.tokens)
    await platform.administer.change_account_limit(
        admin, TenantId(account_id), limit, code=body.code
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/allowed-emails",
    response_model=AllowedEmailsOut,
    summary="Quién puede registrarse con el registro cerrado",
    responses=problem_openapi_responses(404),
)
async def allowed_emails(_admin: Admin, platform: Platform) -> AllowedEmailsOut:
    return AllowedEmailsOut.of(await platform.view.allowed_emails())


@router.post(
    "/allowed-emails",
    status_code=status.HTTP_201_CREATED,
    response_model=CreatedOut,
    summary="Habilita un email",
    description="Si ya estaba, devuelve su id.",
    responses=problem_openapi_responses(403, 404, 422),
)
async def allow_email(body: AllowEmailRequest, admin: Admin, platform: Platform) -> CreatedOut:
    return CreatedOut(id=await platform.administer.allow_email(admin, body.email))


@router.delete(
    "/allowed-emails/{email_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Quita un email habilitado",
    responses=problem_openapi_responses(403, 404, 422),
)
async def disallow_email(email_id: UUID, admin: Admin, platform: Platform) -> Response:
    await platform.administer.disallow_email(admin, email_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/changes",
    response_model=PlatformChangesOut,
    summary="El registro de cambios",
    description="Del más reciente al más antiguo. 422 `/problemas/cursor-no-valido`.",
    responses=problem_openapi_responses(404, 422),
)
async def changes(admin: Admin, platform: Platform, cursor: Cursor = None) -> PlatformChangesOut:
    return PlatformChangesOut.of(await platform.view.changes(admin, after=cursor_in(cursor)))
