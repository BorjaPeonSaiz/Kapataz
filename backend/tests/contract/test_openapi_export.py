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


@pytest.mark.infra("contrato OpenAPI publicado (ADR-002)")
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
    ("post", "/api/documents/photos"),
    ("get", "/api/documents/photos/notice"),
    ("get", "/api/documents"),
    ("get", "/api/documents/events"),
    ("get", "/api/documents/{document_id}"),
    ("delete", "/api/documents/{document_id}"),
    ("get", "/api/documents/{document_id}/file"),
    ("get", "/api/documents/{document_id}/customer-candidates"),
    ("get", "/api/documents/{document_id}/supplier-candidates"),
    ("put", "/api/documents/{document_id}/extraction"),
    ("post", "/api/documents/{document_id}/approve"),
    ("post", "/api/documents/{document_id}/exclude"),
    ("post", "/api/documents/{document_id}/reopen"),
    ("post", "/api/documents/{document_id}/retry"),
    ("post", "/api/documents/{document_id}/reclassify"),
}


_PENDING_ACTION_ROUTES = {
    ("get", "/api/pending-actions/{pending_action_id}"),
    ("post", "/api/pending-actions/{pending_action_id}/confirm"),
    ("post", "/api/pending-actions/{pending_action_id}/discard"),
}


_CONVERSATION_ROUTES = {
    ("get", "/api/conversations"),
    ("get", "/api/conversations/{conversation_id}"),
    ("delete", "/api/conversations/{conversation_id}"),
}


_QUOTE_ROUTES = {
    ("get", "/api/quotes"),
    ("post", "/api/quotes"),
    ("get", "/api/quotes/{quote_id}"),
    ("get", "/api/quotes/{quote_id}/versions/{version}"),
    ("get", "/api/quotes/{quote_id}/pdf"),
    ("get", "/api/quotes/{quote_id}/send-summary"),
    ("put", "/api/quotes/{quote_id}/draft"),
    ("post", "/api/quotes/{quote_id}/send"),
    ("post", "/api/quotes/{quote_id}/revise"),
    ("post", "/api/quotes/{quote_id}/accept"),
    ("post", "/api/quotes/{quote_id}/reject"),
    ("post", "/api/quotes/{quote_id}/discard-version"),
    ("post", "/api/quotes/{quote_id}/duplicate"),
    ("get", "/api/catalog-items"),
    ("post", "/api/catalog-items"),
    ("put", "/api/catalog-items/{item_id}"),
    ("post", "/api/catalog-items/{item_id}/archive"),
    ("post", "/api/catalog-items/{item_id}/restore"),
    ("get", "/api/catalog-items/suggestions"),
    ("post", "/api/catalog-items/suggestions/accept"),
    ("post", "/api/catalog-items/suggestions/dismiss"),
    ("get", "/api/customers"),
    ("post", "/api/customers"),
    ("get", "/api/prices/usual"),
    ("get", "/api/prices/proposal"),
}


_BILLING_ROUTES = {
    ("put", "/api/auth/space"),
    ("delete", "/api/auth/space"),
    ("get", "/api/professional"),
    ("put", "/api/professional"),
    ("get", "/api/customers/{customer_id}"),
    ("put", "/api/customers/{customer_id}"),
    ("post", "/api/invoices"),
    ("post", "/api/quotes/{quote_id}/invoices"),
    ("get", "/api/quotes/{quote_id}/billing"),
    ("post", "/api/quotes/{quote_id}/close-billing"),
    ("get", "/api/invoices"),
    ("get", "/api/invoices/overdue"),
    ("get", "/api/invoices/export"),
    ("get", "/api/invoices/export/summary"),
    ("get", "/api/invoices/{invoice_id}"),
    ("post", "/api/invoices/{invoice_id}/payments"),
    ("post", "/api/invoices/{invoice_id}/payments/{payment_id}/void"),
    ("get", "/api/invoices/{invoice_id}/claim"),
    ("get", "/api/invoices/{invoice_id}/history"),
    ("get", "/api/invoices/{invoice_id}/pdf"),
    ("get", "/api/invoices/{invoice_id}/corrections"),
    ("post", "/api/invoices/{invoice_id}/corrections"),
    ("post", "/api/invoices/{invoice_id}/overbilling-corrections"),
    ("put", "/api/invoices/{invoice_id}/corrective-draft"),
    ("put", "/api/invoices/{invoice_id}/draft"),
    ("delete", "/api/invoices/{invoice_id}"),
    ("get", "/api/invoices/{invoice_id}/issue-summary"),
    ("post", "/api/invoices/{invoice_id}/issue"),
}

# Voz (Bloque 9, docs/09 §2).
_VOICE_ROUTES = {
    ("post", "/api/transcriptions"),
    ("get", "/api/transcriptions/{transcription_id}"),
    ("delete", "/api/transcriptions/{transcription_id}"),
}


