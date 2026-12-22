"""El PDF de una factura, del caso de uso al papel, leído con pdfplumber (ADR-010, RN-F-06).

Sin base de datos: lo que se prueba es que el documento que decide el caso de
uso llega entero al fichero.
"""

import asyncio
import io
from dataclasses import replace
from datetime import UTC, datetime

import pdfplumber
import pytest

from kapataz.application.use_cases.invoices.invoice_pdf import RenderInvoicePdf
from kapataz.domain.settings.iban import Iban
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.pdf.reportlab_renderer import ReportLabRenderer
from tests.billing_support import (
    DirectIssue,
    add_customer,
    add_draft,
    create_account,
)
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

NOW = datetime(2026, 11, 18, 10, 0, tzinfo=UTC)
IBAN = Iban("ES9121000418450200051332")


class _Scene:
    def __init__(self) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.tenant_id = asyncio.run(create_account(self.factory))
        self.customer_id = asyncio.run(add_customer(self.factory, self.tenant_id))

    def change(self, *, professional=None, customer=None) -> None:
        async def execute() -> None:
            async with self.factory() as uow:
                await uow.set_tenant(self.tenant_id)
                issuer = await uow.professional.get()
                recipient = await uow.customers.get(self.customer_id)
                assert issuer is not None
                assert recipient is not None
                await uow.professional.save(replace(issuer, **(professional or {})))
                await uow.customers.save(replace(recipient, **(customer or {})))
                await uow.commit()

        asyncio.run(execute())

    def text(self, invoice_id) -> str:
        use_case = RenderInvoicePdf(self.factory, FrozenClock(NOW), ReportLabRenderer())
        found = asyncio.run(use_case.execute(self.tenant_id, invoice_id))
        with pdfplumber.open(io.BytesIO(found.pdf.content)) as pdf:
            return "\n".join(page.extract_text() for page in pdf.pages)


@pytest.mark.req("RF-FA-07", "RN-F-06")
def test_lleva_todos_los_datos_obligatorios():
    scene = _Scene()
    scene.change(professional={"iban": IBAN})
    draft_id = asyncio.run(add_draft(scene.factory, scene.tenant_id, scene.customer_id))
    asyncio.run(DirectIssue(scene.factory, FrozenClock(NOW)).execute(scene.tenant_id, draft_id))
    text = scene.text(draft_id)
    for value in (
        "FACTURA",
        "F-2026-0001",
        "Fecha de expedición: 18/11/2026",
        "Vencimiento: 18/12/2026",
        # Las dos partes, con su NIF y su domicilio.
        "Reformas Ejemplo",
        "12345678Z",
        "Calle Mayor 1, 28001 Madrid",
        "Cliente Ejemplo",
        "B12345674",
        "Avenida del Puerto 2, 46021 Valencia",
        # La operación, la base, el tipo, la cuota y el total.
        "Reforma de baño",
        "Mano de obra",
        "1250,00 €",
        "262,50 €",
        "1512,50 €",
        IBAN.printed,
    ):
        assert value in text, value


@pytest.mark.req("RF-FA-07", "RN-F-02")
def test_el_de_una_emitida_sale_igual_tras_cambiar_mis_datos_y_el_cliente():
    scene = _Scene()
    draft_id = asyncio.run(add_draft(scene.factory, scene.tenant_id, scene.customer_id))
    asyncio.run(DirectIssue(scene.factory, FrozenClock(NOW)).execute(scene.tenant_id, draft_id))
    before = scene.text(draft_id)
    scene.change(
        professional={"name": "Otro nombre", "iban": IBAN, "trade_name": "Otra marca"},
        customer={"name": "Otra clienta", "address": None},
    )
    assert scene.text(draft_id) == before
