"""Facturar por la API en las pruebas: del presupuesto y «Mis datos» a la emitida (Bloque 8).

Datos sintéticos (ADR-020).
"""

from typing import Any

from tests.support import Harness

LINE = {"description": "Mano de obra", "quantity": "10", "unit": "h", "unit_price": "100.00"}


def assert_problem(response: Any, status: int, slug: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    problem: dict[str, Any] = response.json()
    assert problem["type"] == f"/problemas/{slug}"
    return problem


def ok(response: Any, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


def save_issuer(h: Harness, *, series: str = "F", lock_version: int = 0) -> None:
    body = {
        "name": "Reformas Ejemplo",
        "trade_name": None,
        "tax_id": "12345678Z",
        "address": "Calle Mayor 1, 28001 Madrid",
        "phone": None,
        "email": None,
        "iban": None,
        "payment_days": 30,
        "invoice_series": series,
        "lock_version": lock_version,
    }
    ok(h.put("/api/professional", body))


def new_customer(h: Harness, **changes: Any) -> str:
    body = {
        "name": "Cliente Ejemplo",
        "tax_id": "B12345674",
        "address": "Avenida del Puerto 2, 46021 Valencia",
    }
    created: str = ok(h.post("/api/customers", {**body, **changes}), 201)["id"]
    return created


def draft_body(invoice: dict[str, Any], **changes: Any) -> dict[str, Any]:
    body = {
        "lock_version": invoice["lock_version"],
        "customer_id": invoice["customer"]["id"],
        "description": invoice["description"],
        "lines": [LINE],
        "recipient_type": "business",
        "dwelling_over_two_years": None,
        "reverse_charge": False,
        "withholding_pct": None,
        "guarantee": None,
        "operation_date": None,
        "due_date": None,
    }
    return {**body, **changes}


def ready_draft(h: Harness, customer: str | None = None, **changes: Any) -> dict[str, Any]:
    customer = customer or new_customer(h)
    created = ok(
        h.post("/api/invoices", {"customer_id": customer, "description": "Reforma de baño"}), 201
    )
    return ok(h.put(f"/api/invoices/{created['id']}/draft", draft_body(created, **changes)))


# Una emisión con la forma correcta pero sin haber visto ningún resumen: para
# las pruebas cuyo error sale antes de comparar lo confirmado.
BLIND_CONFIRMATION: dict[str, Any] = {
    "lock_version": 1,
    "number": "F-2026-0001",
    "issue_date": "2026-11-12",
    "due_date": None,
    "issuer": None,
    "recipient": None,
}


def confirmation(summary: dict[str, Any]) -> dict[str, Any]:
    keys = ("lock_version", "number", "issue_date", "due_date", "issuer", "recipient")
    return {key: summary[key] for key in keys}


def accepted_quote(
    h: Harness, *lines: dict[str, Any], customer: str | None = None, recipient: str = "private"
) -> dict[str, Any]:
    quote = ok(
        h.post(
            "/api/quotes",
            {
                "customer_id": customer or new_customer(h),
                "subject": "Reforma de cocina",
                "recipient_type": recipient,
                "dwelling_over_two_years": True if recipient == "private" else None,
                "lines": list(lines) or [LINE],
            },
        ),
        201,
    )
    for verb in ("send", "accept"):
        quote = ok(
            h.post(f"/api/quotes/{quote['id']}/{verb}", {"lock_version": quote["lock_version"]})
        )
    return quote


def issue(h: Harness, draft_id: str, accepted_excess: str | None = None) -> dict[str, Any]:
    """Emite como la pantalla: con el resumen que acaba de leer."""
    path = f"/api/invoices/{draft_id}"
    summary = ok(h.client.get(f"{path}/issue-summary"))
    return ok(
        h.post(f"{path}/issue", {**confirmation(summary), "accepted_excess": accepted_excess})
    )
