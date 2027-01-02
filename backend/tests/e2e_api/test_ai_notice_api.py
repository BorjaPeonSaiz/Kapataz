"""El aviso de IA: sin aceptarlo no se envía nada a la IA (RNF-01, S6-13, ``docs/11`` §4.1)."""

import asyncio
import json
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from kapataz.application.ports.ingestion import InterpretationFailedError
from kapataz.domain.accounts.ai_notice import AI_NOTICE_VERSION, AiNoticeAcceptance
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.documents.source_document import FailureReason
from kapataz.domain.speech.wav import wav_bytes
from tests.demo_support import enter_demo
from tests.documents_api_support import jpeg_bytes, log_in, pdf_bytes, process, upload_one
from tests.support import START, Harness, harness

pytestmark = pytest.mark.req("RNF-01")

EMAIL = "ana@example.com"
PATH = "/api/auth/ai-notice"
OPENAPI_PATH = Path(__file__).resolve().parents[3] / "docs" / "api" / "openapi.json"


def _new_user(h: Harness, email: str = EMAIL) -> dict[str, Any]:
    """Una sesión de quien todavía no ha aceptado el aviso."""
    h.register_and_verify(email)
    assert h.log_in(email, ai_notice=False).status_code == 204
    return _me(h)


def _me(h: Harness) -> dict[str, Any]:
    me: dict[str, Any] = h.client.get("/api/auth/me").json()
    return me


def _set_accepted(h: Harness, me: dict[str, Any], version: str | None) -> None:
    """Deja al usuario con esa versión aceptada, o con ninguna."""
    users = h.memory_uow.state.users
    user_id = UserId(UUID(me["user_id"]))
    accepted = None if version is None else AiNoticeAcceptance(version, START)
    users[user_id] = replace(users[user_id], ai_notice=accepted)


def _assert_problem(response: Any, status: int, slug: str) -> None:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == f"/problemas/{slug}"


def _photos(h: Harness) -> Any:
    return h.client.post(
        "/api/documents/photos",
        files=[("photos", ("hoja.jpg", jpeg_bytes(), "image/jpeg"))],
        headers=h.write_headers(),
    )


def _audio(h: Harness) -> Any:
    return h.client.post(
        "/api/transcriptions",
        content=wav_bytes(b"\x01\x00" * 32_000),
        headers={**h.write_headers(), "content-type": "audio/wav"},
    )


# Todo lo que acaba en Claude o en la transcripción.
AI_ROUTES: dict[str, Callable[[Harness], Any]] = {
    "POST /api/chat": lambda h: h.post("/api/chat", {"message": "¿Cuánto me debe Ana?"}),
    "POST /api/transcriptions": _audio,
    "POST /api/documents": lambda h: h.upload(("Factura.pdf", pdf_bytes())),
    "POST /api/documents/photos": _photos,
    "POST /api/documents/{document_id}/retry": lambda h: h.post(f"/api/documents/{uuid4()}/retry"),
    "POST /api/documents/{document_id}/reclassify": lambda h: h.post(
        f"/api/documents/{uuid4()}/reclassify", {"kind": "factura"}
    ),
}

