"""Listado de compras, su total, proveedores y posible duplicado contra PostgreSQL.

Los repositorios corren también con el doble en memoria, que tiene que hacer lo
mismo (M-08). Los planes son de las consultas que lanza el repositorio.
"""

import asyncio
from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import text

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.purchases import PurchaseCursor
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import TextSource
from kapataz.domain.purchases.ids import PurchaseDocumentId
from kapataz.domain.purchases.model import PurchaseKind
from kapataz.domain.purchases.supplier import SupplierTaxId
from kapataz.domain.purchases.totals import purchase_totals
from tests.billing_support import create_account
from tests.documents_api_support import model_supplier_extraction
from tests.documents_support import new_document
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.plans import query_plan
from tests.purchases_support import CREDIT_NOTE, add_supplier, buy, in_tenant, reviewed
from tests.unit.domain.document_factories import (
    PROFESSIONAL,
    SUPPLIER_NIF,
    money,
    ok,
)

MARCH = DateRange(date(2026, 3, 1), date(2026, 3, 31))


@pytest.fixture(params=["memoria", "postgresql"])
def factory(request):
    if request.param == "memoria":
        return MemoryUnitOfWorkFactory()
    return request.getfixturevalue("app_factory")


@pytest.mark.req("RF-CM-01")
@pytest.mark.req("RN-16")
def test_la_pagina_y_el_total_son_los_del_dominio(factory):
    tenant_id = asyncio.run(create_account(factory))
    perez, other = (add_supplier(factory, tenant_id, name) for name in ("Pérez", "Otro"))
    march = [
        buy(factory, perez, "F-1", date(2026, 3, 1)),
        # Dos el mismo día: decide el id.
        buy(factory, perez, "F-2", date(2026, 3, 2)),
        buy(factory, other, "O-1", date(2026, 3, 2)),
        buy(factory, perez, "A-1", date(2026, 3, 9), kind=DocumentKind.SUPPLIER_DELIVERY_NOTE),
        buy(factory, perez, "AB-1", date(2026, 3, 31), **CREDIT_NOTE),
    ]
    april = buy(factory, perez, "F-3", date(2026, 4, 1))
    everything = [*march, april]

    async def page(uow, **changes):
        filters = {"supplier_id": None, "kind": None, "period": None, "after": None, "limit": 50}
        return await uow.purchases.page(**(filters | changes))

    def ids(items):
        return [item.id for item in items]

    def newest(purchases):
        return [p.id for p in sorted(purchases, key=lambda p: (p.issue_date, p.id), reverse=True)]

    def read(**changes):
        return in_tenant(factory, tenant_id, lambda uow: page(uow, **changes))

    rows = read()
    assert ids(rows) == newest(everything)
    assert ids(read(period=MARCH)) == newest(march)
    assert ids(read(supplier_id=other.id)) == [march[2].id]
    assert ids(read(kind=PurchaseKind.DELIVERY_NOTE)) == [march[3].id]
    paged, after = [], None
    while batch := read(after=after, limit=2):
        paged += ids(batch)
        after = batch[-1].cursor
    assert paged == ids(rows)
    credit = rows[1]
    assert (credit.supplier_name, credit.number, credit.printed_total, credit.is_credit_note) == (
        "Pérez",
        "AB-1",
        money("-115.50"),
        True,
    )

    for supplier_id, period in ((None, None), (perez.id, MARCH), (other.id, None)):
        wanted = [
            p
            for p in sorted(everything, key=lambda p: (p.issue_date, p.id))
            if (supplier_id is None or p.supplier_id == supplier_id)
            and (period is None or p.issue_date in period)
        ]
        totals = in_tenant(
            factory,
            tenant_id,
            lambda uow, s=supplier_id, p=period: uow.purchases.totals(supplier_id=s, period=p),
        )
        assert totals == purchase_totals(wanted)


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_otra_cuenta_no_ve_ni_suma_las_compras_ni_encuentra_al_proveedor(factory):
    mine, other = (asyncio.run(create_account(factory)) for _ in range(2))
    supplier = add_supplier(factory, mine, tax_id=SUPPLIER_NIF)
    purchase = buy(factory, supplier, "F-1", date(2026, 3, 1))
    twin = reviewed(factory, other, minutes=5, number=ok("F-1"), issue_date=ok(date(2026, 3, 1)))

    async def from_other(uow):
        return (
            await uow.purchases.page(
                supplier_id=supplier.id, kind=None, period=None, after=None, limit=5
            ),
            await uow.purchases.totals(supplier_id=None, period=None),
            await uow.suppliers.search(None, tax_id=None, limit=5),
            await uow.documents.find_duplicate(twin),
        )

    assert in_tenant(factory, other, from_other) == ((), purchase_totals(()), (), None)
    # La dueña sí ve todo eso: lo vacío de antes no es que la consulta no encuentre nada.
    page, totals, suppliers, _ = in_tenant(factory, mine, from_other)
    assert ([item.id for item in page], totals, [s.id for s in suppliers]) == (
        [purchase.id],
        purchase_totals((purchase,)),
        [supplier.id],
    )


