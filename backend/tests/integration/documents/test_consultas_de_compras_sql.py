"""``PurchaseQueries`` contra PostgreSQL: lo mismo que el doble, aislado, acotado y por índice.

Las reglas (qué suma, cuál es el último precio) son del dominio y se prueban
aparte; aquí, que la consulta le da las filas que tocan.
"""

import asyncio
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import text

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.ports.repositories import TenantNotSetError
from kapataz.application.use_cases.documents.exclude_document import ExcludeDocument
from kapataz.application.use_cases.purchases.get_cost_price import GetCostPrice
from kapataz.application.use_cases.purchases.total_purchased import TotalPurchased
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.purchases.cost_price import latest_cost_prices
from kapataz.domain.purchases.totals import purchase_totals
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.persistence.bounded_queries import STATEMENT_TIMEOUT
from kapataz.infrastructure.persistence.purchase_queries import SqlPurchaseQueries
from kapataz.infrastructure.persistence.suspicious_sources import SqlSuspiciousSources
from kapataz.infrastructure.persistence.tenant_scope import TenantScope
from tests.billing_support import create_account
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.plans import query_plan
from tests.purchases_support import CREDIT_NOTE, add_supplier, buy, in_tenant, priced_line
from tests.unit.domain.document_factories import cost_prices_of

YEAR = DateRange(date(2026, 1, 1), date(2026, 12, 31))
YEAR_2022 = DateRange(date(2022, 1, 1), date(2022, 12, 31))
CABLE = "Cable eléctrico H07V-K 2,5 mm"


@pytest.fixture(params=["memoria", "postgresql"])
def factory(request):
    if request.param == "memoria":
        return MemoryUnitOfWorkFactory()
    return request.getfixturevalue("app_factory")


def _cable(price, *, concept=CABLE, **line):
    return {"lines": priced_line(concept, price, **line)}


@pytest.mark.req("RF-CM-03")
@pytest.mark.req("RN-16")
def test_lo_que_suma_son_las_facturas_del_periodo_de_la_mas_reciente_a_la_mas_antigua(factory):
    tenant_id = asyncio.run(create_account(factory))
    perez, lopez = (add_supplier(factory, tenant_id, name) for name in ("Pérez", "López"))
    counted = [
        buy(factory, perez, "F-1", date(2026, 1, 1)),
        buy(factory, lopez, "L-1", date(2026, 3, 2)),
        buy(factory, perez, "AB-1", date(2026, 12, 31), **CREDIT_NOTE),
    ]
    buy(factory, perez, "A-1", date(2026, 3, 9), kind=DocumentKind.SUPPLIER_DELIVERY_NOTE)
    buy(factory, perez, "O-1", date(2026, 3, 9), kind=DocumentKind.SUPPLIER_OFFER)
    buy(factory, perez, "F-0", date(2025, 12, 31))

    def read(supplier_id=None, limit=50):
        return in_tenant(
            factory,
            tenant_id,
            lambda uow: uow.purchase_queries.counted_purchases(
                period=YEAR, supplier_id=supplier_id, limit=limit
            ),
        )

    found = read()
    assert [p.id for p in found] == [p.id for p in reversed(counted)]
    assert purchase_totals(reversed(found)) == purchase_totals(counted)
    assert [(p.supplier_name, p.ref.number) for p in read(lopez.id)] == [("López", "L-1")]
    assert [p.id for p in read(limit=1)] == [counted[-1].id]
    assert found[0].ref.source_document_id == counted[-1].source_document_id


@pytest.mark.req("RF-CM-04")
def test_las_lineas_de_un_concepto_dan_el_precio_de_coste_del_dominio(factory):
    tenant_id = asyncio.run(create_account(factory))
    perez, lopez = (add_supplier(factory, tenant_id, name) for name in ("Pérez", "López"))
    bought = [
        buy(factory, perez, "F-1", date(2026, 1, 1), **_cable("0.5000")),
        buy(factory, perez, "F-2", date(2026, 5, 1), **_cable("0.1234", discount="10")),
        buy(factory, perez, "F-3", date(2026, 4, 1), **_cable("12.00", unit="rollo")),
        buy(
            factory,
            lopez,
            "O-1",
            date(2026, 6, 1),
            kind=DocumentKind.SUPPLIER_OFFER,
            **_cable("0.4000"),
        ),
    ]
    buy(factory, lopez, "L-1", date(2026, 7, 1), **_cable("3.00", concept="Cable coaxial"))

    def prices(concept, supplier_id=None):
        result = asyncio.run(
            GetCostPrice(factory).execute(tenant_id, concept, supplier_id=supplier_id)
        )
        return [item.price for item in result.prices]

    # La primera línea es la del cable; la segunda completa la factura.
    wanted = latest_cost_prices(cost_prices_of(p)[0] for p in bought)
    assert prices("cable ELECTRICO") == list(wanted)
    assert len(wanted) == 3
    assert prices("cable eléctrico", perez.id) == [p for p in wanted if p.supplier_id == perez.id]
    # Todas las palabras, no alguna; y sin palabras con significado, nada.
    assert prices("cable eléctrico coaxial") == []
    assert prices("de la") == []


