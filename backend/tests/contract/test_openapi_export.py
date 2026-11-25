"""El contrato exportado en docs/api/openapi.json coincide con la app (ADR-002)."""

import importlib.util
import json
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools" / "export_openapi.py"


def _tool():
    spec = importlib.util.spec_from_file_location("export_openapi", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Sin req: comprueban el contrato publicado (ADR-002), no el comportamiento de un requisito.


def test_openapi_exportado_coincide_con_la_app():
    tool = _tool()
    expected = tool.render(tool.build_openapi_schema())
    exported = tool.OPENAPI_PATH.read_text(encoding="utf-8")
    assert exported == expected, (
        "docs/api/openapi.json está desactualizado: ejecuta "
        "`uv run python tools/export_openapi.py` desde backend/."
    )


_BLOCK_1_PATHS = {
    "/api/health",
    "/api/auth/csrf",
    "/api/auth/register",
    "/api/auth/verify-email",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
    "/api/chat",
}

_DOCUMENT_ROUTES = {
    ("post", "/api/documents"),
    ("get", "/api/documents"),
    ("get", "/api/documents/events"),
    ("get", "/api/documents/{document_id}"),
    ("get", "/api/documents/{document_id}/file"),
    ("get", "/api/documents/{document_id}/customer-candidates"),
    ("put", "/api/documents/{document_id}/extraction"),
    ("post", "/api/documents/{document_id}/approve"),
    ("post", "/api/documents/{document_id}/exclude"),
    ("post", "/api/documents/{document_id}/reopen"),
    ("post", "/api/documents/{document_id}/retry"),
    ("post", "/api/documents/{document_id}/reclassify"),
}


def _schema():
    return json.loads(_tool().OPENAPI_PATH.read_text(encoding="utf-8"))


def test_contrato_publica_las_rutas_del_bloque_1():
    schema = _schema()
    assert set(schema["paths"]) >= _BLOCK_1_PATHS
    assert "Problem" in schema["components"]["schemas"]
    chat_200 = schema["paths"]["/api/chat"]["post"]["responses"]["200"]
    assert set(chat_200["content"]) == {"text/event-stream"}
    login_401 = schema["paths"]["/api/auth/login"]["post"]["responses"]["401"]
    assert set(login_401["content"]) == {"application/problem+json"}


@pytest.mark.req("RF-IN-01")
@pytest.mark.req("RF-IN-06")
def test_contrato_publica_las_rutas_de_la_ingesta():
    schema = _schema()
    paths = schema["paths"]
    published = {(method, path) for path, operations in paths.items() for method in operations}
    assert published == {(m, p) for m, p in _DOCUMENT_ROUTES} | {
        (m, p) for p in _BLOCK_1_PATHS for m in paths[p]
    }
    content_of = {
        (method, path): {
            status: set(response.get("content", {}))
            for status, response in paths[path][method]["responses"].items()
        }
        for method, path in _DOCUMENT_ROUTES
    }
    for (method, path), responses in content_of.items():
        # Todo error de la ingesta es problem+json (RFC 9457); sin sesión, 401.
        assert "401" in responses, (method, path)
        errors = {status: types for status, types in responses.items() if status >= "400"}
        assert all(types == {"application/problem+json"} for types in errors.values()), (
            method,
            path,
        )
        # Lo que va por id de documento responde 404 si no es de la cuenta (RN-10).
        if "{document_id}" in path:
            assert "404" in responses, (method, path)
        # Las escrituras pasan por CSRF y por la suscripción: 403.
        if method != "get":
            assert "403" in responses, (method, path)
    assert content_of[("get", "/api/documents/events")]["200"] == {"text/event-stream"}
    assert content_of[("get", "/api/documents/{document_id}/file")]["200"] == {"application/pdf"}
    upload = paths["/api/documents"]["post"]["requestBody"]["content"]
    assert set(upload) == {"multipart/form-data"}


@pytest.mark.req("RN-01")
def test_contrato_de_la_ingesta_no_publica_importes_como_numeros():
    # Un número JSON se lee como float en el navegador: importes, cantidades y
    # porcentajes de la extracción viajan como cadenas decimales.
    schemas = _schema()["components"]["schemas"]
    numeric = sorted(
        f"{name}.{field}"
        for name in (
            "ExtractionValues",
            "PartyValues",
            "LineValues",
            "VatRowValues",
            "ReviewReasonOut",
        )
        if name in schemas
        for field, spec in schemas[name].get("properties", {}).items()
        if _is_number(spec)
    )
    assert "ExtractionValues" in schemas
    assert numeric == []


def _is_number(spec):
    if spec.get("type") in {"number", "integer"}:
        return True
    return any(_is_number(option) for option in spec.get("anyOf", ()))
