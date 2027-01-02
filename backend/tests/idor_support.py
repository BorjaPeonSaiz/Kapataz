"""Recorre ``openapi.json`` con recursos de otra cuenta (ADR-024, T-01).

Lo usan ``tests/security/test_a01_idor_todas_las_rutas.py`` (en memoria) y su
par con PostgreSQL. La lista de rutas sale del contrato: una ruta nueva con un
identificador que aquí no se sabe crear hace fallar la prueba, no se la salta.
"""

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from kapataz.application.ports.agent import MessageRole
from kapataz.application.ports.ingestion import ExtractedDocument
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.assistant.ids import ConversationId
from kapataz.domain.speech.wav import wav_bytes
from tests.demo_support import enter_demo
from tests.documents_api_support import log_in, model_supplier_extraction, process, upload_one
from tests.invoices_api_support import (
    BLIND_CONFIRMATION,
    LINE,
    accepted_quote,
    issue,
    new_customer,
    ok,
    ready_draft,
    save_issuer,
)
from tests.support import Harness

OPENAPI = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"
METHODS = frozenset({"get", "post", "put", "patch", "delete"})

# Lo que se puede llamar sin sesión. Añadir una ruta aquí es hacerla pública.
PUBLIC = frozenset(
    {
        ("get", "/api/health"),
        ("get", "/api/auth/csrf"),
        ("get", "/api/auth/registration"),
        ("get", "/api/auth/support"),
        ("post", "/api/auth/register"),
        ("post", "/api/auth/verify-email"),
        ("post", "/api/auth/request-password-reset"),
        ("post", "/api/auth/reset-password"),
        ("post", "/api/auth/login"),
        # Con la cookie de la entrada a medias, que no es una sesión.
        ("post", "/api/auth/login/second-factor"),
        ("post", "/api/auth/logout"),
    }
)

type Operation = tuple[str, str]
# Crea una propuesta del agente en la cuenta y del usuario de la sesión, y da su id.
type AddProposal = Callable[[Harness], UUID]


def operations() -> list[Operation]:
    spec = json.loads(OPENAPI.read_text(encoding="utf-8"))
    return [
        (method, path)
        for path, methods in spec["paths"].items()
        for method in methods
        if method in METHODS
    ]


def operations_with_ids() -> list[Operation]:
    return [(method, path) for method, path in operations() if "{" in path]


_LOCK = {"lock_version": 0}
_NIL = "00000000-0000-4000-8000-000000000000"