@pytest.mark.req("RF-CM-02")
def test_la_busqueda_de_proveedores_no_usa_comodines_y_encuentra_por_nif(factory):
    tenant_id = asyncio.run(create_account(factory))
    for name, tax_id in (("Suministros Pérez", SUPPLIER_NIF), ("Almacén 100%", None)):
        add_supplier(factory, tenant_id, name, tax_id)

    def names(wanted, tax_id=None, limit=5):
        found = in_tenant(
            factory,
            tenant_id,
            lambda uow: uow.suppliers.search(wanted, tax_id=tax_id, limit=limit),
        )
        return [supplier.name for supplier in found]

    assert names(None) == ["Almacén 100%", "Suministros Pérez"]
    assert names(None, limit=1) == ["Almacén 100%"]
    assert names("PEREZ") == ["Suministros Pérez"]
    assert names("0%") == ["Almacén 100%"]
    assert names("_") == []
    assert names(SUPPLIER_NIF, SupplierTaxId(SUPPLIER_NIF)) == ["Suministros Pérez"]


# ---------------------------------------------------------------- posible duplicado


@pytest.mark.req("RF-IN-05")
def test_avisa_el_que_se_subio_despues_y_el_aprobado_siempre_cuenta(factory):
    tenant_id = asyncio.run(create_account(factory))
    first, second = (reviewed(factory, tenant_id, minutes=m) for m in (1, 2))
    unrelated = reviewed(factory, tenant_id, minutes=0, number=ok("2025-0099"))

    def find(document):
        return in_tenant(factory, tenant_id, lambda uow: uow.documents.find_duplicate(document))

    assert [find(d) for d in (first, second, unrelated)] == [None, first.id, None]

    flagged = second.with_duplicate(first.id)
    in_tenant(factory, tenant_id, lambda uow: uow.documents.save(flagged))
    stored = in_tenant(factory, tenant_id, lambda uow: uow.documents.get(second.id))
    [summary, *_] = in_tenant(
        factory,
        tenant_id,
        lambda uow: uow.documents.list_page(statuses=None, after=None, limit=5),
    )
    assert stored == flagged
    assert (summary.id, summary.duplicate_of, summary.quick_confirm) == (second.id, first.id, False)

    # Un excluido no cuenta: ya no hay otro.
    in_tenant(factory, tenant_id, lambda uow: uow.documents.save(first.exclude()))
    assert find(second) is None


# ---------------------------------------------------------------- índices

_ACCOUNTS = 20
_PURCHASES = 400
_POPULATE = (
    (
        "INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at) "
        "SELECT id, NULL, 'standard', NULL, now() FROM unnest(CAST(:ids AS uuid[])) AS id"
    ),
    (
        "INSERT INTO suppliers (id, tenant_id, name, created_at) "
        "SELECT gen_random_uuid(), t.id, 'Proveedor ' || g, now() "
        "FROM unnest(CAST(:ids AS uuid[])) AS t(id) CROSS JOIN generate_series(1, 10) g"
    ),
    (
        "INSERT INTO source_documents (id, tenant_id, filename, content_hash, status, origin, "
        "uploaded_at, duplicate_key) "
        "SELECT gen_random_uuid(), t.id, 'Documento.pdf', md5(t.id::text || g) || md5(g::text), "
        "'uploaded', 'pdf', now(), md5(g::text) || md5(t.id::text) "
        "FROM unnest(CAST(:ids AS uuid[])) AS t(id) "
        f"CROSS JOIN generate_series(1, {_PURCHASES}) g"
    ),
    (
        "INSERT INTO purchase_documents (id, tenant_id, source_document_id, supplier_id, kind, "
        "number, issue_date, printed_total, line_count, vat_row_count, approved_at) "
        "SELECT gen_random_uuid(), d.tenant_id, d.id, "
        "(ARRAY(SELECT s.id FROM suppliers s WHERE s.tenant_id = d.tenant_id))[1 + n % 10], "
        "'invoice', 'F-' || n, DATE '2020-01-01' + (n * 5)::int, 12100, 1, 1, now() "
        "FROM (SELECT id, tenant_id, row_number() OVER (PARTITION BY tenant_id ORDER BY id) AS n "
        "      FROM source_documents WHERE tenant_id = ANY(CAST(:ids AS uuid[]))) d"
    ),
    (
        "INSERT INTO purchase_vat_rows (id, tenant_id, purchase_document_id, position, rate, base, "
        "tax) SELECT gen_random_uuid(), p.tenant_id, p.id, 0, 21, 10000, 2100 "
        "FROM purchase_documents p WHERE p.tenant_id = ANY(CAST(:ids AS uuid[]))"
    ),
)


