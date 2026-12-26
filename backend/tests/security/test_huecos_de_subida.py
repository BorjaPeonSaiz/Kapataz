"""Huecos de la subida de documentos: sesión antes de leer y máximo por cuenta (S4-01, S4-13).

El parser multipart lee el cuerpo entero al disco temporal antes de que FastAPI
resuelva ``CurrentUser``. ``UploadSlotsMiddleware`` decide antes de leer nada:
sin sesión, 401; una cuenta, como mucho ``per_account`` subidas a la vez; y en
total, como mucho ``total`` leyendo el cuerpo, con el resto esperando su turno.
Así nadie sin cuenta, ni una cuenta sola, deja a las demás sin subir (ADR-010,
T-42, T-54). Con el cuerpo ya leído, la ruta vuelve a validar la sesión antes
de importar: una sesión cerrada mientras la subida esperaba no importa nada
(S4-19).
"""

import asyncio
import json
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
import starlette.formparsers
from starlette.requests import Request

from kapataz.api.cookies import SESSION_COOKIE
from kapataz.api.middleware import BodySizeLimitMiddleware, UploadSlotsMiddleware
from kapataz.api.routers.documents import PHOTOS_UPLOAD_PATH, UPLOAD_PATH
from kapataz.domain.accounts.errors import NotAuthenticatedError
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId, TenantId, UserId
from tests.documents_api_support import log_in, pdf_bytes
from tests.support import harness

_ACCOUNT = b"x-cuenta"
_MODE = b"x-modo"


class _Sent:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def __call__(self, message: dict[str, Any]) -> None:
        self.messages.append(message)

    @property
    def status(self) -> int:
        return int(self.messages[0]["status"])


class _Body:
    """El cuerpo de la petición, contando cuántas veces se lee."""

    def __init__(self, *, chunk: bytes = b"", more: bool = False) -> None:
        self.reads = 0
        self._chunk = chunk
        self._more = more

    async def __call__(self) -> dict[str, Any]:
        self.reads += 1
        return {"type": "http.request", "body": self._chunk, "more_body": self._more}


class _App:
    """La app de detrás: lee el cuerpo y hace lo que diga la cabecera ``x-modo``.

    ``esperar`` se queda dentro hasta ``release``; ``fallar`` lanza; ``leer``
    lee hasta el final; sin cabecera, sale enseguida.
    """

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.now = 0
        self.peak = 0
        self.calls: list[str] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        headers = dict(scope["headers"])
        self.calls.append(headers.get(_ACCOUNT, b"").decode())
        # Solo cuentan las subidas: las demás peticiones no toman hueco.
        upload = scope["method"] == "POST" and scope["path"] in {UPLOAD_PATH, PHOTOS_UPLOAD_PATH}
        self.now += upload
        self.peak = max(self.peak, self.now)
        try:
            mode = headers.get(_MODE)
            if mode == b"leer":
                while (await receive()).get("more_body"):
                    pass
                return
            await receive()
            if mode == b"esperar":
                await self.release.wait()
            elif mode == b"fallar":
                raise RuntimeError("la app falla")
        finally:
            self.now -= upload


