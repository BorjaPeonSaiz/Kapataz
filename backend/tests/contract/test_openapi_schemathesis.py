"""Contrato OpenAPI con schemathesis: la API responde lo que publica (ADR-002).

schemathesis genera peticiones a partir de ``/openapi.json`` (el mismo esquema que
``docs/api/openapi.json``, comprobado en ``test_openapi_export.py``) y valida cada
respuesta contra él: sin errores 500, códigos de estado, tipo de contenido,
cabeceras y cuerpo documentados, y rechazo de los datos que el esquema no admite.

Corre contra la app de pruebas en memoria (``tests/support.py``): sin red, sin
PostgreSQL y con ``FakeLlm``. Cubre todas las operaciones publicadas, menos el flujo
que no termina (``ENDLESS_STREAMS``). Va con una sesión iniciada y su cabecera CSRF,
así que llega a los casos de uso y no se queda en el 401.

Con identificadores al azar, una operación con ``{id}`` solo responde 404 o 422: las de
documentos, presupuestos, catálogo y propuestas tienen además su camino feliz, con datos
reales de la cuenta. El del chat y el de verificar el email están en ``tests/e2e_api``.

Sin aleatoriedad: ``derandomize`` fija los ejemplos de hypothesis y el reloj está
congelado (FrozenClock), así que dos ejecuciones generan las mismas peticiones.
"""

from __future__ import annotations