# Las demás escrituras: ni llaman a la IA ni dejan en la cola algo que la llame.
NO_AI_ROUTES = {
    "POST /api/auth/register",
    "POST /api/auth/verify-email",
    "POST /api/auth/request-password-reset",
    "POST /api/auth/reset-password",
    "PUT /api/auth/password",
    "POST /api/auth/login",
    "POST /api/auth/login/second-factor",
    "POST /api/auth/second-factor/setup",
    "POST /api/auth/second-factor/activate",
    "POST /api/auth/second-factor/recovery-codes",
    "POST /api/auth/second-factor/disable",
    "DELETE /api/conversations/{conversation_id}",
    "DELETE /api/auth/sessions/{session_id}",
    "POST /api/auth/sessions/close-others",
    "POST /api/auth/logout",
    "PUT /api/auth/space",
    "POST /api/auth/space",
    "DELETE /api/auth/space",
    "PUT /api/auth/ai-notice",
    "PUT /api/documents/{document_id}/extraction",
    "POST /api/documents/{document_id}/approve",
    "POST /api/documents/{document_id}/exclude",
    "POST /api/documents/{document_id}/reopen",
    "DELETE /api/documents/{document_id}",
    "POST /api/pending-actions/{pending_action_id}/confirm",
    "POST /api/pending-actions/{pending_action_id}/discard",
    "POST /api/quotes",
    "PUT /api/quotes/{quote_id}/draft",
    "POST /api/quotes/{quote_id}/send",
    "POST /api/quotes/{quote_id}/revise",
    "POST /api/quotes/{quote_id}/accept",
    "POST /api/quotes/{quote_id}/reject",
    "POST /api/quotes/{quote_id}/discard-version",
    "POST /api/quotes/{quote_id}/duplicate",
    "POST /api/catalog-items",
    "POST /api/catalog-items/suggestions/accept",
    "POST /api/catalog-items/suggestions/dismiss",
    "PUT /api/catalog-items/{item_id}",
    "POST /api/catalog-items/{item_id}/archive",
    "POST /api/catalog-items/{item_id}/restore",
    "POST /api/customers",
    "PUT /api/customers/{customer_id}",
    "PUT /api/suppliers/{supplier_id}",
    "DELETE /api/suppliers/{supplier_id}",
    "POST /api/suppliers/{supplier_id}/merge",
    "PUT /api/professional",
    "POST /api/invoices",
    "POST /api/quotes/{quote_id}/invoices",
    "POST /api/quotes/{quote_id}/close-billing",
    "DELETE /api/invoices/{invoice_id}",
    "PUT /api/invoices/{invoice_id}/draft",
    "POST /api/invoices/{invoice_id}/issue",
    "POST /api/invoices/{invoice_id}/payments",
    "POST /api/invoices/{invoice_id}/payments/{payment_id}/void",
    "POST /api/invoices/{invoice_id}/corrections",
    "POST /api/invoices/{invoice_id}/overbilling-corrections",
    "PUT /api/invoices/{invoice_id}/corrective-draft",
    "DELETE /api/transcriptions/{transcription_id}",
}


def test_toda_escritura_dice_si_usa_la_ia():
    # Una ruta nueva falla aquí hasta decidir si espera al aviso (S10-28).
    schema = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))
    writes = {
        f"{method.upper()} {path}"
        for path, operations in schema["paths"].items()
        for method in operations
        if method in {"post", "put", "patch", "delete"}
    }
    assert not AI_ROUTES.keys() & NO_AI_ROUTES
    assert writes == AI_ROUTES.keys() | NO_AI_ROUTES


@pytest.mark.req("RN-11")
@pytest.mark.parametrize("use_ai", AI_ROUTES.values(), ids=AI_ROUTES.keys())
@pytest.mark.parametrize("accepted", [None, "2020-01-01"], ids=["ninguna", "version vieja"])
def test_sin_aceptar_el_aviso_vigente_no_se_usa_la_ia(use_ai, accepted):
    with harness() as h:
        me = _new_user(h)
        _set_accepted(h, me, accepted)
        response = use_ai(h)
        after = _me(h)
        documents = h.client.get("/api/documents").json()["items"]

        _assert_problem(response, 403, "aviso-de-ia-pendiente")
        assert after["ai_notice"]["pending"] is True
        assert documents == []
        assert h.llm.received == []  # type: ignore[attr-defined]


def test_reintentar_un_documento_fallido_espera_al_aviso():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        me = _me(h)
        document_id = upload_one(h)
        process(
            h, tenant_id, document_id, InterpretationFailedError(FailureReason.INVALID_EXTRACTION)
        )
        _set_accepted(h, me, "2020-01-01")
        blocked = h.post(f"/api/documents/{document_id}/retry")
        status = h.client.get(f"/api/documents/{document_id}").json()["status"]

    _assert_problem(blocked, 403, "aviso-de-ia-pendiente")
    assert status == "failed"