# Compras (Bloque 9b, docs/10 §2) y la ficha del proveedor (Bloque 10, docs/11 §6.3).
_PURCHASE_ROUTES = {
    ("get", "/api/purchases"),
    ("get", "/api/suppliers"),
    ("get", "/api/suppliers/{supplier_id}"),
    ("put", "/api/suppliers/{supplier_id}"),
    ("delete", "/api/suppliers/{supplier_id}"),
    ("post", "/api/suppliers/{supplier_id}/merge"),
}


# Cuenta (Bloque 10, docs/11 §2).
_ACCOUNT_ROUTES = {
    ("put", "/api/auth/ai-notice"),
    ("get", "/api/usage"),
    ("get", "/api/auth/registration"),
    ("get", "/api/auth/support"),
    ("post", "/api/auth/request-password-reset"),
    ("post", "/api/auth/reset-password"),
    ("put", "/api/auth/password"),
    ("post", "/api/auth/login/second-factor"),
    ("get", "/api/auth/second-factor"),
    ("post", "/api/auth/second-factor/setup"),
    ("post", "/api/auth/second-factor/activate"),
    ("post", "/api/auth/second-factor/recovery-codes"),
    ("post", "/api/auth/second-factor/disable"),
    ("get", "/api/auth/sessions"),
    ("post", "/api/auth/space"),
    ("delete", "/api/auth/sessions/{session_id}"),
    ("post", "/api/auth/sessions/close-others"),
}


def _schema():
    return json.loads(_tool().OPENAPI_PATH.read_text(encoding="utf-8"))


@pytest.mark.infra("contrato OpenAPI publicado (ADR-002)")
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
    assert published == (
        {(m, p) for m, p in _DOCUMENT_ROUTES}
        | {(m, p) for p in _BLOCK_1_PATHS for m in paths[p]}
        | _CONVERSATION_ROUTES
        | _PENDING_ACTION_ROUTES
        | _QUOTE_ROUTES
        | _BILLING_ROUTES
        | _VOICE_ROUTES
        | _PURCHASE_ROUTES
        | _ACCOUNT_ROUTES
    )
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


@pytest.mark.req("RF-IN-05")
@pytest.mark.req("RF-IN-06")
def test_el_resumen_del_listado_publica_el_numero_de_motivos_de_revision():
    schemas = _schema()["components"]["schemas"]
    for name in ("DocumentSummaryOut", "DocumentDetailOut"):
        count = schemas[name]["properties"]["review_reason_count"]
        assert count["type"] == "integer", name
        assert count["minimum"] == 0, name
        assert "review_reason_count" in schemas[name]["required"], name


@pytest.mark.req("RF-IN-07")
def test_el_duplicado_al_subir_trae_la_fecha_del_documento_que_ya_estaba():
    duplicate = _schema()["components"]["schemas"]["AlreadyImportedOut"]
    assert duplicate["properties"]["existing_uploaded_at"] == {
        "type": "string",
        "format": "date-time",
        "title": "Existing Uploaded At",
    }
    assert {"existing_document_id", "existing_uploaded_at"} <= set(duplicate["required"])


@pytest.mark.req("RF-IN-01")
def test_los_ficheros_de_la_subida_se_publican_como_binarios():
    schema = _schema()
    body = schema["paths"]["/api/documents"]["post"]["requestBody"]["content"][
        "multipart/form-data"
    ]["schema"]
    name = body["$ref"].rsplit("/", 1)[-1]
    files = schema["components"]["schemas"][name]["properties"]["files"]
    assert files["type"] == "array"
    assert files["items"]["type"] == "string"
    # openapi-typescript solo lo tipa como fichero con format: binary.
    assert files["items"]["format"] == "binary"


@pytest.mark.req("RF-IN-06")
def test_el_409_de_aprobar_publica_los_motivos_pendientes_como_extension():
    schema = _schema()
    schemas = schema["components"]["schemas"]
    conflict = schema["paths"]["/api/documents/{document_id}/approve"]["post"]["responses"]["409"]
    assert conflict["content"]["application/problem+json"]["schema"] == {
        "anyOf": [
            {"$ref": "#/components/schemas/ApprovalBlockedProblem"},
            {"$ref": "#/components/schemas/Problem"},
        ]
    }
    blocked = schemas["ApprovalBlockedProblem"]
    assert blocked["properties"]["type"]["const"] == "/problemas/aprobacion-bloqueada"
    assert blocked["properties"]["status"]["const"] == 409
    assert {"type", "title", "status", "pending_reasons"} <= set(blocked["required"])
    pending = blocked["properties"]["pending_reasons"]
    assert pending["items"] == {"$ref": "#/components/schemas/PendingReasonOut"}
    reason = schemas["PendingReasonOut"]
    assert set(reason["required"]) == {"code", "severity", "field"}
    assert "total_no_cuadra" in reason["properties"]["code"]["enum"]
    assert reason["properties"]["severity"]["enum"] == [
        "blocking",
        "needs_acknowledgment",
        "informative",
    ]
    # El resto de rutas siguen con el Problem de siempre.
    other = schema["paths"]["/api/documents/{document_id}/exclude"]["post"]["responses"]["409"]
    assert other["content"]["application/problem+json"]["schema"] == {
        "$ref": "#/components/schemas/Problem"
    }


