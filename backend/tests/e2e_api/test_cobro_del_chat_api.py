"""Cobro pedido en el chat, de punta a punta por la API (ADR-018, D5, ``docs/08`` §12.1).

Con ``FakeLlm`` guionizado y el doble en memoria: el modelo consulta lo
pendiente y propone el cobro; la API emite la tarjeta (evento ``proposal``) y
solo Confirmar lo apunta, con el actor «agente con confirmación». Un importe que
el usuario no ha escrito no llega a ninguna tarjeta (CA-FA-52). Datos
sintéticos (ADR-020).
"""

import asyncio
import json
from typing import Any
from uuid import UUID

import pytest

from kapataz.application.ports.billing_queries import SourceKind, SourceRef, UnpaidInvoice
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.balance import InvoiceBalance
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.billing.money import Money
from kapataz.infrastructure.llm.fake_llm import FakeLlm, FakeReply, FakeToolCall
from tests.billing_support import DirectIssue, add_customer, add_draft, save_issuer
from tests.support import harness, parse_sse

pytestmark = [pytest.mark.req("RN-04"), pytest.mark.req("RF-FA-06"), pytest.mark.req("RN-F-10")]

EMAIL = "ana@example.com"
ASKED = "Cliente Ejemplo me ha pagado 100 euros por transferencia"


def _script(importe: str) -> FakeLlm:
    return FakeLlm(
        script=[
            FakeReply(text="", tool_calls=(FakeToolCall("pendientes_de_cobro", {}),)),
            FakeReply(
                text="",
                tool_calls=(
                    FakeToolCall(
                        "proponer_cobro",
                        {"factura_id": "f1", "importe": importe, "forma": "transferencia"},
                    ),
                ),
            ),
            FakeReply(text="Te dejo el cobro para que lo confirmes."),
        ]
    )


def _issued_invoice(h) -> InvoiceId:
    """Dada una factura emitida de 121,00 € sin cobrar, que sale en lo pendiente."""
    h.register_and_verify(EMAIL)
    assert h.log_in(EMAIL).status_code == 204
    tenant = TenantId(UUID(h.client.get("/api/auth/me").json()["tenant_id"]))
    asyncio.run(save_issuer(h.uow_factory, tenant))
    customer = asyncio.run(add_customer(h.uow_factory, tenant))
    draft = asyncio.run(add_draft(h.uow_factory, tenant, customer))
    issued = asyncio.run(DirectIssue(h.uow_factory, h.clock).execute(tenant, draft))
    invoice = issued.invoice
    assert invoice.number is not None
    assert invoice.issue_date is not None
    collectible = invoice.totals.collectible
    h.memory_uow.billing_queries.unpaid = (
        UnpaidInvoice(
            ref=SourceRef(
                kind=SourceKind.ISSUED_INVOICE,
                id=invoice.id,
                number=str(invoice.number),
                issue_date=invoice.issue_date,
            ),
            customer_id=customer,
            customer_name="Cliente Ejemplo",
            balance=InvoiceBalance(
                collectible=collectible,
                paid=Money.zero(),
                overdue=Money.zero(),
                next_due=None,
                due_now=collectible,
            ),
            corrected_by_difference=False,
        ),
    )
    return invoice.id


def _events(h) -> list[tuple[str, Any]]:
    return [
        (name, json.loads(data))
        for name, data in parse_sse(h.post("/api/chat", {"message": ASKED}).text)
    ]


@pytest.mark.owasp("LLM06")
def test_el_cobro_del_chat_solo_queda_apuntado_al_confirmar():
    with harness(llm=_script("100")) as h:
        invoice_id = _issued_invoice(h)
        [action] = [data for name, data in _events(h) if name == "proposal"]

        payment = action["payment"]
        assert action["tool"] == "proponer_cobro"
        assert (payment["amount"], payment["method"]) == ("100.00", "transfer")
        assert payment["invoice"]["id"] == str(invoice_id)
        assert payment["method_warning"] is False
        before = h.client.get(f"/api/invoices/{invoice_id}").json()
        confirmed = h.post(f"/api/pending-actions/{action['id']}/confirm")
        after = h.client.get(f"/api/invoices/{invoice_id}").json()
        history = h.client.get(f"/api/invoices/{invoice_id}/history").json()

    assert before["settlement"]["movements"] == []
    assert confirmed.status_code == 200, confirmed.text
    result = confirmed.json()["result"]
    assert (result["kind"], result["exists"], result["invoice_id"]) == (
        "payment",
        True,
        str(invoice_id),
    )
    [movement] = after["settlement"]["movements"]
    assert movement["amount"] == "100.00"
    assert payment["pending_after"] == after["settlement"]["balance"]["pending"]
    actors = {(item["event_type"], item["actor"]) for item in history["items"]}
    assert ("payment_registered", "agent_confirmed") in actors


def test_un_importe_que_el_usuario_no_ha_escrito_no_llega_a_la_tarjeta():
    with harness(llm=_script("121")) as h:
        _issued_invoice(h)
        events = _events(h)

    # El modelo «calcula» lo pendiente: la llamada vuelve con error y no hay tarjeta.
    assert [name for name, _ in events if name == "proposal"] == []
