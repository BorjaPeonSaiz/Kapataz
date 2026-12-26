"""Proveedores y compras en PostgreSQL con el rol de la app (ADR-036, RF-CM-01, RF-CM-02).

Los repositorios corren también con el doble en memoria, que tiene que hacer lo
mismo (M-08). El recorrido por la API, solo con PostgreSQL, comprueba que la
aprobación y la exclusión pasan los triggers de la migración 0030.
"""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from kapataz.application.ports.ingestion import ExtractedDocument
from kapataz.application.use_cases.documents.approve_document import ApproveDocument
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.review import ReviewReasonCode
from kapataz.domain.documents.source_document import TextSource
from kapataz.domain.purchases.confirmation import purchase_from
from kapataz.domain.purchases.errors import DuplicateSupplierTaxIdError
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.supplier import Supplier, SupplierTaxId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.persistence.database import SqlDatabaseProbe
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.billing_support import SEED_AT, create_account
from tests.documents_api_support import (
    log_in,
    model_supplier_extraction,
    process,
    switch_to,
    upload_one,
)
from tests.documents_support import add_document, add_in_review, new_document
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.support import harness
from tests.unit.domain.document_factories import PROFESSIONAL, SUPPLIER_NIF, ext_line, ok


@pytest.fixture(params=["memoria", "postgresql"])
def factory(request):
    if request.param == "memoria":
        return MemoryUnitOfWorkFactory()
    return request.getfixturevalue("app_factory")


def _in_tenant(factory, tenant_id, action):
    async def run():
        async with factory() as uow:
            await uow.set_tenant(tenant_id)
            result = await action(uow)
            await uow.commit()
            return result

    return asyncio.run(run())


def _supplier(tenant_id, name="Suministros Pérez", tax_id=SUPPLIER_NIF, *, minutes=0):
    return Supplier(
        id=SupplierId(uuid4()),
        tenant_id=tenant_id,
        name=name,
        tax_id=None if tax_id is None else SupplierTaxId(tax_id),
        address=None,
        created_at=SEED_AT + timedelta(minutes=minutes),
    )


def _add(factory, *suppliers):
    async def add(uow):
        for supplier in suppliers:
            await uow.suppliers.add(supplier)

    _in_tenant(factory, suppliers[0].tenant_id, add)


# ---------------------------------------------------------------- proveedores


@pytest.mark.req("RF-CM-02")
def test_un_proveedor_vuelve_igual_y_su_nif_no_se_repite(factory):
    tenant_id = asyncio.run(create_account(factory))
    spanish = _supplier(tenant_id)
    french = _supplier(tenant_id, "Fournitures", "FR12345678901", minutes=1)
    unnumbered = [_supplier(tenant_id, "Sin NIF", None, minutes=n) for n in (2, 3)]
    _add(factory, spanish, french, *unnumbered)

    async def read(uow):
        return (
            await uow.suppliers.get(french.id),
            await uow.suppliers.get_by_tax_id(SupplierTaxId(SUPPLIER_NIF)),
            await uow.suppliers.list_all(limit=10),
            await uow.suppliers.list_all(limit=1),
        )

    by_id, by_tax_id, everyone, oldest = _in_tenant(factory, tenant_id, read)
    assert (by_id, by_tax_id) == (french, spanish)
    assert everyone == (spanish, french, *unnumbered)
    assert oldest == (spanish,)
    with pytest.raises(DuplicateSupplierTaxIdError):
        _add(factory, _supplier(tenant_id, "Otro nombre"))


@pytest.mark.req("RF-CM-02")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_cada_cuenta_ve_solo_sus_proveedores(factory):
    mine, other = (asyncio.run(create_account(factory)) for _ in range(2))
    own, theirs = _supplier(mine), _supplier(other)
    _add(factory, own)
    # El mismo NIF en otra cuenta es otro proveedor.
    _add(factory, theirs)

    async def read(uow):
        return (
            await uow.suppliers.get(theirs.id),
            await uow.suppliers.get_by_tax_id(SupplierTaxId(SUPPLIER_NIF)),
            await uow.suppliers.find_similar_by_name(theirs.name, min_similarity=0.4, limit=5),
            await uow.suppliers.list_all(limit=5),
        )

    assert _in_tenant(factory, mine, read) == (None, own, (own,), (own,))


@pytest.mark.req("RF-CM-02")
def test_los_parecidos_salen_del_mas_al_menos_sin_acentos_ni_mayusculas(factory):
    tenant_id = asyncio.run(create_account(factory))
    company = _supplier(tenant_id, "SUMINISTROS PEREZ, S.L.", None)
    exact = _supplier(tenant_id, minutes=1)
    unrelated = _supplier(tenant_id, "Ferretería Gómez", None, minutes=2)
    _add(factory, company, exact, unrelated)

    async def search(uow):
        return await uow.suppliers.find_similar_by_name(
            "suministros pérez", min_similarity=0.5, limit=5
        )

    assert _in_tenant(factory, tenant_id, search) == (exact, company)