async def _seed(database):
    """8000 compras en 20 cuentas. Sin los triggers, que piden documentos aprobados."""
    engine = database.engine(OWNER_ROLE)
    triggers = "ALTER TABLE {} {} TRIGGER USER"
    tables = ("purchase_documents", "purchase_vat_rows", "source_documents")
    ids = [str(uuid4()) for _ in range(_ACCOUNTS)]
    try:
        async with engine.begin() as conn:
            for table in tables:
                await conn.execute(text(triggers.format(table, "DISABLE")))
            for statement in _POPULATE:
                await conn.execute(text(statement), {"ids": ids})
            for table in tables:
                await conn.execute(text(triggers.format(table, "ENABLE")))
            row = (
                await conn.execute(
                    text(
                        "SELECT tenant_id, supplier_id FROM purchase_documents "
                        "WHERE tenant_id = CAST(:t AS uuid) LIMIT 1"
                    ),
                    {"t": ids[0]},
                )
            ).one()
            await conn.execute(text(f"ANALYZE suppliers, {', '.join(tables)}"))
            return row.tenant_id, row.supplier_id
    finally:
        await engine.dispose()


@pytest.mark.req("RF-CM-01")
@pytest.mark.req("RF-IN-05")
def test_las_consultas_de_compras_y_duplicados_van_por_indice(database):
    async def plans():
        tenant_id, supplier_id = await _seed(database)
        cursor = PurchaseCursor(date(2024, 1, 1), PurchaseDocumentId(uuid4()))
        document = replace(new_document(tenant_id), id=SourceDocumentId(uuid4())).mark_read(
            TextSource.PDF_TEXT
        )
        document = document.record_extraction(
            model_supplier_extraction(), professional_tax_id=PROFESSIONAL
        )
        engine = database.engine(APP_ROLE)

        def page(supplier, after):
            return query_plan(
                engine,
                tenant_id,
                "FROM purchase_documents",
                lambda uow: uow.purchases.page(
                    supplier_id=supplier, kind=None, period=None, after=after, limit=31
                ),
            )

        try:
            return {
                "todas": await page(None, None),
                "siguiente": await page(None, cursor),
                "proveedor": await page(supplier_id, None),
                "total": await query_plan(
                    engine,
                    tenant_id,
                    "sum(purchase_vat_rows",
                    lambda uow: uow.purchases.totals(
                        supplier_id=supplier_id,
                        period=DateRange(date(2020, 1, 1), date(2020, 12, 31)),
                    ),
                ),
                "duplicado": await query_plan(
                    engine,
                    tenant_id,
                    "duplicate_key =",
                    lambda uow: uow.documents.find_duplicate(document),
                ),
            }
        finally:
            await engine.dispose()

    found = asyncio.run(plans())
    indexes = {
        "todas": "ix_purchase_documents_tenant_id_issue_date",
        "siguiente": "ix_purchase_documents_tenant_id_issue_date",
        "proveedor": "ix_purchase_documents_tenant_id_supplier_id",
        "total": "ix_purchase_documents_tenant_id_supplier_id",
        "duplicado": "ix_source_documents_tenant_id_duplicate_key",
    }
    for name, nodes in found.items():
        assert indexes[name] in {node.get("Index Name") for node in nodes}, (name, nodes)
        # Esta base solo tiene un puñado de proveedores: leerlos enteros es lo barato.
        # Sus consultas, con 6000, se miran en test_compras_confirmadas.py.
        scanned = {node["Relation Name"] for node in nodes if node["Node Type"] == "Seq Scan"}
        assert scanned <= {"suppliers"}, (name, nodes)
    # Las páginas salen del índice en orden, sin ordenar todas las compras de la cuenta.
    for name in ("todas", "siguiente", "proveedor"):
        assert "Sort" not in {node["Node Type"] for node in found[name]}, found[name]
