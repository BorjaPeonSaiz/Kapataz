"""Construcción de la aplicación FastAPI a partir de casos de uso ya compuestos."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, FastAPI, Request
from fastapi.openapi.utils import get_openapi

from kapataz.api.cookies import AuthCookies
from kapataz.api.csrf import SAFE_METHODS, CsrfTokens
from kapataz.api.dependencies import authenticate_request
from kapataz.api.errors import (
    ApprovalBlockedProblem,
    AssistantUnavailableProblem,
    FieldError,
    Problem,
    VoiceDailyLimitProblem,
    install_error_handlers,
    problem_openapi_responses,
)
from kapataz.api.invoice_errors import (
    CorrectionNotAvailableProblem,
    InvoiceSubstitutedProblem,
    IssueSummaryOutdatedProblem,
    MissingIssueDataProblem,
    PaymentExceedsPendingProblem,
    PhaseNotAvailableProblem,
    RefundExceedsOverpaidProblem,
    install_invoice_error_handlers,
)
from kapataz.api.middleware import (
    BodySizeLimitMiddleware,
    ChatLimitsMiddleware,
    CsrfMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
    UploadSlotsMiddleware,
)
from kapataz.api.platform_gate import (
    PlatformCookies,
    PlatformCsrf,
    PlatformGateMiddleware,
)
from kapataz.api.rate_limit import UserRateLimit
from kapataz.api.routers import (
    account_security,
    auth,
    catalog_items,
    chat,
    conversations,
    customers,
    documents,
    health,
    invoices,
    pending_actions,
    platform,
    prices,
    professional,
    purchases,
    quotes,
    transcriptions,
    usage,
)
from kapataz.api.schemas.chat import ChatErrorOut, ChatSourcesOut, ChatStepOut, ChatUsageOut
from kapataz.api.schemas.documents import DocumentProgressOut
from kapataz.api.schemas.quotes import MissingSendDataProblem
from kapataz.api.spa import DEFAULT_STATIC_DIR, install_spa
from kapataz.application.services import AppServices
from kapataz.application.use_cases.demo_space import MAX_DEMO_LOADS_PER_MINUTE
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.assistant.pending_action import MAX_DECISIONS_PER_MINUTE
from kapataz.domain.speech.errors import AudioTooLargeError
from kapataz.domain.speech.wav import MAX_AUDIO_BYTES
from kapataz.infrastructure.settings import Settings

API_TITLE = "Kapataz API"
DOCS_URL = "/docs"
OPENAPI_URL = "/openapi.json"
_DOCS_PATHS = frozenset({DOCS_URL, f"{DOCS_URL}/oauth2-redirect", "/redoc", OPENAPI_URL})
# Cuerpo máximo de una petición a /api; la subida de PDF tiene el suyo.
DEFAULT_BODY_LIMIT_BYTES = 1024 * 1024


async def _nothing() -> None:
    return None


# En el orden de la documentación de la API.
_ROUTERS: Final = (
    health,
    auth,
    account_security,
    usage,
    chat,
    conversations,
    documents,
    pending_actions,
    quotes,
    catalog_items,
    customers,
    prices,
    purchases,
    professional,
    invoices,
    transcriptions,
)
PLATFORM_API_TITLE = "Kapataz · Superadministración"


def create_app(
    settings: Settings,
    services: AppServices,
    *,
    on_shutdown: Callable[[], Awaitable[None]] = _nothing,
    static_dir: Path = DEFAULT_STATIC_DIR,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await on_shutdown()

    # En producción no se publica la documentación interactiva ni el esquema.
    docs_enabled = not settings.is_production
    app = FastAPI(
        title=API_TITLE,
        version=version("kapataz"),
        docs_url=DOCS_URL if docs_enabled else None,
        redoc_url=None,
        openapi_url=OPENAPI_URL if docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.services = services
    app.state.csrf_tokens = CsrfTokens(settings.secret_key.get_secret_value())
    app.state.auth_cookies = AuthCookies(secure=settings.cookie_secure)
    app.state.platform_cookies = PlatformCookies(secure=settings.cookie_secure)
    platform_csrf = PlatformCsrf(app.state.csrf_tokens, app.state.platform_cookies)

    install_error_handlers(app)
    install_invoice_error_handlers(app)

    api = APIRouter(prefix="/api")
    for module in _ROUTERS:
        api.include_router(module.router)
    app.include_router(api)
    # Fuera del contrato de la app: el suyo es ``platform_openapi`` (K8, ADR-031).
    app.include_router(platform.router, prefix="/api", include_in_schema=False)

    install_spa(app, static_dir, reserved_paths=frozenset(p.lstrip("/") for p in _DOCS_PATHS))

    async def authenticate(request: Request) -> AuthenticatedUser:
        return await authenticate_request(request, services)

    # Confirmar y descartar propuestas, por usuario (P10, ``DecidingUser``).
    app.state.decision_limit = UserRateLimit(MAX_DECISIONS_PER_MINUTE)
    # Subidas de audio, por usuario (D7, ``VoiceUser``).
    app.state.voice_limit = UserRateLimit(transcriptions.MAX_TRANSCRIPTIONS_PER_MINUTE)

    # Cargas de los datos de ejemplo, por usuario (``DemoLoadingUser``).
    app.state.demo_load_limit = UserRateLimit(MAX_DEMO_LOADS_PER_MINUTE)

    # El último que se añade es el más externo:
    # cabeceras > contexto > CSRF > tamaño > puerta de la plataforma > huecos de las
    # subidas > límites del chat.
    app.add_middleware(
        ChatLimitsMiddleware,
        path=chat.CHAT_PATH,
        per_account=chat.MAX_CONCURRENT_CHATS_PER_ACCOUNT,
        rate=chat.MAX_CHATS_PER_WINDOW,
        window_seconds=chat.CHAT_RATE_WINDOW_SECONDS,
        busy_retry_seconds=chat.CHAT_BUSY_RETRY_SECONDS,
        authenticate=authenticate,
    )
    app.add_middleware(
        UploadSlotsMiddleware,
        path=documents.UPLOAD_PATH,
        extra_paths=(documents.PHOTOS_UPLOAD_PATH,),
        total=documents.MAX_CONCURRENT_UPLOADS,
        per_account=documents.MAX_CONCURRENT_UPLOADS_PER_ACCOUNT,
        wait_seconds=documents.UPLOAD_SLOT_WAIT_SECONDS,
        authenticate=authenticate,
    )
    app.add_middleware(
        UploadSlotsMiddleware,
        path=transcriptions.TRANSCRIPTIONS_PATH,
        total=transcriptions.MAX_CONCURRENT_AUDIO_UPLOADS,
        per_account=transcriptions.MAX_CONCURRENT_AUDIO_UPLOADS_PER_ACCOUNT,
        wait_seconds=transcriptions.AUDIO_UPLOAD_SLOT_WAIT_SECONDS,
        authenticate=authenticate,
    )
    app.add_middleware(
        PlatformGateMiddleware,
        cookies=app.state.platform_cookies,
        csrf=platform_csrf,
        authenticate=services.platform.authenticate_session.execute,
    )
    app.add_middleware(
        BodySizeLimitMiddleware,
        default_limit=DEFAULT_BODY_LIMIT_BYTES,
        limits={
            documents.UPLOAD_PATH: documents.MAX_UPLOAD_BODY_BYTES,
            documents.PHOTOS_UPLOAD_PATH: documents.MAX_PHOTOS_BODY_BYTES,
            transcriptions.TRANSCRIPTIONS_PATH: MAX_AUDIO_BYTES,
        },
        problems={transcriptions.TRANSCRIPTIONS_PATH: AudioTooLargeError.slug},
    )
    app.add_middleware(
        CsrfMiddleware,
        tokens=app.state.csrf_tokens,
        cookies=app.state.auth_cookies,
        also_valid=platform_csrf.matches,
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        SecurityHeadersMiddleware, docs_paths=_DOCS_PATHS if docs_enabled else frozenset()
    )

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
            schemas = schema.setdefault("components", {}).setdefault("schemas", {})
            schemas["FieldError"] = FieldError.model_json_schema()
            # Datos del evento `document` del SSE de la ingesta: no es la
            # respuesta de ninguna ruta, pero el frontend lo tipa.
            schemas["DocumentProgressOut"] = DocumentProgressOut.model_json_schema()
            # Datos de los eventos del chat (`sources`, `step`, `usage`, `error`).
            for model in (
                Problem,
                ApprovalBlockedProblem,
                MissingSendDataProblem,
                MissingIssueDataProblem,
                IssueSummaryOutdatedProblem,
                PhaseNotAvailableProblem,
                PaymentExceedsPendingProblem,
                RefundExceedsOverpaidProblem,
                InvoiceSubstitutedProblem,
                CorrectionNotAvailableProblem,
                VoiceDailyLimitProblem,
                AssistantUnavailableProblem,
                ChatSourcesOut,
                ChatStepOut,
                ChatUsageOut,
                ChatErrorOut,
            ):
                problem = model.model_json_schema(ref_template="#/components/schemas/{model}")
                for name, nested in problem.pop("$defs", {}).items():
                    schemas.setdefault(name, nested)
                schemas[model.__name__] = problem
            _mark_binary_uploads(schemas)
            _document_unreadable_bodies(schema)
            _document_changed_space(schema)
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = custom_openapi  # type: ignore[method-assign]
    return app


def platform_openapi() -> dict[str, Any]:
    """El contrato de la zona de superadministración, aparte del de la app (K8, ADR-031)."""
    zone = APIRouter(prefix="/api")
    zone.include_router(platform.router)
    schema = get_openapi(title=PLATFORM_API_TITLE, version=version("kapataz"), routes=zone.routes)
    schemas = schema.setdefault("components", {}).setdefault("schemas", {})
    for model in (FieldError, Problem):
        problem = model.model_json_schema(ref_template="#/components/schemas/{model}")
        problem.pop("$defs", None)
        schemas[model.__name__] = problem
    _document_unreadable_bodies(schema)
    return schema


def _document_unreadable_bodies(schema: dict[str, Any]) -> None:
    """Toda operación con cuerpo publica el 400 de un cuerpo que no se puede leer.

    FastAPI responde 400 (``/problemas/peticion-no-valida``) si el JSON no es
    UTF-8 o el multipart está mal formado, antes de validar nada; los datos que
    se leen pero no son válidos siguen siendo 422. Lo encontró schemathesis
    (tests/contract/test_openapi_schemathesis.py).
    """
    [(status, unreadable)] = problem_openapi_responses(400).items()
    for operations in schema.get("paths", {}).values():
        for operation in operations.values():
            responses = operation.setdefault("responses", {})
            if "requestBody" in operation and str(status) not in responses:
                responses[str(status)] = unreadable
                operation["responses"] = dict(sorted(responses.items()))


def _document_changed_space(schema: dict[str, Any]) -> None:
    """Toda escritura con sesión publica el 409 ``/problemas/espacio-cambiado``.

    Lo comprueba ``authenticate_request``, no cada ruta. Las de la cuenta
    (entrar, salir, cambiar de espacio) no lo comparan.
    """
    [(status, changed)] = problem_openapi_responses(409).items()
    for path, operations in schema.get("paths", {}).items():
        if path.startswith("/api/auth/"):
            continue
        for method, operation in operations.items():
            if method.upper() not in SAFE_METHODS:
                responses = operation.setdefault("responses", {})
                responses.setdefault(str(status), changed)
                operation["responses"] = dict(sorted(responses.items()))


def _mark_binary_uploads(node: object) -> None:
    """Añade ``format: binary`` a los ficheros subidos (``UploadFile``).

    Pydantic los publica con ``contentMediaType`` (OpenAPI 3.1), y los
    generadores de clientes (openapi-typescript) solo los tipan como fichero
    con ``format: binary``. Los dos se pueden publicar a la vez.
    """
    if isinstance(node, dict):
        if node.get("type") == "string" and "contentMediaType" in node:
            node.setdefault("format", "binary")
        for value in node.values():
            _mark_binary_uploads(value)
    elif isinstance(node, list):
        for value in node:
            _mark_binary_uploads(value)