@pytest.mark.req("RN-04")
@pytest.mark.req("RN-10")
def test_contrato_de_las_propuestas_del_agente():
    schema = _schema()
    for method, path in _PENDING_ACTION_ROUTES:
        operation = schema["paths"][path][method]
        responses = operation["responses"]
        assert responses["200"]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/PendingActionOut"
        }
        # Sin sesión, CSRF o suscripción, inexistente o de otra cuenta, y conflicto de estado.
        # Leerla no cambia nada: sin CSRF, suscripción ni conflicto.
        statuses = ("401", "404", "422") if method == "get" else ("401", "403", "404", "409", "422")
        for status in statuses:
            assert set(responses[status]["content"]) == {"application/problem+json"}, status
        assert "requestBody" not in operation
    out = schema["components"]["schemas"]["PendingActionOut"]
    assert "payload" not in out["properties"]
    assert "signature" not in out["properties"]


@pytest.mark.req("RF-CO-03")
@pytest.mark.req("RF-CO-07")
@pytest.mark.req("RF-UC-01")
@pytest.mark.req("RF-PR-03")
def test_el_flujo_del_chat_publica_sus_eventos_y_sus_datos():
    schema = _schema()
    stream = schema["paths"]["/api/chat"]["post"]["responses"]["200"]["content"][
        "text/event-stream"
    ]["schema"]
    events = {
        option["properties"]["event"]["const"]: option["properties"]["data"]["contentSchema"]
        for option in stream["oneOf"]
    }
    assert set(events) == {
        "conversation",
        "tool",
        "step",
        "proposal",
        "token",
        "sources",
        "usage",
        "done",
        "error",
    }
    components = schema["components"]["schemas"]
    for event, model in {
        "step": "ChatStepOut",
        "proposal": "PendingActionOut",
        "sources": "ChatSourcesOut",
        "usage": "ChatUsageOut",
        "error": "ChatErrorOut",
    }.items():
        # En línea y sin $ref: schemathesis no lo resuelve dentro de contentSchema.
        assert "$ref" not in json.dumps(events[event])
        assert events[event]["title"] == model
        assert set(events[event]["properties"]) == set(components[model]["properties"])
    assert "ChatEntityOut" in components
    assert components["ChatErrorOut"]["properties"]["code"]["enum"] == [
        "limit_reached",
        "unavailable",
        "other",
    ]


@pytest.mark.req("RF-PR-04")
@pytest.mark.req("RN-10")
def test_contrato_de_presupuestos_publica_sus_errores():
    paths = _schema()["paths"]
    for method, path in _QUOTE_ROUTES:
        responses = paths[path][method]["responses"]
        errors = {
            status: r.get("content", {}) for status, r in responses.items() if status >= "400"
        }
        assert "401" in errors, (method, path)
        assert all(set(c) == {"application/problem+json"} for c in errors.values()), (method, path)
        # Lo que va por id responde 404 si no es de la cuenta (RN-10).
        if "{quote_id}" in path or "{item_id}" in path:
            assert "404" in errors, (method, path)
        # Las escrituras pasan por CSRF y por la suscripción: 403.
        if method != "get":
            assert "403" in errors, (method, path)


@pytest.mark.req("RF-PR-08")
def test_el_422_de_enviar_publica_lo_que_falta_como_extension():
    schema = _schema()
    unprocessable = schema["paths"]["/api/quotes/{quote_id}/send"]["post"]["responses"]["422"]
    refs = unprocessable["content"]["application/problem+json"]["schema"]["anyOf"]
    assert {"$ref": "#/components/schemas/MissingSendDataProblem"} in refs
    missing = schema["components"]["schemas"]["MissingSendDataProblem"]
    assert missing["properties"]["type"]["const"] == "/problemas/faltan-datos-para-enviar"
    assert "missing" in missing["required"]


_INVOICE = "/api/invoices/{invoice_id}"


