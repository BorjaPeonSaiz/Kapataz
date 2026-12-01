"""Límite del cuerpo de las peticiones y traducción de los SQLSTATE de los triggers.

- El cuerpo de una petición a /api no pasa de su límite: con ``Content-Length``
  se responde 413 sin leer nada; sin él, se corta en cuanto lo pasa (ADR-010,
  T-42, T-54).
- Una regla de la base de datos que la unidad de trabajo traduce llega como su
  problema RFC 9457; un SQLSTATE sin traducción, como error interno, sin el
  texto de PostgreSQL. La traducción misma, en
  ``tests/unit/infrastructure/test_reglas_de_base_de_datos.py``.
"""

import asyncio
import json
from typing import Any

import pytest
from sqlalchemy.exc import InternalError

from kapataz.api.csrf import CSRF_HEADER
from kapataz.api.middleware import BodySizeLimitMiddleware
from kapataz.api.routers.documents import MAX_UPLOAD_BODY_BYTES, UPLOAD_PATH
from kapataz.application.errors import (
    ApprovalHistoricalMismatchError,
    DatabaseRuleError,
    HistoricalReadOnlyError,
    IssuedInvoiceImmutableError,
)
from kapataz.application.use_cases.documents.import_documents import (
    MAX_FILES_PER_UPLOAD,
    MAX_PDF_BYTES,
)
from tests.documents_api_support import log_in, process, upload_one
from tests.support import harness

EMAIL = "limites@example.com"


class _Sent:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def __call__(self, message) -> None:
        self.messages.append(message)


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
def test_con_content_length_excesivo_responde_413_sin_leer_el_cuerpo():
    called = {"app": 0, "receive": 0}

    async def app(scope, receive, send):
        called["app"] += 1

    async def receive():
        called["receive"] += 1
        return {"type": "http.request", "body": b"x" * 10, "more_body": True}

    sent = _Sent()
    middleware = BodySizeLimitMiddleware(app, default_limit=100)
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/chat",
        "headers": [(b"content-length", b"101")],
    }
    asyncio.run(middleware(scope, receive, sent))

    assert called == {"app": 0, "receive": 0}
    start, body = sent.messages
    assert start["status"] == 413
    assert json.loads(body["body"])["type"] == "/problemas/demasiado-grande"


@pytest.mark.req("RF-IN-01")
@pytest.mark.owasp("LLM10")
def test_sin_content_length_deja_de_leer_en_cuanto_pasa_del_limite():
    chunks = {"read": 0}

    async def app(scope, receive, send):
        while True:
            await receive()

    async def receive():
        chunks["read"] += 1
        return {"type": "http.request", "body": b"x" * 40, "more_body": True}

    middleware = BodySizeLimitMiddleware(app, default_limit=100)
    scope = {"type": "http", "method": "POST", "path": "/api/chat", "headers": []}
    with pytest.raises(Exception, match="413"):
        asyncio.run(middleware(scope, receive, _Sent()))

    assert chunks["read"] == 3


@pytest.mark.req("RF-IN-01")
def test_la_subida_tiene_su_limite_y_el_resto_de_la_api_el_suyo():
    assert MAX_UPLOAD_BODY_BYTES > MAX_FILES_PER_UPLOAD * MAX_PDF_BYTES
    with harness() as h:
        log_in(h, EMAIL)
        token = h.csrf_token()
        big_json = h.client.post(
            "/api/chat",
            content=json.dumps({"message": "x" * (2 * 1024 * 1024)}),
            headers={CSRF_HEADER: token, "content-type": "application/json"},
        )

        def chunked():
            yield b'{"message": "'
            for _ in range(32):
                yield b"x" * 65536
            yield b'"}'

        streamed = h.client.post(
            "/api/chat",
            content=chunked(),
            headers={CSRF_HEADER: token, "content-type": "application/json"},
        )
        declared = h.client.post(
            UPLOAD_PATH,
            content=b"",
            headers={
                CSRF_HEADER: token,
                "content-length": str(MAX_UPLOAD_BODY_BYTES + 1),
                "content-type": "multipart/form-data; boundary=x",
            },
        )

    for response in (big_json, streamed, declared):
        assert response.status_code == 413
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["type"] == "/problemas/demasiado-grande"


class _RejectedError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__("Failing row contains (Construcciones Ruiz, B12345674)")
        self.sqlstate = sqlstate


@pytest.mark.req("RF-IN-09")
@pytest.mark.req("RN-08")
@pytest.mark.req("RN-F-02")
@pytest.mark.parametrize(
    ("error", "status", "problem", "title"),
    [
        (
            HistoricalReadOnlyError("KZF08"),
            409,
            "historico-no-modificable",
            "El histórico importado no se modifica: se excluye y se vuelve a aprobar.",
        ),
        (
            ApprovalHistoricalMismatchError("KZF08"),
            409,
            "cambio-de-estado-de-documento-no-permitido",
            "El documento no admite ese cambio en su estado actual.",
        ),
        (
            IssuedInvoiceImmutableError("KZF02"),
            409,
            "factura-emitida-inmutable",
            "La factura emitida no se puede modificar.",
        ),
    ],
)
def test_una_regla_de_la_base_de_datos_llega_como_su_problema(
    monkeypatch, error: DatabaseRuleError, status: int, problem: str, title: str
):
    async def rejected(*_args, **_kwargs):
        raise error

    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id)
        monkeypatch.setattr(h.app.state.services.exclude_document, "execute", rejected)
        response = h.post(f"/api/documents/{document_id}/exclude")

    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {"type": f"/problemas/{problem}", "title": title, "status": status}


@pytest.mark.req("RF-IN-09")
@pytest.mark.owasp("A09")
def test_un_sqlstate_desconocido_es_un_error_interno(monkeypatch, captured_logs):
    async def rejected(*_args, **_kwargs):
        raise InternalError("UPDATE ...", None, _RejectedError("KZF99"))

    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        document_id = upload_one(h)
        process(h, tenant_id, document_id)
        monkeypatch.setattr(h.app.state.services.exclude_document, "execute", rejected)
        h.app.state  # noqa: B018 - la app sigue viva
        response = h.post(f"/api/documents/{document_id}/exclude")

    assert response.status_code == 500
    assert response.json()["type"] == "/problemas/error-interno"
    assert "Construcciones Ruiz" not in captured_logs.getvalue()