import asyncio
from datetime import date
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
from kapataz.api.rate_limit import UserRateLimit
from kapataz.application.ports.ingestion import (
    DiscardAsOther,
    ExtractedDocument,
    InterpretationFailedError,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.source_document import FailureReason, OtherDocumentKind
from tests.documents_api_support import model_extraction, pdf_bytes, process
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.pending_action_support import RecordingExecutor, executors_with, proposal, store
from tests.price_support import price_sample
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
        # Las peticiones generadas gastarían el cupo de decisiones del usuario (P10).
        app.state.decision_limit = UserRateLimit(100_000)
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
    read = _call(
        api_schema,
        session,
        "GET",
        "/api/pending-actions/{pending_action_id}",
        path_parameters={"pending_action_id": str(action.id)},
    )
    assert read["status"] == "pending"

    response = case.call_and_validate(
        session=session.client, headers={CSRF_HEADER: session.csrf_token()}, checks=CHECKS
    )

    assert response.status_code == 200
    assert response.json()["status"] == ("executed" if verb == "confirm" else "discarded")


def _call(api_schema: Any, session: _Session, method: str, path: str, **parts: Any) -> Any:
    operation = api_schema[path][method]
    case = operation.Case(**parts)
    response = case.call_and_validate(
        session=session.client, headers={CSRF_HEADER: session.csrf_token()}, checks=CHECKS
    )
    assert response.status_code < 300, response.text
    # Schemathesis da las cabeceras como listas de valores.
    if not response.content or "application/pdf" in response.headers["content-type"]:
        return None
    return response.json()


@pytest.mark.req("RF-PR-01", "RF-PR-04", "RF-PR-08", "RF-CF-02")
def test_presupuestos_y_catalogo_cumplen_el_contrato_en_su_camino_feliz(
    api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    """Con ids al azar solo se llega al 404: aquí, un presupuesto real de la cuenta."""
    _, session, _ = app_harness
    session.ensure_logged_in()
    item = _call(
        api_schema,
        session,
        "POST",
        "/api/catalog-items",
        body={"concept": "Alicatado contrato", "unit": "m2", "reference_price": "30.00"},
    )
    item_path = {"item_id": item["id"]}
    _call(
        api_schema,
        session,
        "PUT",
        "/api/catalog-items/{item_id}",
        path_parameters=item_path,
        body={"concept": "Alicatado contrato", "unit": "m2", "reference_price": "31.00"},
    )
    _call(
        api_schema,
        session,
        "POST",
        "/api/catalog-items/{item_id}/archive",
        path_parameters=item_path,
    )
    _call(
        api_schema,
        session,
        "POST",
        "/api/catalog-items/{item_id}/restore",
        path_parameters=item_path,
    )
    customer = _call(
        api_schema, session, "POST", "/api/customers", body={"name": "Cliente del contrato"}
    )
    line = {
        "description": "Alicatado",
        "quantity": "12",
        "unit_price": "31.00",
        "catalog_item_id": item["id"],
    }
    quote = _call(
        api_schema,
        session,
        "POST",
        "/api/quotes",
        body={"customer_id": customer["id"], "lines": [line]},
    )
    quote_path = {"quote_id": quote["id"]}
    line_id = quote["current_version"]["lines"][0]["id"]
    quote = _call(
        api_schema,
        session,
        "PUT",
        "/api/quotes/{quote_id}/draft",
        path_parameters=quote_path,
        body={
            "lock_version": quote["lock_version"],
            "recipient_type": "private",
            "dwelling_over_two_years": True,
            "lines": [
                {"id": line_id, "description": "Alicatado", "quantity": "12", "unit_price": "33.00"}
            ],
        },
    )
    for path in ("/api/quotes/{quote_id}/send-summary", "/api/quotes/{quote_id}/pdf"):
        _call(api_schema, session, "GET", path, path_parameters=quote_path)
    for verb in ("send", "revise", "discard-version", "accept"):
        quote = _call(
            api_schema,
            session,
            "POST",
            f"/api/quotes/{{quote_id}}/{verb}",
            path_parameters=quote_path,
            body={"lock_version": quote["lock_version"]},
        )
    assert quote["status"] == "accepted"
    _call(api_schema, session, "GET", "/api/quotes/{quote_id}", path_parameters=quote_path)
    _call(api_schema, session, "GET", "/api/catalog-items", query={"q": "alicatado"})
    _call(
        api_schema,
        session,
        "GET",
        "/api/quotes/{quote_id}/versions/{version}",
        path_parameters={**quote_path, "version": 1},
    )
    # La copia se envía y se rechaza: el otro final de un enviado.
    copy = _call(
        api_schema,
        session,
        "POST",
        "/api/quotes/{quote_id}/duplicate",
        path_parameters=quote_path,
        body={},
    )
    for verb in ("send", "reject"):
        copy = _call(
            api_schema,
            session,
            "POST",
            f"/api/quotes/{{quote_id}}/{verb}",
            path_parameters={"quote_id": copy["id"]},
            body={"lock_version": copy["lock_version"]},
        )
    assert copy["status"] == "rejected"
    page = _call(api_schema, session, "GET", "/api/quotes", query={"limit": 1})
    assert page["next_cursor"] is not None
    _call(api_schema, session, "GET", "/api/quotes", query={"cursor": page["next_cursor"]})
    _call(api_schema, session, "GET", "/api/customers", query={"q": "contrato"})
    _call(api_schema, session, "GET", "/api/prices/usual", query={"concept": "alicatado"})


@pytest.mark.req("RF-CF-01", "RN-F-06")
def test_mis_datos_y_la_edicion_de_clientes_cumplen_el_contrato_en_su_camino_feliz(
    api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    """Con datos al azar casi todo acaba en 422 o 404: aquí se guarda de verdad."""
    _, session, _ = app_harness
    session.ensure_logged_in()
    current = _call(api_schema, session, "GET", "/api/professional")
    saved = _call(
        api_schema,
        session,
        "PUT",
        "/api/professional",
        body={
            "name": "Profesional del contrato",
            "trade_name": None,
            "tax_id": None,
            "address": "Calle Inventada 1",
            "phone": None,
            "email": None,
            "iban": None,
            "payment_days": 30,
            "invoice_series": current["invoice_series"],
            "lock_version": current["lock_version"],
        },
    )
    assert saved["name"] == "Profesional del contrato"

    customer = _call(
        api_schema, session, "POST", "/api/customers", body={"name": "Cliente por editar"}
    )
    path = {"customer_id": customer["id"]}
    read = _call(api_schema, session, "GET", "/api/customers/{customer_id}", path_parameters=path)
    edited = _call(
        api_schema,
        session,
        "PUT",
        "/api/customers/{customer_id}",
        path_parameters=path,
        body={
            "name": "Cliente editado",
            "tax_id": None,
            "address": None,
            "lock_version": read["lock_version"],
        },
    )
    assert edited["name"] == "Cliente editado"


@pytest.mark.req("RF-FA-01", "RF-FA-02", "RF-PR-07")
def test_facturas_cumplen_el_contrato_en_su_camino_feliz(
    api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    """Todo menos emitir, que en la cuenta normal está cerrado (RN-13).

    La emisión de verdad está en ``tests/e2e_api/test_invoices_api.py``.
    """
    _, session, _ = app_harness
    session.ensure_logged_in()
    customer = _call(
        api_schema, session, "POST", "/api/customers", body={"name": "Cliente facturado"}
    )
    line = {"description": "Alicatado", "quantity": "2.5", "unit_price": "31.00"}
    draft = _call(
        api_schema, session, "POST", "/api/invoices", body={"customer_id": customer["id"]}
    )
    path = {"invoice_id": draft["id"]}
    draft = _call(
        api_schema,
        session,
        "PUT",
        "/api/invoices/{invoice_id}/draft",
        path_parameters=path,
        body={
            "lock_version": draft["lock_version"],
            "customer_id": customer["id"],
            "description": "Reforma",
            "lines": [line],
            "recipient_type": "business",
            "dwelling_over_two_years": None,
            "reverse_charge": True,
            "withholding_pct": "15",
            "guarantee": {"rate_pct": "5", "due_date": "2027-06-01"},
            "operation_date": None,
            "due_date": "2027-01-31",
        },
    )
    for url in ("/api/invoices/{invoice_id}", "/api/invoices/{invoice_id}/issue-summary"):
        _call(api_schema, session, "GET", url, path_parameters=path)
    _call(
        api_schema,
        session,
        "DELETE",
        "/api/invoices/{invoice_id}",
        path_parameters=path,
        query={"lock_version": draft["lock_version"]},
    )

    quote = _call(
        api_schema,
        session,
        "POST",
        "/api/quotes",
        body={"customer_id": customer["id"], "recipient_type": "business", "lines": [line]},
    )
    quote_path = {"quote_id": quote["id"]}
    for verb in ("send", "accept"):
        quote = _call(
            api_schema,
            session,
            "POST",
            f"/api/quotes/{{quote_id}}/{verb}",
            path_parameters=quote_path,
            body={"lock_version": quote["lock_version"]},
        )
    drafts = _call(
        api_schema,
        session,
        "POST",
        "/api/quotes/{quote_id}/invoices",
        path_parameters=quote_path,
        body={"phase": "full"},
    )
    [draft] = drafts["items"]
    _call(
        api_schema,
        session,
        "DELETE",
        "/api/invoices/{invoice_id}",
        path_parameters={"invoice_id": draft["id"]},
        query={"lock_version": draft["lock_version"]},
    )
    done = {"quote_line_id": quote["current_version"]["lines"][0]["id"], "quantity": "1"}
    for phase in (
        {"phase": "advance", "gross_amount": "121.00"},
        {"phase": "progress", "lines": [done]},
    ):
        _call(
            api_schema,
            session,
            "POST",
            "/api/quotes/{quote_id}/invoices",
            path_parameters=quote_path,
            body=phase,
        )
    billing = _call(
        api_schema, session, "GET", "/api/quotes/{quote_id}/billing", path_parameters=quote_path
    )
    assert {invoice["phase"] for invoice in billing["invoices"]} == {"advance", "progress"}


@pytest.mark.req("RN-06", "RN-07", "RF-CF-02")
def test_propuesta_de_precio_y_sugerencias_cumplen_el_contrato_en_su_camino_feliz(
    api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    """Con muestras guionizadas: el doble del puerto devuelve las mismas para cualquier concepto."""
    _, session, h = app_harness
    session.ensure_logged_in()
    factory = h.uow_factory
    assert isinstance(factory, MemoryUnitOfWorkFactory)
    samples = tuple(
        price_sample("Rejuntado", amount, issued=date(2026, 10, day), unit="m2")
        for day, amount in ((1, "20.00"), (2, "21.00"), (3, "22.00"))
    )
    factory.billing_queries.samples = samples
    factory.billing_queries.lines = samples
    try:
        proposal = _call(
            api_schema,
            session,
            "GET",
            "/api/prices/proposal",
            query={"concept": "Rejuntado", "unit": "m2"},
        )
        suggestions = _call(api_schema, session, "GET", "/api/catalog-items/suggestions")
        item = _call(
            api_schema,
            session,
            "POST",
            "/api/catalog-items/suggestions/accept",
            body={"concept": "Rejuntado", "unit": "m2"},
        )
        _call(
            api_schema,
            session,
            "POST",
            "/api/catalog-items/suggestions/dismiss",
            body={"concept": "Alicatado", "unit": None},
        )
    finally:
        factory.billing_queries.samples = ()
        factory.billing_queries.lines = ()
    assert proposal["price_source"]["kind"] == "history_median"
    assert [entry["concept"] for entry in suggestions["items"]] == ["Rejuntado"]
    assert (item["origin"], item["reference_price"]) == ("history", "21.00")


@pytest.mark.req("RF-IN-01", "RF-IN-02", "RF-IN-06", "RF-IN-08", "RF-IN-09")
def test_documentos_cumplen_el_contrato_en_su_camino_feliz(
    api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    """Con ids al azar solo se llega al 404: aquí, documentos reales en cada estado."""
    _, session, h = app_harness
    session.ensure_logged_in()
    tenant_id = TenantId(UUID(session.client.get("/api/auth/me").json()["tenant_id"]))

    def upload() -> str:
        # El cuerpo multipart no pasa por Case: schemathesis no manda el nombre del fichero.
        response = session.client.post(
            "/api/documents",
            files=[("files", ("Factura.pdf", pdf_bytes(), "application/pdf"))],
            headers={CSRF_HEADER: session.csrf_token()},
        )
        api_schema["/api/documents"]["POST"].validate_response(response)
        [item] = response.json()["items"]
        assert item["outcome"] == "imported"
        return str(item["document"]["id"])

    def call(document_id: str, method: str, suffix: str = "", **parts: Any) -> Any:
        return _call(
            api_schema,
            session,
            method,
            f"/api/documents/{{document_id}}{suffix}",
            path_parameters={"document_id": document_id},
            **parts,
        )

    invoice = upload()
    wrong_total = model_extraction(total="1300.00", amount_due=None)
    process(h, tenant_id, invoice, ExtractedDocument(wrong_total))
    review = call(invoice, "GET")
    assert review["status"] == "needs_review"
    call(invoice, "GET", "/file")
    call(invoice, "GET", "/customer-candidates")
    values = {**review["extraction"]["values"], "total": "1210.00", "amount_due": "1210.00"}
    assert call(invoice, "PUT", "/extraction", body=values)["status"] == "ready"
    assert call(invoice, "POST", "/approve", body={})["status"] == "approved"
    assert call(invoice, "POST", "/exclude")["status"] == "excluded"
    assert call(invoice, "POST", "/reopen")["status"] == "ready"

    failed = upload()
    failure = InterpretationFailedError(FailureReason.INVALID_EXTRACTION)
    process(h, tenant_id, failed, failure)
    assert call(failed, "POST", "/retry")["status"] == "uploaded"

    discarded = upload()
    process(h, tenant_id, discarded, DiscardAsOther(OtherDocumentKind.WORK_REPORT))
    rescued = call(discarded, "POST", "/reclassify", body={"kind": "factura"})
    assert rescued["status"] == "read"

    page = _call(api_schema, session, "GET", "/api/documents", query={"limit": 1})
    assert page["next_cursor"] is not None
    _call(api_schema, session, "GET", "/api/documents", query={"cursor": page["next_cursor"]})