# ---------------------------------------------------------------- compras


@pytest.mark.req("RF-CM-01")
@pytest.mark.parametrize("kind", [kind for kind in DocumentKind if kind.is_supplier])
def test_una_compra_vuelve_igual(factory, kind):
    tenant_id = asyncio.run(create_account(factory))
    supplier = _supplier(tenant_id)
    _add(factory, supplier)
    lines = (
        ext_line("Cable", "1000", "0.1234", None, unit="m", reference=ok("CAB-25")),
        ext_line("Tubo", "12.5", "10.00", "112.50", discount="10", rate=None, unit=None),
        ext_line("Portes", None, None, "0.00"),
    )
    source = replace(
        model_supplier_extraction(kind, lines=lines), withholding_amount=ok(None), total=ok(None)
    )
    if kind is DocumentKind.SUPPLIER_INVOICE:
        source = model_supplier_extraction(kind)
    document = asyncio.run(add_document(factory, new_document(tenant_id)))
    reviewed = document.mark_read(TextSource.PDF_TEXT).record_extraction(
        source, professional_tax_id=PROFESSIONAL
    )
    assert reviewed.issuer_doubt is None
    _in_tenant(factory, tenant_id, lambda uow: uow.documents.save(reviewed))
    stored = _in_tenant(factory, tenant_id, lambda uow: uow.documents.get(document.id))
    assert stored == reviewed

    purchase = _approve(factory, reviewed, supplier)

    read = _in_tenant(factory, tenant_id, lambda uow: uow.purchases.get_for_document(document.id))
    assert read == purchase


def _approve(factory, document, supplier):
    codes = frozenset(
        reason.code for reason in document.review_reasons if reason.severity != "blocking"
    )
    approved, extraction = document.confirm(acknowledged=codes, at=SEED_AT)
    purchase = purchase_from(
        extraction,
        purchase_id=PurchaseDocumentId(uuid4()),
        tenant_id=document.tenant_id,
        source_document_id=document.id,
        supplier_id=supplier.id,
        approved_at=SEED_AT,
    )

    async def save(uow):
        await uow.documents.save(approved)
        await uow.purchases.add(purchase)

    _in_tenant(factory, document.tenant_id, save)
    return purchase


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_la_compra_de_otra_cuenta_no_se_lee_ni_se_retira(factory):
    mine, other = (asyncio.run(create_account(factory)) for _ in range(2))
    supplier = _supplier(mine)
    _add(factory, supplier)
    document = asyncio.run(add_in_review(factory, mine, DocumentKind.SUPPLIER_INVOICE))
    purchase = _approve(factory, document, supplier)

    async def from_other(uow):
        await uow.purchases.delete_for_document(document.id)
        return await uow.purchases.get_for_document(document.id)

    assert _in_tenant(factory, other, from_other) is None
    read = _in_tenant(factory, mine, lambda uow: uow.purchases.get_for_document(document.id))
    assert read == purchase


@pytest.mark.req("RF-CM-02")
def test_dos_aprobaciones_a_la_vez_no_crean_dos_veces_el_proveedor(app_factory, database):
    tenant_id = asyncio.run(create_account(app_factory))
    documents = [
        asyncio.run(add_in_review(app_factory, tenant_id, DocumentKind.SUPPLIER_INVOICE))
        for _ in range(2)
    ]
    use_case = ApproveDocument(app_factory, FrozenClock(SEED_AT), FakeSubscriptions())
    # Son el mismo documento dos veces (RF-IN-05): se acepta para poder aprobarlos.
    known = frozenset({ReviewReasonCode.POSSIBLE_DUPLICATE})

    def approve(document):
        return use_case.execute(tenant_id, document.id, acknowledged=known)

    async def both():
        return await asyncio.gather(*map(approve, documents), return_exceptions=True)

    results = asyncio.run(both())

    # Según quién llegue antes, la segunda lo encuentra o choca con el NIF; reintentada, enlaza.
    for document, result in zip(documents, results, strict=True):
        if isinstance(result, BaseException):
            assert isinstance(result, DuplicateSupplierTaxIdError)
            asyncio.run(approve(document))
    assert _count(database, tenant_id, "suppliers") == 1
    assert _count(database, tenant_id, "purchase_documents") == 2


def _count(database, tenant_id, table):
    [(count,)] = run_sql(
        database,
        APP_ROLE,
        f"SELECT count(*) FROM {table}",
        tenant_id=tenant_id,
    )
    return count


# ---------------------------------------------------------------- por la API