# Cuerpos válidos: con uno mal formado, el 422 taparía el 404.
_BODIES: dict[Operation, dict[str, Any]] = {
    ("put", "/api/documents/{document_id}/extraction"): {"number": "2026-1"},
    ("post", "/api/documents/{document_id}/approve"): {},
    ("post", "/api/documents/{document_id}/reclassify"): {"kind": "factura_proveedor"},
    ("put", "/api/quotes/{quote_id}/draft"): _LOCK,
    ("post", "/api/quotes/{quote_id}/send"): _LOCK,
    ("post", "/api/quotes/{quote_id}/revise"): _LOCK,
    ("post", "/api/quotes/{quote_id}/accept"): _LOCK,
    ("post", "/api/quotes/{quote_id}/reject"): _LOCK,
    ("post", "/api/quotes/{quote_id}/discard-version"): _LOCK,
    ("post", "/api/quotes/{quote_id}/duplicate"): {},
    ("post", "/api/quotes/{quote_id}/invoices"): {"phase": "full"},
    ("post", "/api/quotes/{quote_id}/close-billing"): {**_LOCK, "final_draft_id": _NIL},
    ("put", "/api/catalog-items/{item_id}"): {
        "concept": "Cambiado",
        "unit": "ud",
        "reference_price": "1.00",
    },
    ("put", "/api/customers/{customer_id}"): {
        **_LOCK,
        "name": "Cambiado",
        "tax_id": None,
        "address": None,
    },
    ("put", "/api/suppliers/{supplier_id}"): {
        **_LOCK,
        "name": "Cambiado",
        "tax_id": None,
        "address": None,
    },
    ("post", "/api/suppliers/{supplier_id}/merge"): {
        **_LOCK,
        "absorbed_id": _NIL,
        "absorbed_lock_version": 0,
    },
    ("put", "/api/invoices/{invoice_id}/draft"): {
        **_LOCK,
        "customer_id": _NIL,
        "description": "Cambiada",
        "lines": [LINE],
        "recipient_type": "business",
        "dwelling_over_two_years": None,
        "reverse_charge": False,
        "withholding_pct": None,
        "guarantee": None,
        "operation_date": None,
        "due_date": None,
    },
    ("post", "/api/invoices/{invoice_id}/issue"): BLIND_CONFIRMATION,
    ("post", "/api/invoices/{invoice_id}/payments"): {
        "kind": "payment",
        "amount": "10.00",
        "paid_at": "2026-11-12",
        "method": "transfer",
    },
    ("post", "/api/invoices/{invoice_id}/corrections"): {"cause": "not_due"},
    ("post", "/api/invoices/{invoice_id}/overbilling-corrections"): _LOCK,
    ("put", "/api/invoices/{invoice_id}/corrective-draft"): {
        **_LOCK,
        "reason": "Cambiada",
        "description": None,
    },
}
_QUERIES = {
    ("delete", "/api/invoices/{invoice_id}"): "?lock_version=0",
    ("delete", "/api/suppliers/{supplier_id}"): "?lock_version=0",
}


@dataclass(frozen=True)
class Resources:
    """Un recurso de cada clase de la cuenta propia y, las facturas, de su demostración."""

    own: dict[str, str]
    demo: dict[str, str]

    def path(self, operation: Operation) -> str:
        ids = self.demo if self.in_demo(operation) else self.own
        return operation[1].format(**ids) + _QUERIES.get(operation, "")

    @staticmethod
    def in_demo(operation: Operation) -> bool:
        return "{invoice_id}" in operation[1]


def create_resources(h: Harness, email: str, add_proposal: AddProposal) -> Resources:
    """Entra con una cuenta nueva y la llena. Deja la sesión en la cuenta propia."""
    tenant_id = log_in(h, email)
    # Otra sesión de la dueña, en otro dispositivo, que sigue abierta.
    [other] = ok(h.client.get("/api/auth/sessions"))["items"]
    h.client.cookies.clear()
    assert h.log_in(email).status_code == 204
    save_issuer(h)
    document_id = upload_one(h)
    process(h, tenant_id, document_id)
    item = {"concept": "Punto de luz", "unit": "ud", "reference_price": "24.50"}
    transcription = h.client.post(
        "/api/transcriptions",
        content=wav_bytes(b"\x01\x00" * 32_000),
        headers={**h.write_headers(), "content-type": "audio/wav"},
    )
    own = {
        "conversation_id": str(add_conversation(h)),
        "document_id": document_id,
        "customer_id": new_customer(h),
        "quote_id": accepted_quote(h, customer=new_customer(h, tax_id=None))["id"],
        "version": "1",
        "item_id": ok(h.post("/api/catalog-items", item), 201)["id"],
        "transcription_id": ok(transcription, 202)["id"],
        "pending_action_id": str(add_proposal(h)),
        "session_id": other["id"],
        "supplier_id": bought_from_supplier(h, tenant_id),
    }
    # Hasta la fase de facturación real solo se emite en la demostración (ADR-012).
    enter_demo(h, tenant_id)
    save_issuer(h)
    invoice = issue(h, ready_draft(h)["id"])
    payments = f"/api/invoices/{invoice['id']}/payments"
    paid = ok(h.post(payments, _BODIES["post", "/api/invoices/{invoice_id}/payments"]), 201)
    demo = {"invoice_id": invoice["id"], "payment_id": paid["settlement"]["movements"][0]["id"]}
    switch_space(h, "own")
    return Resources(own=own, demo=demo)