def test_aceptarlo_abre_la_ia_y_guarda_la_version_y_la_fecha_una_vez():
    with harness() as h:
        before = _new_user(h)
        accepted = h.put(PATH, {"version": AI_NOTICE_VERSION})
        h.clock.advance(timedelta(days=3))
        again = h.put(PATH, {"version": AI_NOTICE_VERSION})
        chat = h.post("/api/chat", {"message": "hola"})
        after = _me(h)

    assert before["ai_notice"] == {
        "version": AI_NOTICE_VERSION,
        "pending": True,
        "accepted_version": None,
        "accepted_at": None,
    }
    assert accepted.status_code == again.status_code == 200
    assert accepted.json() == after
    assert after["ai_notice"]["pending"] is False
    assert after["ai_notice"]["accepted_version"] == AI_NOTICE_VERSION
    assert after["ai_notice"]["accepted_at"] == START.isoformat().replace("+00:00", "Z")
    assert chat.status_code == 200


def test_una_pestana_con_el_texto_viejo_no_acepta_el_nuevo():
    with harness() as h:
        _new_user(h)
        response = h.put(PATH, {"version": "2020-01-01"})
        after = _me(h)

    _assert_problem(response, 409, "aviso-de-ia-cambiado")
    assert after["ai_notice"]["pending"] is True


def test_quien_acepto_una_version_anterior_acepta_la_nueva():
    with harness() as h:
        me = _new_user(h)
        _set_accepted(h, me, "2020-01-01")
        h.clock.advance(timedelta(days=3))
        after = h.put(PATH, {"version": AI_NOTICE_VERSION}).json()["ai_notice"]

    assert (after["pending"], after["accepted_version"]) == (False, AI_NOTICE_VERSION)
    assert not after["accepted_at"].startswith(START.date().isoformat())


@pytest.mark.req("RF-CF-04")
def test_vale_tambien_en_la_demostracion():
    with harness() as h:
        me = _new_user(h)
        enter_demo(h, TenantId(UUID(me["tenant_id"])))
        blocked = h.post("/api/chat", {"message": "hola"})
        h.put(PATH, {"version": AI_NOTICE_VERSION})
        inside = h.post("/api/chat", {"message": "hola"})
        h.put("/api/auth/space", {"space": "own"})
        h.space = "own"
        outside = _me(h)

    _assert_problem(blocked, 403, "aviso-de-ia-pendiente")
    assert inside.status_code == 200
    assert outside["ai_notice"]["pending"] is False


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_aceptarlo_no_cambia_nada_de_otro_usuario():
    with harness() as h:
        _new_user(h, "otra@example.com")
        h.post("/api/auth/logout")
        _new_user(h)
        h.put(PATH, {"version": AI_NOTICE_VERSION})
        h.post("/api/auth/logout")
        h.log_in("otra@example.com", ai_notice=False)
        other = _me(h)

    assert other["ai_notice"]["pending"] is True


def test_sin_sesion_responde_401():
    with harness() as h:
        _assert_problem(h.put(PATH, {"version": AI_NOTICE_VERSION}), 401, "no-autenticado")


def test_lo_que_no_usa_la_ia_no_espera_al_aviso():
    with harness() as h:
        _new_user(h)
        created = h.post("/api/customers", {"name": "Cliente Uno"})
        usage = h.client.get("/api/usage")

    assert created.status_code == 201
    assert usage.status_code == 200


def test_el_repositorio_en_memoria_conserva_la_primera_fecha():
    # Dos pestañas que aceptan a la vez: gana la primera, como en SQL.
    with harness() as h:
        me = _new_user(h)
        user_id = UserId(UUID(me["user_id"]))

        async def accept(at) -> None:
            async with h.uow_factory() as uow:
                await uow.accounts.accept_ai_notice(
                    user_id, AiNoticeAcceptance(AI_NOTICE_VERSION, at)
                )
                await uow.commit()

        asyncio.run(accept(START))
        asyncio.run(accept(START + timedelta(hours=1)))
        kept = h.memory_uow.state.users[user_id].ai_notice

    assert kept == AiNoticeAcceptance(AI_NOTICE_VERSION, START)
