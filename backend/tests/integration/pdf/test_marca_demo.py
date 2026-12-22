"""La marca de demostración, solo en el espacio de demostración (ADR-010, RN-F-09)."""

import asyncio
import io
from datetime import UTC, datetime

import pdfplumber
import pytest

from kapataz.application.use_cases.invoices.invoice_pdf import RenderInvoicePdf
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.pdf.reportlab_renderer import DEMO_MARK, ReportLabRenderer
from tests.billing_support import (
    DirectIssue,
    add_customer,
    add_draft,
    create_account,
    save_issuer,
)
from tests.demo_support import add_demo_space
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

NOW = datetime(2026, 11, 18, 10, 0, tzinfo=UTC)


@pytest.mark.req("RN-F-09", "RN-13")
@pytest.mark.parametrize("is_demo", [True, False])
@pytest.mark.parametrize("issued", [True, False])
def test_la_marca_solo_aparece_en_el_espacio_de_demostracion(is_demo, issued):
    factory = MemoryUnitOfWorkFactory()
    tenant_id = asyncio.run(create_account(factory))
    if is_demo:
        tenant_id = asyncio.run(add_demo_space(factory, tenant_id))
        asyncio.run(save_issuer(factory, tenant_id))
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    invoice_id = asyncio.run(add_draft(factory, tenant_id, customer_id))
    if issued:
        asyncio.run(DirectIssue(factory, FrozenClock(NOW)).execute(tenant_id, invoice_id))
    use_case = RenderInvoicePdf(factory, FrozenClock(NOW), ReportLabRenderer())
    content = asyncio.run(use_case.execute(tenant_id, invoice_id)).pdf.content
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        assert all((DEMO_MARK in page.extract_text()) is is_demo for page in pdf.pages)