@pytest.mark.req("RF-FA-02")
@pytest.mark.parametrize(
    ("path", "status", "problem", "extension"),
    [
        ("/api/invoices/{invoice_id}/issue", "409", "IssueSummaryOutdatedProblem", "summary"),
        ("/api/invoices/{invoice_id}/issue", "422", "MissingIssueDataProblem", "missing"),
        ("/api/quotes/{quote_id}/invoices", "409", "PhaseNotAvailableProblem", "reason"),
        ("/api/quotes/{quote_id}/close-billing", "409", "PhaseNotAvailableProblem", "reason"),
        (f"{_INVOICE}/payments", "409", "PaymentExceedsPendingProblem", "pending"),
        (f"{_INVOICE}/payments", "409", "RefundExceedsOverpaidProblem", "refundable"),
        (f"{_INVOICE}/payments", "409", "InvoiceSubstitutedProblem", "substituted_by"),
        (f"{_INVOICE}/corrections", "409", "CorrectionNotAvailableProblem", "reason"),
        (f"{_INVOICE}/corrections", "409", "CorrectionNotAvailableProblem", "extra_vat"),
    ],
)
def test_los_problemas_de_facturas_publican_su_extension(path, status, problem, extension):
    schema = _schema()
    response = schema["paths"][path]["post"]["responses"][status]
    refs = response["content"]["application/problem+json"]["schema"]["anyOf"]
    assert {"$ref": f"#/components/schemas/{problem}"} in refs
    assert extension in schema["components"]["schemas"][problem]["required"]


@pytest.mark.req("RN-01")
def test_contrato_de_presupuestos_y_facturas_no_publica_importes_como_numeros():
    schemas = _schema()["components"]["schemas"]
    names = (
        "QuoteLineOut",
        "QuoteLineIn",
        "QuoteTotalsOut",
        "TaxRowOut",
        "QuoteSummaryOut",
        "QuoteVersionSummaryOut",
        "ReplacedProposalOut",
        "PriceSourceOut",
        "CatalogItemOut",
        "CatalogItemIn",
        "UsualPriceValueOut",
        "UsualPriceSampleOut",
        "InvoiceLineOut",
        "InvoiceLineIn",
        "InvoiceTotalsOut",
        "InvoiceTaxRowOut",
        "InvoiceGuaranteeOut",
        "InvoiceGuaranteeIn",
        "InvoiceOut",
        "InvoiceDraftIn",
        "InvoiceIssueIn",
        "PendingExcessOut",
        "FinalPhaseOut",
        "CorrectionProposalOut",
        "CorrectedInvoiceOut",
        "RemovedWorkOut",
        "QuoteAdvanceIn",
        "DoneLineIn",
        "QuoteBillingOut",
        "QuoteBillingInvoiceOut",
        "QuoteLineBillingOut",
        "IssueSummaryOut",
        "RectifiedInvoiceOut",
        "BalanceOut",
        "MovementOut",
        "MovementIn",
        "RelatedInvoiceOut",
        "InvoiceSummaryOut",
        "OverdueOut",
        "ClaimOut",
        "CorrectableLineOut",
        "CorrectionOptionsOut",
        "CorrectLineIn",
        "CorrectAmountIn",
        "PaymentExceedsPendingProblem",
        "RefundExceedsOverpaidProblem",
        "CorrectionNotAvailableProblem",
    )
    money_fields = {
        "unit_price",
        "amount",
        "base",
        "tax",
        "total",
        "min",
        "max",
        "median",
        "reference_price",
        "quantity",
        "discount_pct",
        "rate",
        "works_rate",
        "material_share_pct",
        "withholding",
        "withholding_pct",
        "amount_due",
        "rate_pct",
        "gross_amount",
        "accepted_excess",
        "pending",
        "excess",
        "service_base",
        "prior_base",
        "extra_vat",
        "quoted_base",
        "realized_base",
        "quoted",
        "invoiced",
        "difference",
        "certified",
        "remaining",
        "collectible",
        "paid",
        "refundable",
        "due_now",
        "overdue",
    }
    numeric = sorted(
        f"{name}.{field}"
        for name in names
        for field, spec in schemas[name].get("properties", {}).items()
        if field in money_fields and _is_number(spec)
    )
    assert numeric == []


@pytest.mark.req("RF-CF-04")
def test_contrato_publica_el_409_de_espacio_cambiado_en_toda_escritura():
    # Lo comprueba la autenticación, no cada ruta: una escritura nueva no puede
    # quedarse sin publicarlo. Las rutas de la cuenta no comparan el espacio.
    missing = sorted(
        (method, path)
        for path, operations in _schema()["paths"].items()
        if not path.startswith("/api/auth/")
        for method, operation in operations.items()
        if method != "get" and "409" not in operation["responses"]
    )
    assert missing == []


@pytest.mark.req("RF-VO-02")
def test_contrato_publica_la_subida_de_audio_como_wav():
    upload = _schema()["paths"]["/api/transcriptions"]["post"]
    assert set(upload["requestBody"]["content"]) == {"audio/wav"}
    assert {"202", "409", "413", "415", "422", "429"} <= set(upload["responses"])
