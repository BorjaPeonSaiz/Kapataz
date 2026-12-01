"""Un documento aprobado tiene su histórico, y uno que no lo está no tiene ninguno (RN-08).

Lo comprueba la base de datos al confirmar (trigger diferido
``source_document_historical_consistent``): aprobar sin histórico, o excluir
sin retirarlo, no se confirma, y la unidad de trabajo lo traduce a
``ApprovalHistoricalMismatchError`` (R4-08: no es «el histórico no se
modifica»). Excluir y borrar el histórico van en la misma
transacción, y lo excluido se puede reabrir y aprobar otra vez, con otro
histórico (ADR-017, decisión 1).
"""

import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from kapataz.application.errors import ApprovalHistoricalMismatchError
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.source_document import DocumentStatus
from tests.billing_support import SEED_AT, add_customer, create_account
from tests.documents_support import add_approved, add_in_review
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.conftest import run_sql

pytestmark = pytest.mark.req("RN-08")


@pytest.fixture
def account(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    return tenant_id, asyncio.run(add_customer(app_factory, tenant_id))


def _historical_rows(database, document_id) -> tuple[int, int, int]:
    [row] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT (SELECT count(*) FROM historical_invoices WHERE source_document_id = :d), "
        "(SELECT count(*) FROM historical_lines l JOIN historical_invoices h "
        "   ON h.id = l.historical_invoice_id WHERE h.source_document_id = :d), "
        "(SELECT count(*) FROM historical_vat_rows v JOIN historical_invoices h "
        "   ON h.id = v.historical_invoice_id WHERE h.source_document_id = :d)",
        {"d": document_id},
    )
    return tuple(row)


def test_aprobar_sin_historico_no_se_confirma(app_factory, account):
    tenant_id, customer_id = account
    ready = asyncio.run(add_in_review(app_factory, tenant_id))
    approved, _ = ready.approve(historical_id=uuid4(), customer_id=customer_id, at=SEED_AT)

    async def approve_without_historical() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.documents.save(approved)
            await uow.commit()

    with pytest.raises(ApprovalHistoricalMismatchError) as rejected:
        asyncio.run(approve_without_historical())
    assert isinstance(rejected.value.__cause__, DBAPIError)
    assert getattr(rejected.value.__cause__.orig, "sqlstate", None) == "KZF08"


def test_excluir_sin_retirar_el_historico_no_se_confirma(database, app_factory, account):
    tenant_id, customer_id = account
    approved, _ = asyncio.run(add_approved(app_factory, tenant_id, customer_id))

    async def exclude_keeping_historical() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.documents.save(approved.exclude())
            await uow.commit()

    with pytest.raises(ApprovalHistoricalMismatchError) as rejected:
        asyncio.run(exclude_keeping_historical())
    assert isinstance(rejected.value.__cause__, DBAPIError)
    assert getattr(rejected.value.__cause__.orig, "sqlstate", None) == "KZF08"
    assert _historical_rows(database, approved.id) == (1, 2, 1)


def test_excluir_retira_el_historico_y_reaprobar_crea_otro(database, app_factory, account):
    tenant_id, customer_id = account
    approved, first = asyncio.run(
        add_approved(app_factory, tenant_id, customer_id, DocumentKind.INVOICE)
    )

    async def exclude() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.documents.save(approved.exclude())
            await uow.historical.delete_for_document(approved.id)
            await uow.commit()

    asyncio.run(exclude())
    # Las líneas y las filas de IVA se van con su cabecera, en cascada.
    assert _historical_rows(database, approved.id) == (0, 0, 0)

    async def reopen_and_approve():
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            excluded = await uow.documents.get_for_update(approved.id)
            assert excluded is not None
            assert excluded.status is DocumentStatus.EXCLUDED
            again, historical = excluded.reopen().approve(
                historical_id=uuid4(), customer_id=customer_id, at=SEED_AT
            )
            await uow.documents.save(again)
            await uow.historical.add(historical)
            await uow.commit()
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.historical.get_for_document(approved.id)

    second = asyncio.run(reopen_and_approve())
    assert second is not None
    assert second.id != first.id
    # El mismo contenido, porque la extracción no ha cambiado; otro histórico.
    assert second == replace(first, id=second.id)
    assert _historical_rows(database, approved.id) == (1, 2, 1)
