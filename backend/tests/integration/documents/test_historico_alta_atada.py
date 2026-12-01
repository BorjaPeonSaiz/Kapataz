"""El histórico solo nace de un documento aprobado, de su cuenta y de su clase (RN-F-08, ADR-017).

Lo comprueba la base de datos (trigger ``historical_insert_bound`` y claves
foráneas compuestas), también si un repositorio o un caso de uso se equivocan.
Por la unidad de trabajo llega como ``HistoricalReadOnlyError`` (R4-08).
"""

import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from kapataz.application.errors import HistoricalReadOnlyError
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.historical import HistoricalQuote
from kapataz.domain.documents.ids import HistoricalQuoteId
from tests.billing_support import SEED_AT, add_customer, create_account
from tests.documents_support import add_approved, add_in_review
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.sql_support import attempt

pytestmark = pytest.mark.req("RN-F-08")


def _sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None)


async def _add_historical(factory, tenant_id, historical) -> None:
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        await uow.historical.add(historical)
        await uow.commit()


def test_no_nace_de_un_documento_sin_aprobar(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    ready = asyncio.run(add_in_review(app_factory, tenant_id))
    # El histórico que daría la aprobación, sin aprobar el documento.
    _, historical = ready.approve(historical_id=uuid4(), customer_id=customer_id, at=SEED_AT)

    with pytest.raises(HistoricalReadOnlyError) as rejected:
        asyncio.run(_add_historical(app_factory, tenant_id, historical))

    cause = rejected.value.__cause__
    assert isinstance(cause, DBAPIError)
    assert _sqlstate(cause) == "KZF08"
    assert "documento aprobado" in str(cause.orig)


def test_no_nace_de_un_documento_de_otra_clase(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    invoice_document, _ = asyncio.run(
        add_approved(app_factory, tenant_id, customer_id, DocumentKind.INVOICE)
    )
    _, quote = asyncio.run(add_approved(app_factory, tenant_id, customer_id, DocumentKind.QUOTE))
    # Un presupuesto del histórico colgado de un documento que es una factura.
    assert isinstance(quote, HistoricalQuote)
    misplaced = replace(
        quote, id=HistoricalQuoteId(uuid4()), source_document_id=invoice_document.id
    )

    with pytest.raises(HistoricalReadOnlyError) as rejected:
        asyncio.run(_add_historical(app_factory, tenant_id, misplaced))

    cause = rejected.value.__cause__
    assert isinstance(cause, DBAPIError)
    assert _sqlstate(cause) == "KZF08"
    assert "clase" in str(cause.orig)


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize("table", ["historical_invoices", "historical_quotes"])
def test_no_nace_de_un_documento_de_otra_cuenta(database, app_factory, table):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    kind = DocumentKind.INVOICE if table == "historical_invoices" else DocumentKind.QUOTE
    _, historical = asyncio.run(add_approved(app_factory, tenant_id, customer_id, kind))
    other = asyncio.run(create_account(app_factory))
    other_customer = asyncio.run(add_customer(app_factory, other))

    # Ni el propietario, sin RLS: la clave foránea compuesta lleva la cuenta.
    rejection = attempt(
        database,
        OWNER_ROLE,
        [
            (
                (
                    f"INSERT INTO {table} SELECT (jsonb_populate_record(NULL::{table}, to_jsonb(h) "
                    "|| jsonb_build_object('id', gen_random_uuid(), 'tenant_id', CAST(:o AS uuid), "
                    f"'customer_id', CAST(:c AS uuid)))).* FROM {table} h WHERE h.id = :h"
                ),
                {"o": other, "c": other_customer, "h": historical.id},
            )
        ],
    )

    assert rejection is not None
    assert rejection.sqlstate == "23503", rejection
    assert f"fk_{table}_source_document" in rejection.message
