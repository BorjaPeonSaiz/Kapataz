"""Contrato OpenAPI con schemathesis: la API responde lo que publica (ADR-002).

schemathesis genera peticiones a partir de ``/openapi.json`` (el mismo esquema que
``docs/api/openapi.json``, comprobado en ``test_openapi_export.py``) y valida cada
respuesta contra él: sin errores 500, códigos de estado, tipo de contenido,
cabeceras y cuerpo documentados, y rechazo de los datos que el esquema no admite.

Corre contra la app de pruebas en memoria (``tests/support.py``): sin red, sin
PostgreSQL y con ``FakeLlm``. Cubre las operaciones de los Bloques 1 (cuenta, chat y
health) y 4 (documentos); el Bloque 2 no publica operaciones. Va con una sesión
iniciada y su cabecera CSRF, así que llega a los casos de uso y no se queda en el 401.

Sin aleatoriedad: ``derandomize`` fija los ejemplos de hypothesis y el reloj está
congelado (FrozenClock), así que dos ejecuciones generan las mismas peticiones.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest
import schemathesis
from hypothesis import HealthCheck, settings
from schemathesis.checks import not_a_server_error
from schemathesis.python.asgi import ASGIClient
from schemathesis.specs.openapi.checks import (
    content_type_conformance,
    negative_data_rejection,
    response_headers_conformance,
    response_schema_conformance,
    status_code_conformance,
)

from kapataz.api.csrf import CSRF_HEADER
from tests.pending_action_support import RecordingExecutor, executors_with, proposal, store
from tests.support import STRONG_PASSWORD, Harness, harness, make_settings

if TYPE_CHECKING:
    from collections.abc import Iterator

BASE_URL = "http://testserver"
EMAIL = "contrato@example.com"
# El flujo SSE de avisos no termina mientras la sesión siga abierta; su contrato
# (text/event-stream y el modelo DocumentProgressOut) lo prueban test_documents_sse.py
# y test_openapi_export.py.
ENDLESS_STREAMS = "/api/documents/events"
CHECKS = [
    not_a_server_error,
    status_code_conformance,
    content_type_conformance,
    response_headers_conformance,
    response_schema_conformance,
    negative_data_rejection,
]


class _Session:
    """Cliente de schemathesis con una sesión iniciada en la app de pruebas."""

    def __init__(self, client: ASGIClient, cookie_names: tuple[str, str]) -> None:
        self.client = client
        self.session_cookie, self.csrf_cookie = cookie_names

    def csrf_token(self) -> str:
        token = self.client.cookies.get(self.csrf_cookie)
        if token is None:
            assert self.client.get("/api/auth/csrf").status_code == 204
            token = self.client.cookies.get(self.csrf_cookie)
        assert token is not None
        return str(token)

    def ensure_logged_in(self) -> None:
        """Vuelve a entrar si un caso anterior cerró la sesión (logout, login)."""
        if self.client.get("/api/auth/me").status_code == 200:
            return
        response = self.client.post(
            "/api/auth/login",
            json={"email": EMAIL, "password": STRONG_PASSWORD},
            headers={CSRF_HEADER: self.csrf_token()},
        )
        assert response.status_code == 204, response.text


@pytest.fixture(scope="module")
def app_harness() -> Iterator[tuple[Any, _Session, Harness]]:
    # Cookies sin Secure: el cliente de schemathesis habla HTTP con la app. Con un
    # ejecutor falso de propuestas, para el camino feliz de confirmar.
    with harness(
        make_settings(cookie_secure=False),
        base_url=BASE_URL,
        action_executors=executors_with(RecordingExecutor()),
    ) as h:
        h.register_and_verify(EMAIL)
        app = h.app
        asgi_app: Any = app  # FastAPI es una app ASGI; schemathesis la tipa más estrecha.
        with ASGIClient(asgi_app, base_url=BASE_URL) as client:
            session = _Session(client, (h.cookies.session_name, h.cookies.csrf_name))
            session.ensure_logged_in()
            yield app, session, h


@pytest.fixture(scope="module")
def app_session(app_harness: tuple[Any, _Session, Harness]) -> tuple[Any, _Session]:
    app, session, _ = app_harness
    return app, session


@pytest.fixture(scope="module")
def api_schema(app_session: tuple[Any, _Session]) -> Any:
    app, _ = app_session
    return schemathesis.openapi.from_asgi("/openapi.json", app)


schema = schemathesis.pytest.from_fixture("api_schema").exclude(path=ENDLESS_STREAMS)


@pytest.mark.req("RF-AC-01", "RF-CO-01", "RF-IN-01", "RF-IN-06")
@pytest.mark.owasp("A10")
@schema.parametrize()
@settings(
    max_examples=25,
    derandomize=True,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_la_api_cumple_su_contrato_openapi(case: Any, app_session: tuple[Any, _Session]) -> None:
    _, session = app_session
    session.ensure_logged_in()
    headers = {CSRF_HEADER: session.csrf_token()}
    case.call_and_validate(session=session.client, headers=headers, checks=CHECKS)


@pytest.mark.req("RN-04")
@pytest.mark.parametrize("verb", ["confirm", "discard"])
def test_confirmar_y_descartar_cumplen_el_contrato_en_su_camino_feliz(
    verb: str, api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    """Con ids al azar solo se llega al 404: aquí, una propuesta real del usuario."""
    _, session, h = app_harness
    session.ensure_logged_in()
    me = session.client.get("/api/auth/me").json()
    action = proposal(UUID(me["tenant_id"]), UUID(me["user_id"]), at=h.clock.now())
    asyncio.run(store(h.uow_factory, action))
    operation = api_schema[f"/api/pending-actions/{{pending_action_id}}/{verb}"]["POST"]
    case = operation.Case(path_parameters={"pending_action_id": str(action.id)})

    response = case.call_and_validate(
        session=session.client, headers={CSRF_HEADER: session.csrf_token()}, checks=CHECKS
    )

    assert response.status_code == 200
    assert response.json()["status"] == ("executed" if verb == "confirm" else "discarded")
