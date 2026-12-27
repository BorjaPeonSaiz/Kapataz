"""De la foto de una factura de proveedor a la respuesta del chat (Bloque 9b).

Es el criterio de terminado del bloque, seguido entero por la API y contra
PostgreSQL, con los escenarios «Foto de una factura de proveedor», «Una compra
no cuenta como venta» y «Precio de coste de un material» de la especificación.
Son reales la conversión de la foto, la ingesta, la confirmación y las
consultas del agente. Son dobles el OCR, la extracción y las decisiones del
modelo, que se miden aparte (docs/04 §4.8).
"""

import asyncio
import io
import json
import re
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal

import pytest
from PIL import Image

from kapataz.application.ports.file_storage import FileNamespace
from kapataz.application.ports.ingestion import ExtractedDocument
from kapataz.application.use_cases.prices.propose_quote_lines import (
    LinePriceRequest,
    ProposeQuoteLines,
)
from kapataz.domain.billing.line_item import LineItem
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.llm.fake_llm import FakeReply, FakeToolCall
from kapataz.infrastructure.pdf.fake_pdf import FakePdfText
from kapataz.infrastructure.pdf.photo_converter import PillowPhotoConverter
from tests.billing_support import draft_invoice, save_issuer, synthetic_dni
from tests.documents_api_support import log_in, model_supplier_extraction, process, upload_one
from tests.fakes.recording import RecordingLlm
from tests.integration.queries.conftest import add_named_customer, issue
from tests.support import harness, parse_sse
from tests.unit.domain.document_factories import ext_line, money, ok, party, vat_row

CABLE = "Cable 2,5 mm"
YEAR = {"desde": "2026-01-01", "hasta": "2026-12-31"}
PEREZ = party("Suministros Pérez", "A58818501", "Polígono Raos 7, 39011 Santander")
NORTE = party("Electro Norte", "B12345674", "Calle Baja 9, 39003 Santander")


def _photo() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (1200, 1600), "white").save(buffer, format="JPEG")
    return buffer.getvalue()


def _asks(tool: str, arguments: Mapping[str, object], answer: str) -> list[FakeReply]:
    return [
        FakeReply(text="", tool_calls=(FakeToolCall(tool, arguments),)),
        FakeReply(text=answer),
    ]


def _sales_questions() -> list[FakeReply]:
    return [
        *_asks("total_facturado", YEAR, "Has facturado ⟦r1.facturado.total⟧."),
        *_asks("precio_habitual", {"concepto": CABLE}, "Lo cobras a ⟦r1.mediana⟧."),
    ]


def _chat(h, message: str) -> tuple[str, list[dict[str, object]]]:
    """Lo que lee el usuario y las fuentes que lo acompañan."""
    response = h.post("/api/chat", {"message": message})
    events = [(name, json.loads(data)) for name, data in parse_sse(response.text)]
    assert events[-1][0] == "done", response.text
    text = "".join(data["text"] for name, data in events if name == "token")
    [sources] = [data["sources"] for name, data in events if name == "sources"]
    return text, sources


def _sales(h, tenant_id):
    """Lo que dice el chat de las ventas y el precio que se propondría en un presupuesto."""
    request = LinePriceRequest(description=CABLE, unit="ud")
    proposed = ProposeQuoteLines(h.uow_factory, h.clock).execute(tenant_id, [request])
    return (
        _chat(h, "¿Cuánto he facturado este año?"),
        _chat(h, "¿A cuánto suelo cobrar el cable?"),
        asyncio.run(proposed),
    )


def _stored_photos(h):
    files = h.memory_storage.files
    return [key for key in files if key.namespace is FileNamespace.SOURCE_PHOTOS]


async def _own_sale(factory, tenant_id) -> None:
    """Una factura emitida con el mismo material que se va a comprar: 100 m a 1,50 €."""
    await save_issuer(factory, tenant_id)
    customer = await add_named_customer(factory, tenant_id, "Ana Gil", synthetic_dni(4321))
    line = LineItem(
        description=CABLE,
        quantity=Quantity(Decimal(100)),
        unit_price=Money(Decimal("1.50")),
    )
    await issue(factory, draft_invoice(tenant_id, customer, lines=(line,)))


def _bought_cable() -> ExtractedDocument:
    """La factura de 184,30 € del escenario, con el cable a 0,62 €."""
    return ExtractedDocument(
        model_supplier_extraction(
            issuer=PEREZ,
            number=ok("SP-184"),
            issue_date=ok(date(2026, 11, 12)),
            lines=(
                ext_line(CABLE, "100", "0.62", "62.00", unit="m"),
                ext_line("Caja de empalme", "1", "90.31", "90.31"),
            ),
            vat_breakdown=(vat_row("21", "152.31", "31.99"),),
            total=ok(money("184.30")),
            amount_due=ok(money("184.30")),
        )
    )