@pytest.mark.req("RF-CM-04")
def test_la_referencia_del_articulo_es_exacta_y_admite_minusculas(factory):
    tenant_id = asyncio.run(create_account(factory))
    supplier = add_supplier(factory, tenant_id)
    for number, reference in (("F-1", "CAB25"), ("F-2", "CAB25X"), ("F-3", None)):
        lines = _cable("0.5000", reference=reference)
        buy(factory, supplier, number, date(2026, 1, 1), **lines)

    def numbers(wanted):
        found = in_tenant(
            factory,
            tenant_id,
            lambda uow: uow.purchase_queries.lines_by_reference(wanted, supplier_id=None, limit=9),
        )
        return [match.ref.number for match in found]

    assert numbers("CAB25") == numbers("cab25") == ["F-1"]
    assert numbers("CAB") == numbers("CAB%") == []


@pytest.mark.req("RF-CO-05")
@pytest.mark.req("RF-CM-02")
def test_los_proveedores_salen_por_parecido_y_sin_comodines(factory):
    tenant_id = asyncio.run(create_account(factory))
    for name in ("Suministros Pérez", "Almacén 100%", "Suministros Peres e Hijos"):
        add_supplier(factory, tenant_id, name)

    def names(wanted, limit=5):
        found = in_tenant(
            factory,
            tenant_id,
            lambda uow: uow.purchase_queries.search_suppliers(wanted, limit=limit),
        )
        return [match.name for match in found]

    assert names("suministros perez")[0] == "Suministros Pérez"
    assert "Suministros Peres e Hijos" in names("suministros perez")
    assert names("suministros perez", limit=1) == ["Suministros Pérez"]
    assert names("0%") == ["Almacén 100%"]
    assert names("_") == []


@pytest.mark.req("RN-08")
def test_excluir_el_documento_retira_su_precio_y_su_importe(factory):
    tenant_id = asyncio.run(create_account(factory))
    supplier = add_supplier(factory, tenant_id)
    old = buy(factory, supplier, "F-1", date(2026, 1, 1), **_cable("0.5000"))
    new = buy(factory, supplier, "F-2", date(2026, 5, 1), **_cable("0.9000"))

    def read():
        prices = asyncio.run(GetCostPrice(factory).execute(tenant_id, "cable")).prices
        total = asyncio.run(TotalPurchased(factory).execute(tenant_id, period=YEAR))
        return [p.ref.purchase_id for p in prices], total.totals.documents

    assert read() == ([new.id], (new.id, old.id))
    asyncio.run(
        ExcludeDocument(factory, FakeSubscriptions()).execute(tenant_id, new.source_document_id)
    )
    assert read() == ([old.id], (old.id,))


# ------------------------------------------------------------------- aislamiento


class _OtherTenantScope(TenantScope):
    """Un adaptador que se equivocara de cuenta en sus filtros: RLS es la segunda barrera."""

    def __init__(self, filter_tenant) -> None:
        super().__init__()
        self.set(filter_tenant)


async def _everything(queries):
    return (
        await queries.search_suppliers("Pérez", limit=9),
        await queries.counted_purchases(period=YEAR, supplier_id=None, limit=9),
        await queries.lines_by_concept("cable", supplier_id=None, limit=9),
        await queries.lines_by_reference("CAB25", supplier_id=None, limit=9),
    )


