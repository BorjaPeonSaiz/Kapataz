"""Middlewares ASGI puros: contexto de petición, cabeceras de seguridad y CSRF.

Son ASGI puros (no ``BaseHTTPMiddleware``) para no interferir con el streaming
SSE del chat y del progreso de la ingesta. También el límite del cuerpo de las
peticiones, los huecos de la subida de documentos y los límites del chat.
"""

import asyncio
import json
import math
import re
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Mapping

import structlog
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kapataz.api.cookies import AuthCookies
from kapataz.api.csrf import CSRF_HEADER, SAFE_METHODS, CsrfTokens
from kapataz.api.errors import (
    BODY_TOO_LARGE,
    CSRF_INVALID,
    INTERNAL_ERROR,
    PROBLEM_MEDIA_TYPE,
    TOO_MANY_REQUESTS,
    domain_problem,
    domain_title,
    problem_body,
)
from kapataz.domain.accounts.errors import NotAuthenticatedError, SpaceChangedError
from kapataz.domain.accounts.model import AuthenticatedUser, TenantId
from kapataz.infrastructure.logging.exception_summary import exception_summary

_log = structlog.get_logger("kapataz.http")

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

# CSP para una SPA del mismo origen, sin 'unsafe-inline' ni 'unsafe-eval'.
# Al cambiarla, o al cambiar SECURITY_HEADERS, cambia también la marca de frontend/index.html
# (ADR-027; lo comprueba test_cabeceras_en_la_app_guardada.py).
CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data: blob:",
        "font-src 'self'",
        "connect-src 'self'",
        "media-src 'self' blob:",
        "worker-src 'self'",
        "manifest-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)

# Swagger UI (solo con APP_ENV=local) carga su JS de un CDN con script en línea.
DOCS_CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net",
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net",
        "img-src 'self' data: https://fastapi.tiangolo.com",
        "connect-src 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
    )
)

PERMISSIONS_POLICY = ", ".join(
    (
        "microphone=(self)",
        "camera=()",
        "geolocation=()",
        "payment=()",
        "usb=()",
        "serial=()",
        "bluetooth=()",
        "interest-cohort=()",
    )
)

SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("Strict-Transport-Security", "max-age=31536000; includeSubDomains"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
    ("Permissions-Policy", PERMISSIONS_POLICY),
    ("X-Frame-Options", "DENY"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
)


class SecurityHeadersMiddleware:
    """Pone HSTS y las cabeceras de seguridad en toda respuesta (ADR-014, RNF-12).

    No se delega en el proxy: así no dependen de su configuración.
    """

    def __init__(self, app: ASGIApp, *, docs_paths: Iterable[str] = ()) -> None:
        self.app = app
        self._docs_paths = frozenset(docs_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        csp = DOCS_CONTENT_SECURITY_POLICY if path in self._docs_paths else CONTENT_SECURITY_POLICY
        is_api = path == "/api" or path.startswith("/api/")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS:
                    headers[name] = value
                headers["Content-Security-Policy"] = csp
                # Las respuestas de la API llevan datos de la cuenta: nunca a caché.
                if is_api and "cache-control" not in headers:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_with_headers)


class RequestContextMiddleware:
    """``request_id``, log de acceso sin query ni datos personales y error 500 en problem+json."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = Request(scope).headers.get(REQUEST_ID_HEADER, "")
        request_id = incoming if _VALID_REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        started = time.perf_counter()
        status_code = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as error:  # noqa: BLE001 - se registra y se responde 500
            # El tipo y los marcos, sin el mensaje de la excepción: puede llevar
            # datos de la petición (un ValidationError cita el valor; S6-05).
            _log.error("peticion_fallida", **exception_summary(error))
            if not response_started:
                slug, title = INTERNAL_ERROR
                await _send_problem(send_with_id, 500, slug, title)
        finally:
            _log.info(
                "peticion",
                method=scope["method"],
                # Solo la ruta: la query puede llevar un token de verificación.
                path=scope["path"],
                status=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )


class CsrfMiddleware:
    """Doble envío: toda mutación bajo /api exige ``X-CSRF-Token`` igual a la cookie.

    El token va firmado con ``SECRET_KEY`` y ligado a la cookie de sesión que
    llega (F-07): alguien que pueda fijar cookies en el dominio no puede
    inventarse uno válido ni colar el de su propia sesión.

    ``also_valid`` es el de la zona de superadministración, ligado a su sesión. Sin
    él se responde lo mismo en todo ``/api``, exista la ruta o no (K8).
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        tokens: CsrfTokens,
        cookies: AuthCookies,
        also_valid: Callable[[Request], bool] = lambda _request: False,
    ) -> None:
        self.app = app
        self._also_valid = also_valid
        self._tokens = tokens
        self._cookies = cookies

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["method"] not in SAFE_METHODS
            and scope["path"].startswith("/api/")
        ):
            request = Request(scope)
            cookie = self._cookies.csrf_token(request.cookies)
            header = request.headers.get(CSRF_HEADER)
            session = self._cookies.session_token(request.cookies)
            if not self._tokens.matches(cookie, header, session) and not self._also_valid(request):
                slug, title = CSRF_INVALID
                await _send_problem(send, 403, slug, title)
                return
        await self.app(scope, receive, send)