def bought_from_supplier(h: Harness, tenant_id: TenantId) -> str:
    """El proveedor de una compra aprobada."""
    document_id = upload_one(h)
    process(h, tenant_id, document_id, outcome=ExtractedDocument(model_supplier_extraction()))
    # La clase, elegida: «Mis datos» puede tener otro NIF que el destinatario.
    extracted = ok(h.client.get(f"/api/documents/{document_id}"))["extraction"]["values"]
    chosen = {**extracted, "kind": "factura_proveedor"}
    ok(h.put(f"/api/documents/{document_id}/extraction", chosen))
    return str(ok(h.post(f"/api/documents/{document_id}/approve", {}))["supplier"]["id"])


def add_conversation(h: Harness, text: str = "¿Cuánto me debe Ana Gil?") -> ConversationId:
    """Una conversación de la sesión, con un mensaje y sin propuestas."""
    me = ok(h.client.get("/api/auth/me"))
    tenant_id, user_id = TenantId(UUID(me["tenant_id"])), UserId(UUID(me["user_id"]))
    conversation_id = ConversationId(uuid4())
    at = h.clock.now()

    async def write() -> None:
        await h.agent_store.create(tenant_id, user_id, conversation_id, at=at)
        await h.agent_store.append(
            tenant_id,
            conversation_id,
            role=MessageRole.USER,
            content=text,
            agent_run_id=None,
            at=at,
        )

    asyncio.run(write())
    return conversation_id


def switch_space(h: Harness, space: str) -> None:
    ok(h.put("/api/auth/space", {"space": space}))
    h.space = None if space == "own" else space


def call(h: Harness, operation: Operation, path: str) -> Any:
    method, _ = operation
    return h.client.request(
        method.upper(), path, json=_BODIES.get(operation), headers=h.write_headers()
    )


def assert_foreign_ids_do_not_exist(h: Harness, resources: Resources, stranger: str) -> None:
    """Con otra cuenta, cada ruta con un identificador ajeno responde 404."""
    assert h.post("/api/auth/logout").status_code == 204
    # Las facturas, desde su propia demostración: fuera de ella, emitir es un 403.
    enter_demo(h, log_in(h, stranger))
    statuses = _call_all(h, resources)
    wrong = {operation: answer for operation, answer in statuses.items() if answer[0] != 404}
    assert not wrong, wrong


def assert_owner_finds_them(h: Harness, resources: Resources, owner: str) -> None:
    """El control: con los mismos identificadores y cuerpos, a su dueña no le responde 404 ni 422.

    Sin él, un identificador mal puesto daría un 404 que no prueba nada.
    """
    h.space = None
    assert h.post("/api/auth/logout").status_code == 204
    assert h.log_in(owner).status_code == 204
    statuses = _call_all(h, resources)
    # Su 404 es del borrador que va en el cuerpo: el presupuesto sí lo encuentra.
    status, problem = statuses.pop(("post", "/api/quotes/{quote_id}/close-billing"))
    assert (status, "factura-no-encontrada" in problem) == (404, True), problem
    # Lo mismo con el proveedor que se fusiona.
    status, problem = statuses.pop(("post", "/api/suppliers/{supplier_id}/merge"))
    assert (status, "proveedor-no-encontrado" in problem) == (422, True), problem
    wrong = {
        operation: answer
        for operation, answer in statuses.items()
        if answer[0] in {404, 422} or answer[0] >= 500
    }
    assert not wrong, wrong


def _call_all(h: Harness, resources: Resources) -> dict[Operation, tuple[int, str]]:
    """Cada ruta en su espacio, en el orden del contrato (leer va antes que borrar)."""
    statuses = {}
    for space in ("own", "demo"):
        switch_space(h, space)
        for operation in operations_with_ids():
            if Resources.in_demo(operation) == (space == "demo"):
                response = call(h, operation, resources.path(operation))
                statuses[operation] = (response.status_code, response.text[:200])
    return statuses