@pytest.mark.req("RN-10")
@pytest.mark.req("RNF-13")
@pytest.mark.owasp("A01")
def test_otra_cuenta_no_ve_nada_y_rls_basta_aunque_el_codigo_filtrara_mal(app_factory):
    mine, other = (asyncio.run(create_account(app_factory)) for _ in range(2))
    supplier = add_supplier(app_factory, mine, "Suministros Pérez")
    buy(
        app_factory,
        supplier,
        "F-1",
        date(2026, 3, 1),
        **_cable("0.5000", reference="CAB25"),
    )

    async def filtering_by_mine(uow):
        # La transacción es de la otra cuenta (RLS); el filtro del código pide la mía.
        return await _everything(SqlPurchaseQueries(uow._session, _OtherTenantScope(mine)))

    nothing = ((), (), (), ())
    owner = in_tenant(app_factory, mine, lambda uow: _everything(uow.purchase_queries))
    assert [len(rows) for rows in owner] == [1, 1, 1, 1]
    assert in_tenant(app_factory, other, lambda uow: _everything(uow.purchase_queries)) == nothing
    assert in_tenant(app_factory, other, filtering_by_mine) == nothing

    async def without_tenant():
        async with app_factory() as uow:
            await uow.purchase_queries.search_suppliers("Pérez", limit=1)

    with pytest.raises(TenantNotSetError):
        asyncio.run(without_tenant())


@pytest.mark.req("RN-05")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("LLM01")
def test_un_proveedor_con_una_compra_sospechosa_se_marca_solo_en_su_cuenta(database, app_factory):
    mine, other = (asyncio.run(create_account(app_factory)) for _ in range(2))
    bad, good = (add_supplier(app_factory, mine, name) for name in ("Pérez", "López"))
    flagged = buy(app_factory, bad, "F-1", date(2026, 3, 1))
    buy(app_factory, good, "L-1", date(2026, 3, 1))

    async def run():
        owner, app = database.engine(OWNER_ROLE), database.engine(APP_ROLE)
        try:
            async with owner.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE source_documents SET suspicious_content = "
                        """'["instrucciones"]'::jsonb WHERE id = :id"""
                    ),
                    {"id": flagged.source_document_id},
                )
            sources = SqlSuspiciousSources(app)
            return [
                await sources.any_suspicious(tenant, documents=(), customers=(), suppliers=wanted)
                for tenant, wanted in (
                    (mine, [bad.id]),
                    (mine, [good.id, bad.id]),
                    (mine, [good.id]),
                    (other, [bad.id]),
                    (mine, []),
                )
            ]
        finally:
            await owner.dispose()
            await app.dispose()

    assert asyncio.run(run()) == [True, True, False, False, False]


# -------------------------------------------------------------- límites e índices


@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("LLM10")
def test_todas_las_consultas_fijan_el_tiempo_maximo(app_factory, monkeypatch):
    tenant_id = asyncio.run(create_account(app_factory))
    during = []
    run_statement = SqlPurchaseQueries._run

    async def spy(self, *args):
        during.append((await self._session.execute(text("SHOW statement_timeout"))).scalar_one())
        return await run_statement(self, *args)

    monkeypatch.setattr(SqlPurchaseQueries, "_run", spy)

    in_tenant(app_factory, tenant_id, lambda uow: _everything(uow.purchase_queries))

    assert during == [STATEMENT_TIMEOUT] * 4


_ACCOUNTS, _PURCHASES = 20, 400
_POPULATE = (
    (
        "INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at) "
        "SELECT id, NULL, 'standard', NULL, now() FROM unnest(CAST(:ids AS uuid[])) AS id"
    ),
    (
        "INSERT INTO suppliers (id, tenant_id, name, created_at) "
        "SELECT gen_random_uuid(), t.id, 'Suministros ' || md5(g::text), now() "
        "FROM unnest(CAST(:ids AS uuid[])) AS t(id) CROSS JOIN generate_series(1, 300) g"
    ),
    (
        "INSERT INTO source_documents (id, tenant_id, filename, content_hash, status, origin, "
        "uploaded_at) SELECT gen_random_uuid(), t.id, 'Documento.pdf', "
        "md5(t.id::text || g) || md5(g::text), 'uploaded', 'pdf', now() "
        "FROM unnest(CAST(:ids AS uuid[])) AS t(id) "
        f"CROSS JOIN generate_series(1, {_PURCHASES}) g"
    ),
    (
        "INSERT INTO purchase_documents (id, tenant_id, source_document_id, supplier_id, kind, "
        "number, issue_date, printed_total, line_count, vat_row_count, approved_at) "
        "SELECT gen_random_uuid(), d.tenant_id, d.id, "
        "(ARRAY(SELECT s.id FROM suppliers s WHERE s.tenant_id = d.tenant_id))[1 + n % 10], "
        "'invoice', 'F-' || n, DATE '2020-01-01' + (n * 5)::int, 12100, 5, 1, now() "
        "FROM (SELECT id, tenant_id, row_number() OVER (PARTITION BY tenant_id ORDER BY id) AS n "
        "      FROM source_documents WHERE tenant_id = ANY(CAST(:ids AS uuid[]))) d"
    ),
    (
        "INSERT INTO purchase_vat_rows (id, tenant_id, purchase_document_id, position, rate, base, "
        "tax) SELECT gen_random_uuid(), p.tenant_id, p.id, 0, 21, 10000, 2100 "
        "FROM purchase_documents p WHERE p.tenant_id = ANY(CAST(:ids AS uuid[]))"
    ),
    # Cinco líneas por compra, con palabras y referencias que se repiten poco.
    (
        "INSERT INTO purchase_lines (id, tenant_id, purchase_document_id, position, description, "
        "item_reference, quantity, unit, unit_price, amount) "
        "SELECT gen_random_uuid(), p.tenant_id, p.id, g, "
        "'Material ' || md5((hashtext(p.id::text) % 500 + g)::text), "
        "'R' || abs(hashtext(p.id::text) % 500) || g, 1, 'ud', 1.5, 150 "
        "FROM purchase_documents p CROSS JOIN generate_series(0, 4) g "
        "WHERE p.tenant_id = ANY(CAST(:ids AS uuid[]))"
    ),
)
_TABLES = ("source_documents", "purchase_documents", "purchase_vat_rows", "purchase_lines")


