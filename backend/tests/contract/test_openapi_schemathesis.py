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
documentos, presupuestos, catálogo, propuestas y facturas tienen además su camino feliz,
con datos reales de la cuenta. Emitir, cobrar y rectificar van en la demostración, la
única cuenta que emite (RN-13). El del chat y el de verificar el email están en
``tests/e2e_api``.

Sin aleatoriedad: ``derandomize`` fija los ejemplos de hypothesis y el reloj está
congelado (FrozenClock), así que dos ejecuciones generan las mismas peticiones.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import date, timedelta
from functools import partial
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
from kapataz.api.dependencies import SPACE_HEADER
from kapataz.api.rate_limit import UserRateLimit
from kapataz.application.ports.ingestion import (
    DiscardAsOther,
    ExtractedDocument,
    InterpretationFailedError,
)
from kapataz.domain.accounts.ai_notice import AI_NOTICE_VERSION
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.accounts.throttling import AuthLimits, BackoffRule, QuotaRule
from kapataz.domain.documents.source_document import FailureReason, OtherDocumentKind
from tests.demo_support import add_demo_space
from tests.documents_api_support import (
    model_extraction,
    model_supplier_extraction,
    pdf_bytes,
    process,
)
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.pending_action_support import RecordingExecutor, executors_with, proposal, store
from tests.price_support import price_sample
from tests.purchases_support import add_supplier
from tests.support import STRONG_PASSWORD, Harness, harness, make_settings

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

BASE_URL = "http://testserver"
EMAIL = "contrato@example.com"
# El flujo SSE de avisos no termina mientras la sesión siga abierta; su contrato
# (text/event-stream y el modelo DocumentProgressOut) lo prueban test_documents_sse.py
# y test_openapi_export.py.
_NEVER = 1_000_000
# Las peticiones generadas agotarían los intentos y las peticiones de email (ADR-025).
NO_AUTH_LIMITS = AuthLimits(
    login_email_ip=BackoffRule(_NEVER, timedelta(hours=1), (timedelta(minutes=1),)),
    login_email=BackoffRule(_NEVER, timedelta(hours=1), (timedelta(minutes=1),)),
    login_ip=BackoffRule(_NEVER, timedelta(hours=1), (timedelta(minutes=1),)),
    request_ip=QuotaRule(_NEVER, timedelta(hours=1)),
    request_email=QuotaRule(_NEVER, timedelta(hours=1)),
)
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
        auth_limits=NO_AUTH_LIMITS,
    ) as h:
        h.register_and_verify(EMAIL)
        app = h.app
        # Las peticiones generadas gastarían el cupo de decisiones del usuario (P10).
        app.state.decision_limit = UserRateLimit(100_000)
        app.state.demo_load_limit = UserRateLimit(100_000)
        # Y el de las subidas de audio (D7).
        app.state.voice_limit = UserRateLimit(100_000)
        asgi_app: Any = app  # FastAPI es una app ASGI; schemathesis la tipa más estrecha.
        with ASGIClient(asgi_app, base_url=BASE_URL) as client:
            session = _Session(client, (h.cookies.session_name, h.cookies.csrf_name))
            session.ensure_logged_in()
            # Sin aceptar el aviso de IA, el chat y las subidas se quedan en el 403.
            accepted = client.put(
                "/api/auth/ai-notice",
                json={"version": AI_NOTICE_VERSION},
                headers={CSRF_HEADER: session.csrf_token()},
            )
            assert accepted.status_code == 200, accepted.text
            yield app, session, h


@pytest.fixture(scope="module")
def app_session(app_harness: tuple[Any, _Session, Harness]) -> tuple[Any, _Session]:
    app, session, _ = app_harness
    return app, session


@pytest.fixture(scope="module")
def api_schema(app_session: tuple[Any, _Session]) -> Any:
    app, _ = app_session
    return schemathesis.openapi.from_asgi("/openapi.json", app)


# El audio de /api/transcriptions es binario: se manda tal cual, como un fichero.
schemathesis.serializer.alias("audio/wav", "application/octet-stream")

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


def _call(
    api_schema: Any,
    session: _Session,
    method: str,
    path: str,
    *,
    space: str | None = None,
    **parts: Any,
) -> Any:
    """Llama y valida; ``space`` es el espacio que la pestaña cree tener (``X-Kapataz-Space``)."""
    operation = api_schema[path][method]
    case = operation.Case(**parts)
    headers = {CSRF_HEADER: session.csrf_token()}
    if space is not None:
        headers[SPACE_HEADER] = space
    response = case.call_and_validate(session=session.client, headers=headers, checks=CHECKS)
    assert response.status_code < 300, response.text
    # Sin cuerpo, o un fichero (PDF, Excel o CSV): no hay JSON que devolver.
    if not response.content or "json" not in str(response.headers["content-type"]):
        return None
    return response.json()