class BodySizeLimitMiddleware:
    """Corta el cuerpo de una petición a /api que pase de su límite, sin leerlo entero.

    Con ``Content-Length`` declarado y mayor que el límite, responde 413 sin
    leer nada. Sin él, o si miente, cuenta lo que llega y corta en cuanto lo
    pasa: el ``HTTPException`` sale de la lectura del cuerpo y FastAPI lo deja
    pasar tal cual hasta el manejador de errores (problem+json).
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        default_limit: int,
        limits: Mapping[str, int] | None = None,
        problems: Mapping[str, str] | None = None,
    ) -> None:
        self.app = app
        self._default = default_limit
        self._limits = dict(limits or {})
        # Ruta -> slug de su 413 propio (``audio-demasiado-grande``); sin él, el genérico.
        self._problems = dict(problems or {})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        limit = self._limits.get(scope["path"], self._default)
        problem = self._problems.get(scope["path"])
        declared = Request(scope).headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > limit):
            slug, title = BODY_TOO_LARGE if problem is None else (problem, domain_title(problem))
            await _send_problem(send, 413, slug, title)
            return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # El manejador de errores pone el tipo propio que va en ``detail``.
                    raise HTTPException(status_code=413, detail=problem)
            return message

        await self.app(scope, limited_receive, send)


Authenticate = Callable[[Request], Awaitable[AuthenticatedUser]]


class UploadSlotsMiddleware:
    """Huecos de una subida: quién lee el cuerpo y cuántas a la vez.

    Solo para ``POST`` a ``path`` y a ``extra_paths``, que comparten los mismos
    huecos: la de documentos (S4-13) con la de fotos (ADR-010, Bloque 9b), y
    la de audio (S9-07) con los suyos. En la de documentos, el parser multipart
    lee el cuerpo entero al disco temporal antes de que FastAPI resuelva
    ``CurrentUser``; en la de audio, el cuerpo se lee a memoria. Aquí, antes
    de leer nada:

    1. Sesión válida, con ``authenticate`` (lo mismo que ``CurrentUser``). Sin
       ella, 401 y el cuerpo sin leer: sin cuenta no se ocupa hueco (S4-13). El
       CSRF ya lo ha comprobado ``CsrfMiddleware``, que va por fuera. La ruta
       la vuelve a validar con el cuerpo leído, antes de importar (S4-19).
    2. Como mucho ``per_account`` subidas de la misma cuenta, entre las que
       leen y las que esperan. La que pasa de ahí, 429 al momento: una cuenta
       no puede ocupar todos los huecos (S4-13).
    3. Como mucho ``total`` subidas leyendo el cuerpo a la vez. Las demás
       esperan su turno sin leer nada; si no lo tienen en ``wait_seconds``,
       429 con ``Retry-After`` (S4-01).

    Los huecos se liberan al terminar la petición, también si falla o se
    corta. Así lo que ocupan las subidas (el disco temporal que llena el
    parser, o la memoria del audio) tiene un máximo fijo, ``total`` × límite
    del cuerpo, que no depende de lo que mande el cliente (ADR-010, T-42,
    T-54). Los máximos son por proceso: uvicorn corre con un
    solo proceso (Dockerfile).
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        path: str,
        total: int,
        per_account: int,
        wait_seconds: float,
        authenticate: Authenticate,
        extra_paths: Iterable[str] = (),
    ) -> None:
        self.app = app
        self._paths = frozenset({path, *extra_paths})
        self._slots = asyncio.Semaphore(total)
        self._per_account = per_account
        self._by_account: dict[TenantId, int] = {}
        self._wait_seconds = wait_seconds
        self._authenticate = authenticate

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] not in self._paths:
            await self.app(scope, receive, send)
            return
        try:
            user = await self._authenticate(Request(scope))
        except (NotAuthenticatedError, SpaceChangedError) as exc:
            status, slug, title = domain_problem(exc)
            await _send_problem(send, status, slug, title)
            return
        # La demostración gasta los límites de la cuenta que paga (docs/08 §6.2).
        account = user.paying_tenant_id
        if self._by_account.get(account, 0) >= self._per_account:
            _log.warning("subidas_de_la_cuenta_al_maximo", path=scope["path"])
            await self._too_many(send)
            return
        self._by_account[account] = self._by_account.get(account, 0) + 1
        try:
            try:
                await asyncio.wait_for(self._slots.acquire(), timeout=self._wait_seconds)
            except TimeoutError:
                _log.warning("subidas_simultaneas_al_maximo", path=scope["path"])
                await self._too_many(send)
                return
            try:
                await self.app(scope, receive, send)
            finally:
                self._slots.release()
        finally:
            left = self._by_account[account] - 1
            if left:
                self._by_account[account] = left
            else:
                del self._by_account[account]

    async def _too_many(self, send: Send) -> None:
        slug, title = TOO_MANY_REQUESTS
        retry_after = str(max(1, math.ceil(self._wait_seconds))).encode("ascii")
        await _send_problem(send, 429, slug, title, headers=[(b"retry-after", retry_after)])