async def _seed(database):
    """8000 compras y 40.000 líneas en 20 cuentas, sin los triggers del documento aprobado."""
    engine = database.engine(OWNER_ROLE)
    ids = [str(uuid4()) for _ in range(_ACCOUNTS)]
    try:
        async with engine.begin() as conn:
            for table in _TABLES:
                await conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
            for statement in _POPULATE:
                await conn.execute(text(statement), {"ids": ids})
            for table in _TABLES:
                await conn.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
            row = (
                await conn.execute(
                    text(
                        "SELECT p.tenant_id, p.supplier_id, s.name, l.description, "
                        "l.item_reference FROM purchase_documents p "
                        "JOIN suppliers s ON s.id = p.supplier_id "
                        "JOIN purchase_lines l ON l.purchase_document_id = p.id "
                        "WHERE p.tenant_id = CAST(:t AS uuid) LIMIT 1"
                    ),
                    {"t": ids[0]},
                )
            ).one()
            await conn.execute(text(f"ANALYZE suppliers, {', '.join(_TABLES)}"))
            return row
    finally:
        await engine.dispose()


@pytest.mark.req("RF-CM-03")
@pytest.mark.req("RF-CM-04")
def test_las_consultas_van_por_indice(database):
    async def plans():
        row = await _seed(database)
        month = DateRange(date(2022, 3, 1), date(2022, 3, 31))
        # Lo que lanza cada consulta, con un trozo de su SQL para reconocerla.
        actions = {
            "proveedores": (
                "similarity(",
                lambda q: q.search_suppliers(row.name, limit=5),
            ),
            "periodo": (
                "sum(purchase_vat_rows",
                lambda q: q.counted_purchases(period=month, supplier_id=None, limit=51),
            ),
            "de un proveedor": (
                "sum(purchase_vat_rows",
                lambda q: q.counted_purchases(
                    period=YEAR_2022, supplier_id=row.supplier_id, limit=51
                ),
            ),
            "concepto": (
                "plainto_tsquery",
                lambda q: q.lines_by_concept(row.description, supplier_id=None, limit=51),
            ),
            "referencia": (
                "item_reference IN",
                lambda q: q.lines_by_reference(row.item_reference, supplier_id=None, limit=51),
            ),
        }
        engine = database.engine(APP_ROLE)
        try:
            return {
                name: await query_plan(
                    engine, row.tenant_id, marker, lambda uow, a=action: a(uow.purchase_queries)
                )
                for name, (marker, action) in actions.items()
            }
        finally:
            await engine.dispose()

    found = asyncio.run(plans())

    indexes = {
        # Con RLS, PostgreSQL no usa un índice de texto o de trigramas (``@@`` y ``%`` no son
        # *leakproof*): lee las filas de la cuenta, y solo esas.
        "proveedores": "uq_suppliers_tenant_id_tax_id",
        "periodo": "ix_purchase_documents_tenant_id_issue_date",
        "de un proveedor": "ix_purchase_documents_tenant_id_supplier_id",
        "concepto": "uq_purchase_lines_position",
        "referencia": "ix_purchase_lines_tenant_id_item_reference",
    }
    for name, nodes in found.items():
        assert indexes[name] in {node.get("Index Name") for node in nodes}, (name, nodes)
        scanned = {node["Relation Name"] for node in nodes if node["Node Type"] == "Seq Scan"}
        assert not scanned, (name, nodes)