class _Authenticate:
    """La sesión de la petición por la cabecera ``x-cuenta``; sin ella, no hay sesión."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, request: Request) -> AuthenticatedUser:
        self.calls += 1
        account = request.headers.get("x-cuenta")
        if account is None:
            raise NotAuthenticatedError("Sin sesión.")
        return AuthenticatedUser(
            user_id=UserId(uuid4()),
            tenant_id=TenantId(uuid5(NAMESPACE_URL, account)),
            email=f"{account}@example.com",
            session_id=SessionId(uuid4()),
        )


def _scope(
    account: str | None = None,
    *,
    mode: str | None = None,
    method: str = "POST",
    path: str = UPLOAD_PATH,
) -> dict[str, Any]:
    headers = []
    if account is not None:
        headers.append((_ACCOUNT, account.encode()))
    if mode is not None:
        headers.append((_MODE, mode.encode()))
    return {"type": "http", "method": method, "path": path, "headers": headers}


def _middleware(
    app: _App, *, total: int, per_account: int, wait_seconds: float = 0.05
) -> tuple[UploadSlotsMiddleware, _Authenticate]:
    authenticate = _Authenticate()
    middleware = UploadSlotsMiddleware(
        app,
        path=UPLOAD_PATH,
        extra_paths=(PHOTOS_UPLOAD_PATH,),
        total=total,
        per_account=per_account,
        wait_seconds=wait_seconds,
        authenticate=authenticate,
    )
    return middleware, authenticate


async def _run(middleware: Any, scope: dict[str, Any], body: _Body | None = None) -> _Sent:
    sent = _Sent()
    await middleware(scope, body or _Body(), sent)
    return sent


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def _assert_429(sent: _Sent, retry_after: bytes = b"1") -> None:
    start, body = sent.messages
    assert start["status"] == 429
    assert (b"retry-after", retry_after) in start["headers"]
    assert b"/problemas/demasiadas-peticiones" in body["body"]


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
@pytest.mark.owasp("A07")
def test_sin_sesion_401_sin_leer_el_cuerpo_ni_ocupar_hueco():
    app = _App()
    middleware, _ = _middleware(app, total=1, per_account=1)

    async def scenario() -> tuple[_Sent, _Body, _Sent]:
        # El único hueco está ocupado: si la de sin sesión lo pidiera, esperaría.
        held = asyncio.create_task(_run(middleware, _scope("a", mode="esperar")))
        await _settle()
        body = _Body(chunk=b"x" * 10, more=True)
        anonymous = await asyncio.wait_for(_run(middleware, _scope(), body), 0.01)
        app.release.set()
        await held
        after = await asyncio.wait_for(_run(middleware, _scope("b")), 0.01)
        return anonymous, body, after

    anonymous, body, after = asyncio.run(scenario())

    start, problem = anonymous.messages
    assert start["status"] == 401
    assert b"/problemas/no-autenticado" in problem["body"]
    assert body.reads == 0
    assert app.calls == ["a", "b"]
    assert after.messages == []


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
@pytest.mark.owasp("A01")
def test_una_cuenta_no_pasa_de_su_maximo_y_otra_sigue_entrando():
    app = _App()
    middleware, _ = _middleware(app, total=4, per_account=2, wait_seconds=5)

    async def scenario() -> tuple[_Sent, _Body]:
        held = [
            asyncio.create_task(_run(middleware, _scope(account, mode="esperar")))
            for account in ("a", "a")
        ]
        await _settle()
        # Quedan dos huecos libres, pero la cuenta ya tiene los suyos: 429 sin
        # esperar los 5 s y sin leer el cuerpo.
        body = _Body()
        third = await asyncio.wait_for(_run(middleware, _scope("a", mode="esperar"), body), 0.01)
        held += [
            asyncio.create_task(_run(middleware, _scope(account, mode="esperar")))
            for account in ("b", "b")
        ]
        await _settle()
        assert app.now == 4
        app.release.set()
        await asyncio.gather(*held)
        return third, body

    third, body = asyncio.run(scenario())

    _assert_429(third, retry_after=b"5")
    assert body.reads == 0
    assert sorted(app.calls) == ["a", "a", "b", "b"]
    assert app.peak == 4


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
def test_por_encima_del_maximo_global_se_espera_turno_y_si_no_llega_429():
    app = _App()
    middleware, authenticate = _middleware(app, total=2, per_account=2)

    async def scenario() -> _Sent:
        held = [
            asyncio.create_task(_run(middleware, _scope(account, mode="esperar")))
            for account in ("a", "b")
        ]
        await _settle()
        rejected = await _run(middleware, _scope("c"))
        # Ni el listado (GET en la misma ruta) ni otra ruta comparten los
        # huecos ni piden sesión aquí: entran sin esperar.
        before = authenticate.calls
        await asyncio.wait_for(_run(middleware, _scope(method="GET")), 0.01)
        await asyncio.wait_for(_run(middleware, _scope(path="/api/chat")), 0.01)
        assert authenticate.calls == before
        # La que espera entra en cuanto se libera un hueco.
        waiting = asyncio.create_task(_run(middleware, _scope("d")))
        await asyncio.sleep(0.01)
        app.release.set()
        await asyncio.gather(*held, waiting)
        return rejected

    rejected = asyncio.run(scenario())

    _assert_429(rejected)
    assert app.peak == 2
    assert sorted(app.calls) == ["", "", "a", "b", "d"]


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
def test_los_huecos_se_liberan_en_todos_los_caminos():
    """Con un hueco en total y uno por cuenta, tras cada camino la cuenta vuelve a entrar."""
    app = _App()
    slots, _ = _middleware(app, total=1, per_account=1, wait_seconds=0.02)
    # Con el límite del cuerpo por fuera, como en la app.
    middleware = BodySizeLimitMiddleware(slots, default_limit=100)
    entered: list[str] = []

    async def enters_at_once(path: str) -> None:
        sent = await asyncio.wait_for(_run(middleware, _scope("a")), 0.01)
        assert sent.messages == [], path
        entered.append(path)

    async def scenario() -> None:
        # Termina bien.
        await _run(middleware, _scope("a"))
        await enters_at_once("bien")
        # La app falla.
        with pytest.raises(RuntimeError):
            await _run(middleware, _scope("a", mode="fallar"))
        await enters_at_once("fallo")
        # El cuerpo pasa del límite mientras se lee: 413 desde la lectura.
        with pytest.raises(Exception, match="413"):
            await _run(middleware, _scope("a", mode="leer"), _Body(chunk=b"x" * 60, more=True))
        await enters_at_once("413")
        # El cliente se va mientras está dentro.
        inside = asyncio.create_task(_run(middleware, _scope("a", mode="esperar")))
        await _settle()
        inside.cancel()
        with pytest.raises(asyncio.CancelledError):
            await inside
        await enters_at_once("cortada dentro")
        # Otra cuenta tiene el hueco: la de la cuenta espera y se cansa (429)...
        other = asyncio.create_task(_run(middleware, _scope("b", mode="esperar")))
        await _settle()
        _assert_429(await _run(middleware, _scope("a")))
        # ... o el cliente se va mientras espera.
        waiting = asyncio.create_task(_run(middleware, _scope("a")))
        await _settle()
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        # Mientras, una segunda de la misma cuenta pasa de su máximo: 429.
        first = asyncio.create_task(_run(middleware, _scope("a")))
        await _settle()
        _assert_429(await _run(middleware, _scope("a")))
        app.release.set()
        await asyncio.gather(other, first)
        app.release.clear()
        await enters_at_once("tras esperar")

    asyncio.run(scenario())

    assert entered == ["bien", "fallo", "413", "cortada dentro", "tras esperar"]
    assert slots._by_account == {}


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("A07")
def test_subir_sin_sesion_responde_401_sin_leer_el_multipart(monkeypatch):
    def unread(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("el cuerpo de una subida sin sesión no se lee")

    monkeypatch.setattr(starlette.formparsers.MultiPartParser, "parse", unread)
    with harness() as h:
        without = h.upload(("Factura.pdf", pdf_bytes()))
        h.client.cookies.set(SESSION_COOKIE, "inventada")
        # El token CSRF va ligado a la cookie de sesión (F-07): con otra cookie
        # hace falta otro token para llegar hasta la comprobación de la sesión.
        h.client.cookies.delete(h.cookies.csrf_name)
        invented = h.upload(("Factura.pdf", pdf_bytes()))

    for response in (without, invented):
        assert response.status_code == 401, response.text
        assert response.json()["type"] == "/problemas/no-autenticado"
        assert response.headers["content-type"].startswith("application/problem+json")


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("A07")
def test_la_subida_valida_la_sesion_antes_de_esperar_y_otra_vez_antes_de_importar(
    monkeypatch,
):
    with harness() as h:
        log_in(h, "huecos@example.com")
        use_case = h.app.state.services.authenticate_session
        real = use_case.execute
        calls: list[object] = []

        async def counted(token: str | None) -> AuthenticatedUser:
            calls.append(token)
            return await real(token)

        monkeypatch.setattr(use_case, "execute", counted)
        response = h.upload(("Factura.pdf", pdf_bytes()))

    assert response.status_code == 200, response.text
    # Una en UploadSlotsMiddleware y otra en la ruta, con el cuerpo leído (S4-19).
    assert len(calls) == 2


@pytest.mark.req("RF-IN-01")
@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_una_sesion_cerrada_mientras_la_subida_espera_responde_401_sin_importar(monkeypatch):
    """S4-19: la sesión se cierra entre la comprobación del middleware y la importación."""
    with harness() as h:
        log_in(h, "revocada@example.com")
        services = h.app.state.services
        authenticate = services.authenticate_session
        real_authenticate = authenticate.execute
        real_import = services.import_documents.execute
        imports: list[object] = []

        async def revoked_while_waiting(token: str | None) -> AuthenticatedUser:
            user = await real_authenticate(token)
            # La primera comprobación es la del middleware: la sesión se
            # cierra justo después, mientras la subida espera hueco.
            async with h.uow_factory() as uow:
                await uow.accounts.revoke_session(user.session_id, h.clock.now())
                await uow.commit()
            return user

        async def counted_import(*args: object, **kwargs: object) -> object:
            imports.append(args)
            return await real_import(*args, **kwargs)

        monkeypatch.setattr(authenticate, "execute", revoked_while_waiting)
        monkeypatch.setattr(services.import_documents, "execute", counted_import)
        response = h.upload(("Factura.pdf", pdf_bytes()))
        stored = dict(h.memory_uow.state.documents)

    assert response.status_code == 401, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["type"] == "/problemas/no-autenticado"
    assert imports == []
    assert stored == {}


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
def test_las_fotos_y_los_pdf_comparten_los_huecos_de_la_cuenta():
    """ADR-010: las fotos no abren huecos nuevos, así que el disco temporal no cambia."""
    app = _App()
    middleware, _ = _middleware(app, total=4, per_account=2, wait_seconds=5)

    async def scenario() -> _Sent:
        held = [
            asyncio.create_task(_run(middleware, _scope("a", mode="esperar", path=path)))
            for path in (UPLOAD_PATH, PHOTOS_UPLOAD_PATH)
        ]
        await _settle()
        third = await asyncio.wait_for(
            _run(middleware, _scope("a", mode="esperar", path=PHOTOS_UPLOAD_PATH)), 0.01
        )
        app.release.set()
        await asyncio.gather(*held)
        return third

    third = asyncio.run(scenario())

    _assert_429(third, retry_after=b"5")
    assert app.peak == 2


@pytest.mark.req("RF-IN-10")
@pytest.mark.owasp("A09")
def test_una_subida_de_fotos_rechazada_se_registra_con_su_ruta(captured_logs):
    app = _App()

    async def rejected(*, total: int, per_account: int) -> _Sent:
        app.release = asyncio.Event()
        middleware, _ = _middleware(app, total=total, per_account=per_account)
        held = asyncio.create_task(_run(middleware, _scope("a", mode="esperar")))
        await _settle()
        sent = await _run(middleware, _scope("a", path=PHOTOS_UPLOAD_PATH))
        app.release.set()
        await held
        return sent

    assert asyncio.run(rejected(total=2, per_account=1)).status == 429
    assert asyncio.run(rejected(total=1, per_account=2)).status == 429

    logs = [json.loads(line) for line in captured_logs.getvalue().splitlines()]
    assert [(log["event"], log["path"]) for log in logs] == [
        ("subidas_de_la_cuenta_al_maximo", PHOTOS_UPLOAD_PATH),
        ("subidas_simultaneas_al_maximo", PHOTOS_UPLOAD_PATH),
    ]
