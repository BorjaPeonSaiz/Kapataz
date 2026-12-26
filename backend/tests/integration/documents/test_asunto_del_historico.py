"""El asunto del trabajo se guarda en la extracción y en el histórico (migración 0014).

Decisión 1 del Bloque 5 (Borja, 01/12/2026) y ADR-017: el asunto leído vuelve
igual de ``extraction_fields``, aprobar lo copia a ``historical_invoices`` o
``historical_quotes``, y la base de datos rechaza un asunto que el dominio no
admitiría (``CHECK``), aunque alguien se salte el dominio.
"""

import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from kapataz.domain.documents.extraction import DocumentKind, Extracted
from kapataz.domain.documents.source_document import TextSource
from tests.billing_support import SEED_AT, add_customer, create_account
from tests.documents_support import add_document, fresh_extraction, new_document
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.unit.domain.document_factories import PROFESSIONAL, ok

pytestmark = pytest.mark.req("RF-IN-09")

SUBJECT = "Reforma de baño"


async def _in_review(factory, tenant_id, kind, subject: Extracted[str] | None):
    document = await add_document(factory, new_document(tenant_id))
    extraction = replace(fresh_extraction(kind), subject=subject)
    reviewed = document.mark_read(TextSource.PDF_TEXT).record_extraction(
        extraction, professional_tax_id=PROFESSIONAL
    )
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.documents.save(reviewed)
        await uow.commit()
    return reviewed


async def _approve(factory, tenant_id, reviewed, customer_id, *, historical=None):
    approved, created = reviewed.approve(historical_id=uuid4(), customer_id=customer_id, at=SEED_AT)
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.documents.save(approved)
        await uow.historical.add(historical(created) if historical else created)
        await uow.commit()
    return approved, created


async def _load(factory, tenant_id, document_id):
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        return (
            await uow.documents.get(document_id),
            await uow.historical.get_for_document(document_id),
        )


@pytest.mark.req("RF-IN-03")
@pytest.mark.req("RF-IN-06")
@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.QUOTE])
def test_el_asunto_vuelve_de_la_extraccion_y_del_historico(app_factory, kind):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    reviewed = asyncio.run(_in_review(app_factory, tenant_id, kind, ok(SUBJECT)))
    approved, historical = asyncio.run(_approve(app_factory, tenant_id, reviewed, customer_id))

    document, stored = asyncio.run(_load(app_factory, tenant_id, approved.id))

    assert document == approved
    assert document.extraction is not None
    assert document.extraction.subject == ok(SUBJECT)
    assert stored == historical
    assert stored is not None
    assert stored.subject == SUBJECT


def test_sin_leer_el_asunto_la_extraccion_vuelve_igual_y_el_historico_sin_asunto(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    reviewed = asyncio.run(_in_review(app_factory, tenant_id, DocumentKind.INVOICE, None))
    approved, _ = asyncio.run(_approve(app_factory, tenant_id, reviewed, customer_id))

    document, stored = asyncio.run(_load(app_factory, tenant_id, approved.id))

    assert document is not None
    assert document.extraction is not None
    assert document.extraction.subject is None
    assert stored is not None
    assert stored.subject is None


@pytest.mark.req("RN-F-08")
@pytest.mark.parametrize(
    "subject",
    [" Reforma", "Reforma  de baño", "Reforma\nde baño", ""],
    ids=["espacio-delante", "dos-espacios", "salto-de-linea", "vacio"],
)
def test_la_base_de_datos_rechaza_un_asunto_que_el_dominio_no_admite(
    database, app_factory, subject
):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    reviewed = asyncio.run(_in_review(app_factory, tenant_id, DocumentKind.INVOICE, ok(SUBJECT)))

    def tampered(historical):
        # Se salta la validación del dominio para llegar a la base de datos.
        object.__setattr__(historical, "subject", subject)
        return historical

    with pytest.raises(DBAPIError) as rejected:
        asyncio.run(_approve(app_factory, tenant_id, reviewed, customer_id, historical=tampered))
    assert getattr(rejected.value.orig, "sqlstate", None) == "23514"  # check_violation
    [row] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM historical_invoices WHERE source_document_id = :d",
        {"d": reviewed.id},
    )
    assert tuple(row) == (0,)