def _save_professional(api_schema: Any, session: _Session) -> Any:
    """«Mis datos» a medias, como los guarda quien aún no factura: basta para enviar."""
    current = _call(api_schema, session, "GET", "/api/professional")
    return _call(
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


@pytest.mark.req("RF-PR-01", "RF-PR-04", "RF-PR-08", "RF-CF-02")
def test_presupuestos_y_catalogo_cumplen_el_contrato_en_su_camino_feliz(
    api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    """Con ids al azar solo se llega al 404: aquí, un presupuesto real de la cuenta."""
    _, session, _ = app_harness
    session.ensure_logged_in()
    _save_professional(api_schema, session)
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
    saved = _save_professional(api_schema, session)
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


@pytest.mark.req("RF-CM-02")
def test_la_ficha_del_proveedor_cumple_el_contrato_en_su_camino_feliz(
    api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    _, session, h = app_harness
    session.ensure_logged_in()
    tenant_id = TenantId(UUID(session.client.get("/api/auth/me").json()["tenant_id"]))
    first, second = (add_supplier(h.uow_factory, tenant_id, name) for name in ("Uno", "Dos"))

    def sheet(method: str, suffix: str = "", **parts: Any) -> Any:
        path = f"/api/suppliers/{{supplier_id}}{suffix}"
        ids = {"supplier_id": str(first.id)}
        return _call(api_schema, session, method, path, path_parameters=ids, **parts)

    assert sheet("GET")["purchase_count"] == 0
    body = {"name": "Uno, S. L.", "tax_id": "FR12345678901", "address": None, "lock_version": 0}
    assert sheet("PUT", body=body)["lock_version"] == 1
    merge = {"absorbed_id": str(second.id), "lock_version": 1, "absorbed_lock_version": 0}
    assert sheet("POST", "/merge", body=merge)["lock_version"] == 2
    sheet("DELETE", query={"lock_version": 2})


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
    values = {
        **review["extraction"]["values"],
        "total": "1210.00",
        "amount_due": "1210.00",
        # La clase elegida: la cuenta puede tener en «Mis datos» otro NIF que el que emite.
        "kind": "factura",
    }
    assert call(invoice, "PUT", "/extraction", body=values)["status"] == "ready"
    assert call(invoice, "POST", "/approve", body={})["status"] == "approved"
    assert call(invoice, "POST", "/exclude")["status"] == "excluded"
    assert call(invoice, "POST", "/reopen")["status"] == "ready"

    bought = upload()
    process(h, tenant_id, bought, ExtractedDocument(model_supplier_extraction()))
    values = {**call(bought, "GET")["extraction"]["values"], "kind": "factura_proveedor"}
    corrected = call(bought, "PUT", "/extraction", body=values)
    assert corrected["status"] == "ready"
    call(bought, "GET", "/supplier-candidates")
    quick = {"quick_extraction_id": corrected["card"]["extraction_id"]}
    purchase = call(bought, "POST", "/approve", body=quick)
    assert purchase["supplier"]["name"] == "Suministros Ejemplo"
    assert purchase["customer"] is None
    listed = _call(
        api_schema, session, "GET", "/api/purchases", query={"kind": "invoice", "limit": 1}
    )
    assert listed["items"][0]["document_id"] == bought
    found = _call(api_schema, session, "GET", "/api/suppliers", query={"q": "suministros"})
    assert found["items"][0]["id"] == purchase["supplier"]["id"]
    assert call(bought, "POST", "/exclude")["status"] == "excluded"

    failed = upload()
    process(h, tenant_id, failed, InterpretationFailedError(FailureReason.INVALID_EXTRACTION))
    assert call(failed, "POST", "/retry")["status"] == "uploaded"

    discarded = upload()
    process(h, tenant_id, discarded, DiscardAsOther(OtherDocumentKind.WORK_REPORT))
    rescued = call(discarded, "POST", "/reclassify", body={"kind": "factura"})
    assert rescued["status"] == "read"

    unwanted = upload()
    process(h, tenant_id, unwanted, DiscardAsOther(OtherDocumentKind.WORK_REPORT))
    call(unwanted, "DELETE")

    page = _call(api_schema, session, "GET", "/api/documents", query={"limit": 1})
    assert page["next_cursor"] is not None
    _call(api_schema, session, "GET", "/api/documents", query={"cursor": page["next_cursor"]})


@pytest.mark.req("RF-CF-04")
def test_vaciar_la_demostracion_cumple_el_contrato(
    api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    _, session, h = app_harness
    with _in_demo(api_schema, session, h) as call:
        emptied = call("DELETE", "/api/auth/space")
    assert (emptied["space"], emptied["demo_available"]) == ("own", False)


DEMO = "demo"
WORK = {"description": "Mano de obra", "quantity": "10", "unit": "h", "unit_price": "100.00"}


@contextmanager
def _in_demo(api_schema: Any, session: _Session, h: Harness) -> Iterator[Callable[..., Any]]:
    """Dentro de la demostración, la única cuenta que emite (RN-13); al salir, a la propia.

    Da ``_call`` con la cabecera del espacio ya puesta.
    """
    session.ensure_logged_in()
    me = session.client.get("/api/auth/me").json()
    if not me["demo_available"]:
        asyncio.run(add_demo_space(h.uow_factory, TenantId(UUID(me["tenant_id"]))))
    _call(api_schema, session, "PUT", "/api/auth/space", body={"space": DEMO})
    try:
        yield partial(_call, api_schema, session, space=DEMO)
    finally:
        _call(api_schema, session, "PUT", "/api/auth/space", body={"space": "own"}, space=DEMO)


def _issuer(call: Callable[..., Any], tax_id: str) -> str:
    """Guarda «Mis datos» de la demostración y da un cliente con lo que pide una factura."""
    current = call("GET", "/api/professional")
    call(
        "PUT",
        "/api/professional",
        body={
            "name": "Reformas Ejemplo",
            "trade_name": None,
            "tax_id": "12345678Z",
            "address": "Calle Mayor 1, 28001 Madrid",
            "phone": None,
            "email": None,
            "iban": None,
            "payment_days": 30,
            "invoice_series": current["invoice_series"],
            "lock_version": current["lock_version"],
        },
    )
    customer = call(
        "POST",
        "/api/customers",
        body={
            "name": "Cliente Ejemplo",
            "tax_id": tax_id,
            "address": "Avenida del Puerto 2, 46021 Valencia",
        },
    )
    return str(customer["id"])


def _draft_body(invoice: dict[str, Any], **changes: Any) -> dict[str, Any]:
    body = {
        "lock_version": invoice["lock_version"],
        "customer_id": invoice["customer"]["id"],
        "description": invoice["description"],
        "lines": [WORK],
        "recipient_type": "business",
        "dwelling_over_two_years": None,
        "reverse_charge": False,
        "withholding_pct": None,
        "guarantee": None,
        "operation_date": None,
        "due_date": None,
    }
    return {**body, **changes}


def _issue(call: Callable[..., Any], invoice_id: str) -> dict[str, Any]:
    """Emite como la pantalla: con el resumen que acaba de leer."""
    path = {"invoice_id": invoice_id}
    summary = call("GET", "/api/invoices/{invoice_id}/issue-summary", path_parameters=path)
    issued: dict[str, Any] = call(
        "POST",
        "/api/invoices/{invoice_id}/issue",
        path_parameters=path,
        body={
            "lock_version": summary["lock_version"],
            "number": summary["number"],
            "issue_date": summary["issue_date"],
            "due_date": summary["due_date"],
            "issuer": summary["issuer"],
            "recipient": summary["recipient"],
            "accepted_excess": None,
        },
    )
    return issued


@pytest.mark.req("RF-FA-01", "RF-FA-02", "RF-FA-04", "RF-FA-06", "RF-FA-07", "RF-FA-08")
@pytest.mark.req("RF-FA-09", "RF-FA-14", "RF-CF-04")
def test_emitir_cobrar_reclamar_y_rectificar_cumplen_el_contrato_en_su_camino_feliz(
    api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    """En la cuenta normal la emisión está cerrada (RN-13): todo esto, en la demostración."""
    _, session, h = app_harness
    with _in_demo(api_schema, session, h) as call:
        customer = _issuer(call, "B12345674")
        today = h.clock.now().date().isoformat()
        body = {"customer_id": customer, "description": "Reforma de baño"}
        draft = call("POST", "/api/invoices", body=body)
        path = {"invoice_id": draft["id"]}
        # Vence hoy: mañana se puede reclamar.
        draft = call(
            "PUT",
            "/api/invoices/{invoice_id}/draft",
            path_parameters=path,
            body=_draft_body(draft, due_date=today),
        )
        invoice = _issue(call, draft["id"])
        assert invoice["number"] is not None
        for url in ("/api/invoices/{invoice_id}/pdf", "/api/invoices/{invoice_id}/history"):
            call("GET", url, path_parameters=path)
        payments = "/api/invoices/{invoice_id}/payments"
        paid = call(
            "POST",
            payments,
            path_parameters=path,
            body={"kind": "payment", "amount": "100.00", "paid_at": today, "method": "transfer"},
        )
        [movement] = paid["settlement"]["movements"]
        call(
            "POST",
            f"{payments}/{{payment_id}}/void",
            path_parameters={**path, "payment_id": movement["id"]},
        )
        page = call("GET", "/api/invoices", query={"state": "unpaid", "q": invoice["number"]})
        assert [item["id"] for item in page["items"]] == [invoice["id"]]
        call("GET", "/api/invoices/export/summary", query={"start": today, "end": today})
        for file_format in ("xlsx", "csv"):
            call(
                "GET",
                "/api/invoices/export",
                query={"format": file_format, "start": today, "end": today},
            )

        h.clock.advance(timedelta(days=1))
        assert call("GET", "/api/invoices/overdue")["count"] == 1
        call("GET", "/api/invoices/{invoice_id}/claim", path_parameters=path)

        options = call("GET", "/api/invoices/{invoice_id}/corrections", path_parameters=path)
        assert options["draft_id"] is None
        corrective = call(
            "POST",
            "/api/invoices/{invoice_id}/corrections",
            path_parameters=path,
            body={
                "cause": "work_changed",
                "lines": [{"position": 1, "quantity": "9", "unit_price": "100.00"}],
            },
        )
        corrective = call(
            "PUT",
            "/api/invoices/{invoice_id}/corrective-draft",
            path_parameters={"invoice_id": corrective["id"]},
            body={
                "lock_version": corrective["lock_version"],
                "reason": "Eran nueve horas",
                "description": "Reforma de baño",
            },
        )
        issued = _issue(call, corrective["id"])
    assert issued["totals"]["total"] == "-121.00"


@pytest.mark.req("RF-FA-03", "RF-FA-10", "RN-F-12", "RF-FA-04")
def test_obra_facturada_de_mas_y_cerrada_cumple_el_contrato_en_su_camino_feliz(
    api_schema: Any, app_harness: tuple[Any, _Session, Harness]
) -> None:
    """La certificación, la final que factura de más, su rectificativa y cerrar la obra."""
    _, session, h = app_harness
    with _in_demo(api_schema, session, h) as call:
        customer = _issuer(call, "A58818501")
        quote = call(
            "POST",
            "/api/quotes",
            body={
                "customer_id": customer,
                "subject": "Reforma de cocina",
                "recipient_type": "business",
                "lines": [{**WORK, "quantity": "100"}],
            },
        )
        quote_path = {"quote_id": quote["id"]}
        for verb in ("send", "accept"):
            quote = call(
                "POST",
                f"/api/quotes/{{quote_id}}/{verb}",
                path_parameters=quote_path,
                body={"lock_version": quote["lock_version"]},
            )
        line_id = quote["current_version"]["lines"][0]["id"]
        prepare = "/api/quotes/{quote_id}/invoices"
        done = [{"quote_line_id": line_id, "quantity": "70"}]
        [progress] = call(
            "POST",
            prepare,
            path_parameters=quote_path,
            body={"phase": "progress", "lines": done},
        )["items"]
        _issue(call, progress["id"])
        [final] = call("POST", prepare, path_parameters=quote_path, body={"phase": "final"})[
            "items"
        ]
        final_path = {"invoice_id": final["id"]}
        # Al final solo se hicieron 60 de las 100 horas.
        own = {**WORK, "quantity": "60", "quote_line_id": line_id}
        body = _draft_body(final, lines=[own])
        final = call(
            "PUT", "/api/invoices/{invoice_id}/draft", path_parameters=final_path, body=body
        )
        assert final["final"]["outcome"] == "overbilled"
        [corrective] = call(
            "POST",
            "/api/invoices/{invoice_id}/overbilling-corrections",
            path_parameters=final_path,
            body={"lock_version": final["lock_version"]},
        )["items"]
        _issue(call, corrective["id"])
        # Las restas de la final ya no son lo facturado: se guarda otra vez.
        body["lock_version"] = final["lock_version"]
        final = call(
            "PUT", "/api/invoices/{invoice_id}/draft", path_parameters=final_path, body=body
        )
        assert final["final"]["outcome"] == "settled"
        closed = call(
            "POST",
            "/api/quotes/{quote_id}/close-billing",
            path_parameters=quote_path,
            body={"final_draft_id": final["id"], "lock_version": final["lock_version"]},
        )
    assert (closed["status"], closed["invoiced"]) == ("invoiced", "6000.00")