def _offered_cable() -> ExtractedDocument:
    """La tarifa de otro proveedor, con el cable a 0,55 €: ni suma ni es un precio pagado."""
    return ExtractedDocument(
        model_supplier_extraction(
            DocumentKind.SUPPLIER_OFFER,
            issuer=NORTE,
            number=ok("T-12"),
            issue_date=ok(date(2026, 12, 1)),
            lines=(ext_line(CABLE, "100", "0.55", "55.00", unit="m"),),
            vat_breakdown=(vat_row("21", "55.00", "11.55"),),
            total=ok(money("66.55")),
            amount_due=ok(money("66.55")),
        )
    )


@pytest.mark.req("RF-IN-10")
@pytest.mark.req("RF-CM-01")
@pytest.mark.req("RF-CM-03")
@pytest.mark.req("RF-CM-04")
@pytest.mark.req("RN-14")
@pytest.mark.req("RN-16")
def test_de_la_foto_de_una_factura_de_proveedor_a_la_respuesta_del_chat(app_factory):
    llm = RecordingLlm(
        script=[
            *_sales_questions(),
            *_sales_questions(),
            *_asks("total_comprado", YEAR, "Has comprado ⟦r1.comprado.total⟧."),
            *_asks(
                "precio_de_coste",
                {"concepto": CABLE},
                "⟦r1.precios.1.precio_unitario_sin_iva⟧ y ⟦r1.precios.2.precio_unitario_sin_iva⟧.",
            ),
        ]
    )
    with harness(uow_factory=app_factory, llm=llm) as h:
        h.clock.advance(timedelta(days=22))  # 04/12/2026, después de todos los documentos.
        tenant_id = log_in(h, "de-la-foto-al-chat@example.com")
        asyncio.run(_own_sale(app_factory, tenant_id))
        sales_before = _sales(h, tenant_id)

        uploaded = h.client.post(
            "/api/documents/photos",
            files=[("photos", ("IMG_1.jpg", _photo(), "image/jpeg"))],
            headers=h.write_headers(),
        )
        photo_id = uploaded.json()["items"][0]["document"]["id"]
        photos_waiting = _stored_photos(h)
        process(
            h,
            tenant_id,
            photo_id,
            outcome=_bought_cable(),
            photos=PillowPhotoConverter(),
            pdf=FakePdfText([""], scanned=[1]),
        )
        review = h.client.get(f"/api/documents/{photo_id}").json()
        original = h.client.get(f"/api/documents/{photo_id}/file")
        photos_left = _stored_photos(h)
        # Antes de confirmarla no es una compra.
        pending = h.client.get("/api/purchases").json()
        approved = h.post(f"/api/documents/{photo_id}/approve", {})

        offer_id = upload_one(h, "Tarifa.pdf")
        process(h, tenant_id, offer_id, outcome=_offered_cable())
        assert h.post(f"/api/documents/{offer_id}/approve", {}).status_code == 200

        purchases = h.client.get("/api/purchases").json()
        sales_after = _sales(h, tenant_id)
        bought, bought_sources = _chat(h, "¿Cuánto he comprado este año?")
        cost, cost_sources = _chat(h, "¿A cuánto me sale el cable de 2,5?")

    # La foto se convierte y se borra, y se revisa con el PDF al lado.
    assert (review["origin"], review["kind"], review["status"]) == (
        "photo",
        DocumentKind.SUPPLIER_INVOICE.value,
        "ready",
    )
    assert original.content.startswith(b"%PDF-")
    assert (len(photos_waiting), photos_left) == (1, [])
    # Al confirmarla, y no antes, está en las compras del proveedor.
    assert pending["items"] == []
    assert approved.status_code == 200, approved.text
    assert {item["supplier"]["name"] for item in purchases["items"]} == {
        "Suministros Pérez",
        "Electro Norte",
    }
    # Lo facturado, el precio habitual y el propuesto no cambian, ni en la cifra ni en las fuentes.
    invoiced, usual, proposed = sales_before
    assert (invoiced[0], usual[0]) == ("Has facturado 181,50 €.", "Lo cobras a 1,50 €.")
    assert "1.50" in repr(proposed)
    assert sales_after == sales_before
    # Lo comprado es solo la factura, con su documento.
    assert bought == "Has comprado 184,30 €."
    assert [(s["kind"], s["id"]) for s in bought_sources if s["kind"] == "purchase"] == [
        ("purchase", photo_id)
    ]
    # El coste es el de cada proveedor, con los dos documentos.
    assert cost == "0,55 € y 0,62 €."
    assert [
        (source["id"], source["supplier_name"], source["issue_date"])
        for source in cost_sources
        if source["kind"] == "purchase"
    ] == [
        (offer_id, "Electro Norte", "2026-12-01"),
        (photo_id, "Suministros Pérez", "2026-11-12"),
    ]
    # Y el modelo sabe cuál es una oferta y cuál se ha pagado.
    told = llm.received[-1].steps[-1].results[-1].content.text
    assert re.findall(r'"tipo":"(\w+)"', told) == ["oferta", "pagado"]