class ChatLimitsMiddleware:
    """Límites del chat por cuenta: turnos a la vez y ritmo (S6-04, RNF-16).

    Solo para ``POST`` a ``path``. Un turno ocupa CPU (seudonimización con
    spaCy) y una conexión mientras dura el flujo; sin límites, una cuenta
    podría dejar sin chat a las demás. Antes de leer el cuerpo:

    1. Sesión válida, con ``authenticate`` (lo mismo que ``CurrentUser``). Sin
       ella, 401: sin cuenta no hay nada que contar. El CSRF ya lo ha
       comprobado ``CsrfMiddleware``, que va por fuera.
    2. Como mucho ``per_account`` turnos de la misma cuenta en curso: el
       siguiente, 429 al momento, con ``Retry-After: busy_retry_seconds``.
       El turno ocupa su hueco hasta que se cierra el flujo, también si el
       cliente se va.
    3. Como mucho ``rate`` turnos empezados por cuenta en ``window_seconds``
       (ventana deslizante): el siguiente, 429 con ``Retry-After`` hasta que
       salga de la ventana el más antiguo. Cuenta todo turno admitido aquí,
       aunque después falle: un bucle de peticiones que fallan también gasta.

    La respuesta es ``/problemas/demasiadas-peticiones``, la misma que la de
    las subidas. Los contadores son del proceso (uvicorn corre con uno solo,
    Dockerfile) y no guardan nada de la petición: la cuenta y unas horas.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        path: str,
        per_account: int,
        rate: int,
        window_seconds: float,
        busy_retry_seconds: int,
        authenticate: Authenticate,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if min(per_account, rate, busy_retry_seconds) < 1 or window_seconds <= 0:
            msg = "Los límites del chat son positivos."
            raise ValueError(msg)
        self.app = app
        self._path = path
        self._per_account = per_account
        self._rate = rate
        self._window = window_seconds
        self._busy_retry = busy_retry_seconds
        self._authenticate = authenticate
        self._monotonic = monotonic
        self._in_flight: dict[TenantId, int] = {}
        self._started: dict[TenantId, deque[float]] = {}
        self._last_sweep = monotonic()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != self._path:
            await self.app(scope, receive, send)
            return
        try:
            user = await self._authenticate(Request(scope))
        except (NotAuthenticatedError, SpaceChangedError) as exc:
            status, slug, title = domain_problem(exc)
            await _send_problem(send, status, slug, title)
            return
        # La demostración gasta los límites de la cuenta que paga (docs/08 §6.2).
        account = user.paying_tenant_id
        if self._in_flight.get(account, 0) >= self._per_account:
            _log.warning("chat_de_la_cuenta_en_curso")
            await _too_many(send, self._busy_retry)
            return
        now = self._monotonic()
        self._sweep(now)
        started = self._started.setdefault(account, deque())
        while started and started[0] <= now - self._window:
            started.popleft()
        if len(started) >= self._rate:
            _log.warning("chat_de_la_cuenta_al_ritmo_maximo")
            await _too_many(send, math.ceil(started[0] + self._window - now))
            return
        started.append(now)
        self._in_flight[account] = self._in_flight.get(account, 0) + 1
        try:
            await self.app(scope, receive, send)
        finally:
            left = self._in_flight[account] - 1
            if left:
                self._in_flight[account] = left
            else:
                del self._in_flight[account]

    def _sweep(self, now: float) -> None:
        """Una vez por ventana, olvida las cuentas sin turnos recientes: memoria acotada."""
        if now - self._last_sweep < self._window:
            return
        self._last_sweep = now
        for account in [a for a, times in self._started.items() if times[-1] <= now - self._window]:
            del self._started[account]


async def _too_many(send: Send, retry_after: int) -> None:
    slug, title = TOO_MANY_REQUESTS
    header = str(max(1, retry_after)).encode("ascii")
    await _send_problem(send, 429, slug, title, headers=[(b"retry-after", header)])


async def _send_problem(
    send: Send,
    status: int,
    slug: str,
    title: str,
    *,
    headers: Iterable[tuple[bytes, bytes]] = (),
) -> None:
    body = json.dumps(problem_body(status, slug, title), ensure_ascii=False).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", PROBLEM_MEDIA_TYPE.encode("ascii")),
                (b"content-length", str(len(body)).encode("ascii")),
                *headers,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
