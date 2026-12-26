"""Repositorios de la ingesta contra PostgreSQL: ida y vuelta, otra cuenta y clientes (ADR-017).

Lo que se guarda es lo que se lee (documento, extracciones, histórico), un id
de otra cuenta se comporta como uno que no existe (RN-10) y los candidatos a
fusión de clientes salen del índice de trigramas (RF-IN-08).
"""

import asyncio
import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from kapataz.application.ports.repositories import TenantMismatchError
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.review import SuspiciousContent, SuspiciousContentSource
from kapataz.domain.documents.source_document import (
    DocumentOrigin,
    DocumentStatus,
    FailureReason,
    OtherDocumentKind,
    SourceDocument,
    TextSource,
    photo_document_filename,
)
from tests.billing_support import SEED_AT, add_customer, create_account
from tests.documents_support import (
    add_approved,
    add_document,
    fresh_extraction,
    new_document,
)
from tests.integration.conftest import OWNER_ROLE
from tests.unit.domain.document_factories import PROFESSIONAL

pytestmark = pytest.mark.req("RF-IN-01")


async def _in_tenant(factory, tenant_id, action):
    async with factory() as uow:
        await uow.set_tenant(tenant_id)
        result = await action(uow)
        await uow.commit()
        return result


async def _save(uow, document) -> None:
    await uow.documents.save(document)