@pytest.mark.req("RF-CM-01")
@pytest.mark.req("RN-08")
@pytest.mark.req("RN-10")
@pytest.mark.req("RN-14")
def test_aprobar_excluir_y_reabrir_una_compra_por_la_api(database):
    engine = database.engine(APP_ROLE)
    with harness(
        uow_factory=SqlAlchemyUnitOfWorkFactory(engine), database_probe=SqlDatabaseProbe(engine)
    ) as h:
        tenant_id = TenantId(log_in(h, "compras-sql@example.com"))
        document_id = upload_one(h)
        process(h, tenant_id, document_id, outcome=ExtractedDocument(model_supplier_extraction()))
        path = f"/api/documents/{document_id}"
        approved = h.post(f"{path}/approve", {})
        counts = [_count(database, tenant_id, table) for table in _TABLES]
        candidates = h.client.get(f"{path}/supplier-candidates").json()
        excluded = h.post(f"{path}/exclude")
        after_exclude = [_count(database, tenant_id, table) for table in _TABLES]
        reopened = h.post(f"{path}/reopen")
        again = h.post(f"{path}/approve", {})
        jobs = _indexing_jobs(database, document_id)

        switch_to(h, "compras-sql-otra@example.com")
        foreign = h.client.get(f"{path}/supplier-candidates")

    assert approved.status_code == 200, approved.text
    supplier = approved.json()["supplier"]
    assert supplier["tax_id"] == SUPPLIER_NIF
    assert counts == [1, 1, 2, 1, 0, 0]
    assert candidates == {"same_tax_id": supplier, "similar": []}
    assert excluded.status_code == 200, excluded.text
    assert after_exclude == [1, 0, 0, 0, 0, 0]
    assert reopened.json()["status"] == "ready"
    assert again.json()["supplier"] == supplier
    # Las compras no entran en la búsqueda de trabajos parecidos.
    assert jobs == 0
    assert foreign.status_code == 404


_TABLES = (
    "suppliers",
    "purchase_documents",
    "purchase_lines",
    "purchase_vat_rows",
    "historical_invoices",
    "customers",
)


def _indexing_jobs(database, document_id):
    [(count,)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM procrastinate.procrastinate_jobs "
        "WHERE task_name LIKE '%index%' AND args->>'document_id' = :document",
        {"document": str(UUID(document_id))},
    )
    return count


# ---------------------------------------------------------------- índices


_POPULATE = (
    "WITH accounts AS ("
    "  INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at) "
    "  SELECT gen_random_uuid(), NULL, 'standard', NULL, now() FROM generate_series(1, 40) "
    "  RETURNING id) "
    "INSERT INTO suppliers (id, tenant_id, name, created_at) "
    "SELECT gen_random_uuid(), a.id, 'Proveedor ' || md5(a.id::text || g), now() "
    "FROM accounts a CROSS JOIN generate_series(1, 150) g"
)
_SIMILAR = "customer_name_key(name) % customer_name_key('suministros perez')"


@pytest.mark.req("RF-CM-02")
def test_las_consultas_de_proveedores_no_recorren_la_tabla(database):
    """EXPLAIN con 6000 proveedores en 40 cuentas, en una transacción que se deshace."""

    async def plans():
        engine = database.engine(OWNER_ROLE)
        try:
            async with engine.connect() as conn:
                transaction = await conn.begin()
                try:
                    await conn.execute(text(_POPULATE))
                    await conn.execute(text("ANALYZE suppliers"))
                    tenant_id = await conn.scalar(text("SELECT tenant_id FROM suppliers LIMIT 1"))
                    in_account = [
                        json.dumps(
                            await conn.scalar(
                                text(
                                    "EXPLAIN (FORMAT JSON) SELECT id FROM suppliers "
                                    f"WHERE tenant_id = :t AND {condition}"
                                ),
                                {"t": tenant_id},
                            )
                        )
                        for condition in (
                            _SIMILAR,
                            "tax_id = 'A58818501'",
                            "true",
                            # El buscador (``SqlSupplierRepository.search``).
                            (
                                "customer_name_key(name) LIKE '%pere%' "
                                "ORDER BY customer_name_key(name), id LIMIT 20"
                            ),
                        )
                    ]
                    # Sin la cuenta, % solo puede ir por el índice de trigramas:
                    # comprueba que su expresión es la de la consulta.
                    await conn.execute(text("SET LOCAL enable_seqscan = off"))
                    trigram = await conn.scalar(
                        text(f"EXPLAIN (FORMAT JSON) SELECT id FROM suppliers WHERE {_SIMILAR}")
                    )
                    return in_account, json.dumps(trigram)
                finally:
                    await transaction.rollback()
        finally:
            await engine.dispose()

    in_account, trigram = asyncio.run(plans())
    for plan in in_account:
        assert "Seq Scan" not in plan, plan
    assert "ix_suppliers_name_trgm" in trigram, trigram