@pytest.mark.req("RF-IN-05")
def test_el_documento_y_su_extraccion_vuelven_tal_cual(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    document = asyncio.run(add_document(app_factory, new_document(tenant_id)))
    findings = (
        SuspiciousContent(SuspiciousContentSource.TEXT, 1),
        SuspiciousContent(SuspiciousContentSource.METADATA),
    )
    in_review = document.mark_read(TextSource.OCR).record_extraction(
        fresh_extraction(), findings, professional_tax_id=PROFESSIONAL
    )
    asyncio.run(_in_tenant(app_factory, tenant_id, lambda uow: _save(uow, in_review)))

    async def load(uow):
        return (
            await uow.documents.get(document.id),
            await uow.documents.find_by_hash(document.content_hash),
        )

    by_id, by_hash = asyncio.run(_in_tenant(app_factory, tenant_id, load))
    assert by_id == in_review
    assert by_hash == in_review
    assert by_id.status is DocumentStatus.NEEDS_REVIEW  # contenido sospechoso


@pytest.mark.req("RF-IN-02")
def test_descartado_y_fallido_vuelven_con_su_motivo(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    discarded = asyncio.run(add_document(app_factory, new_document(tenant_id)))
    failed = asyncio.run(add_document(app_factory, new_document(tenant_id)))
    changes = (
        discarded.mark_read(TextSource.PDF_TEXT).discard_as_other(OtherDocumentKind.PURCHASE_ORDER),
        failed.fail(FailureReason.ENCRYPTED),
    )

    async def save_both(uow) -> None:
        for change in changes:
            await uow.documents.save(change)

    asyncio.run(_in_tenant(app_factory, tenant_id, save_both))

    async def progress(uow):
        return await uow.documents.progress([discarded.id, failed.id, uuid4()])

    rows = asyncio.run(_in_tenant(app_factory, tenant_id, progress))
    assert {(row.id, row.status, row.kind, row.discarded_as, row.failure) for row in rows} == {
        (
            discarded.id,
            DocumentStatus.DISCARDED,
            DocumentKind.OTHER,
            OtherDocumentKind.PURCHASE_ORDER,
            None,
        ),
        (failed.id, DocumentStatus.FAILED, None, None, FailureReason.ENCRYPTED),
    }


@pytest.mark.req("RF-IN-09")
@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.QUOTE])
def test_el_historico_vuelve_tal_cual(app_factory, kind):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    document, historical = asyncio.run(add_approved(app_factory, tenant_id, customer_id, kind))

    async def load(uow):
        return await uow.historical.get_for_document(document.id)

    assert asyncio.run(_in_tenant(app_factory, tenant_id, load)) == historical


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_un_id_de_otra_cuenta_es_como_uno_que_no_existe(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    document, _ = asyncio.run(add_approved(app_factory, tenant_id, customer_id))
    other = asyncio.run(create_account(app_factory))
    other_customer = asyncio.run(add_customer(app_factory, other))

    async def look(uow):
        return (
            await uow.documents.get(document.id),
            await uow.documents.get_for_update(document.id),
            await uow.documents.find_by_hash(document.content_hash),
            await uow.documents.progress([document.id]),
            await uow.historical.get_for_document(document.id),
            await uow.historical.reassign_customer(customer_id, other_customer),
        )

    assert asyncio.run(_in_tenant(app_factory, other, look)) == (None, None, None, (), None, 0)

    async def save_foreign(uow) -> None:
        await uow.historical.delete_for_document(document.id)
        await uow.documents.save(document.exclude())

    # Guardar un documento de otra cuenta no llega ni a la base de datos.
    with pytest.raises(TenantMismatchError):
        asyncio.run(_in_tenant(app_factory, other, save_foreign))

    async def still_there(uow):
        return await uow.historical.get_for_document(document.id)

    assert asyncio.run(_in_tenant(app_factory, tenant_id, still_there)) is not None


@pytest.mark.req("RF-IN-08")
def test_reasignar_el_cliente_del_historico(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    duplicate = asyncio.run(add_customer(app_factory, tenant_id, tax_id=None))
    kept = asyncio.run(add_customer(app_factory, tenant_id))
    asyncio.run(add_approved(app_factory, tenant_id, duplicate, DocumentKind.INVOICE))
    document, _ = asyncio.run(add_approved(app_factory, tenant_id, duplicate, DocumentKind.QUOTE))

    async def merge(uow):
        return await uow.historical.reassign_customer(duplicate, kept)

    assert asyncio.run(_in_tenant(app_factory, tenant_id, merge)) == 2

    async def load(uow):
        return await uow.historical.get_for_document(document.id)

    assert asyncio.run(_in_tenant(app_factory, tenant_id, load)).customer_id == kept


# ---------------------------------------------------------------- clientes (RF-IN-08)


async def _add_customers(factory, tenant_id, names: list[tuple[str, TaxId | None]]):
    async def add(uow) -> list[CustomerId]:
        ids = []
        for name, tax_id in names:
            customer = Customer(
                id=CustomerId(uuid4()),
                tenant_id=tenant_id,
                name=name,
                tax_id=tax_id,
                address=None,
                created_at=SEED_AT,
            )
            await uow.customers.add(customer)
            ids.append(customer.id)
        return ids

    return await _in_tenant(factory, tenant_id, add)


@pytest.mark.req("RF-IN-08")
def test_cliente_por_nif_y_candidatos_por_nombre_parecido(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    other = asyncio.run(create_account(app_factory))
    nif = TaxId("B12345674")
    ruiz, ruiz_sl, _ = asyncio.run(
        _add_customers(
            app_factory,
            tenant_id,
            [
                ("Construcciones Ruiz", nif),
                ("CONSTRUCCIONES RUÍZ S.L.", None),
                ("Fontanería Pérez", None),
            ],
        )
    )
    asyncio.run(_add_customers(app_factory, other, [("Construcciones Ruiz", nif)]))

    async def search(uow):
        return (
            await uow.customers.get_by_tax_id(nif),
            await uow.customers.find_similar_by_name(
                "construcciones ruiz", min_similarity=0.4, limit=5
            ),
        )

    by_tax_id, similar = asyncio.run(_in_tenant(app_factory, tenant_id, search))
    assert by_tax_id is not None
    assert by_tax_id.id == ruiz
    # Sin acentos ni mayúsculas, del más parecido al menos; nada de la otra cuenta.
    assert [customer.id for customer in similar] == [ruiz, ruiz_sl]


_POPULATE = (
    "WITH accounts AS ("
    "  INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at) "
    "  SELECT gen_random_uuid(), NULL, 'standard', NULL, now() FROM generate_series(1, 40) "
    "  RETURNING id) "
    "INSERT INTO customers (id, tenant_id, name, created_at) "
    "SELECT gen_random_uuid(), a.id, 'Cliente ' || md5(a.id::text || g), now() "
    "FROM accounts a CROSS JOIN generate_series(1, 150) g"
)
_SIMILAR = "customer_name_key(name) % customer_name_key('construcciones ruiz')"


@pytest.mark.req("RF-IN-08")
def test_la_busqueda_por_nombre_no_recorre_la_tabla(database):
    """EXPLAIN con 6000 clientes en 40 cuentas, en una transacción que se deshace."""

    async def plans() -> tuple[str, str]:
        engine = database.engine(OWNER_ROLE)
        try:
            async with engine.connect() as conn:
                transaction = await conn.begin()
                try:
                    await conn.execute(text(_POPULATE))
                    await conn.execute(text("ANALYZE customers"))
                    tenant_id = (
                        await conn.execute(text("SELECT tenant_id FROM customers LIMIT 1"))
                    ).scalar_one()
                    # La consulta del repositorio: la cuenta (que RLS repite) y la similitud.
                    in_account = await conn.execute(
                        text(
                            "EXPLAIN (FORMAT JSON) SELECT id FROM customers "
                            f"WHERE tenant_id = :t AND {_SIMILAR}"
                        ),
                        {"t": tenant_id},
                    )
                    first = json.dumps(in_account.scalar_one())
                    # Sin la cuenta, el operador % solo puede ir por el índice de
                    # trigramas: comprueba que su expresión es la de la consulta.
                    await conn.execute(text("SET LOCAL enable_seqscan = off"))
                    trigram = await conn.execute(
                        text(f"EXPLAIN (FORMAT JSON) SELECT id FROM customers WHERE {_SIMILAR}")
                    )
                    return first, json.dumps(trigram.scalar_one())
                finally:
                    await transaction.rollback()
        finally:
            await engine.dispose()

    in_account, trigram = asyncio.run(plans())
    assert "Seq Scan" not in in_account, in_account
    assert "ix_customers_name_trgm" in trigram, trigram


@pytest.mark.req("RF-IN-08")
def test_la_similitud_minima_y_el_limite_se_validan(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))

    async def search(uow):
        return await uow.customers.find_similar_by_name("x", min_similarity=0, limit=5)

    with pytest.raises(ValueError, match="similitud"):
        asyncio.run(_in_tenant(app_factory, tenant_id, search))


@pytest.mark.req("RF-IN-10")
def test_un_documento_de_fotos_vuelve_con_su_origen_y_su_fallo_de_foto(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    photos = SourceDocument.upload(
        id=SourceDocumentId(uuid4()),
        tenant_id=tenant_id,
        filename=photo_document_filename(SEED_AT, 2),
        content_hash=ContentHash.of_photos([b"\xff\xd8\xff 1", f"\xff\xd8\xff {uuid4()}".encode()]),
        at=SEED_AT,
        origin=DocumentOrigin.PHOTO,
    )
    asyncio.run(add_document(app_factory, photos))
    failed = photos.fail(FailureReason.PHOTO_UNREADABLE)
    asyncio.run(_in_tenant(app_factory, tenant_id, lambda uow: _save(uow, failed)))

    async def load(uow):
        page = await uow.documents.list_page(statuses=None, after=None, limit=10)
        return await uow.documents.get(photos.id), page

    loaded, page = asyncio.run(_in_tenant(app_factory, tenant_id, load))
    assert loaded == failed
    assert [(item.id, item.origin, item.failure) for item in page] == [
        (photos.id, DocumentOrigin.PHOTO, FailureReason.PHOTO_UNREADABLE)
    ]
