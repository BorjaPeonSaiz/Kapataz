"""Tablas de las compras (migración 0028, ADR-036): solo lectura, cuentas y permisos.

Una compra es lo impreso y no cambia, ni siquiera por SQL directo como
propietario: solo se reasigna su proveedor al confirmar una fusión (RF-CM-02).
Sus líneas y su desglose no se modifican, no se borran sueltos ni se les añade
nada después. Nace al aprobar su documento y se borra entera al excluirlo
(RN-08, migración 0030). Ninguna fila cruza de una cuenta a otra (RN-10).
"""

import asyncio
from uuid import uuid4

import pytest

from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.extraction import DocumentKind
from tests.billing_support import add_customer, create_account
from tests.documents_support import add_in_review
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.purchases_support import (
    add_purchase,
    approve_statement,
    purchase_statements,
    supplier_insert,
)
from tests.integration.persistence.sql_support import attempt, run_transaction

_TABLES = ("suppliers", "purchase_documents", "purchase_lines", "purchase_vat_rows")
_CHILDREN = ("purchase_lines", "purchase_vat_rows")
_INSUFFICIENT_PRIVILEGE = "42501"
_CHECK_VIOLATION = "23514"
_FOREIGN_KEY_VIOLATION = "23503"
_UNIQUE_VIOLATION = "23505"

# Un valor distinto del que hay, por tipo de columna. Las CHECK no llegan a
# evaluarse: el trigger BEFORE rechaza antes.
_CHANGED = {
    "uuid": "gen_random_uuid()",
    "character varying": "COALESCE({c}, '') || 'X'",
    "date": "COALESCE({c}, DATE '2000-01-01') + 1",
    "integer": "COALESCE({c}, 0) + 1",
    "numeric": "COALESCE({c}, 0) + 1",
    "timestamp with time zone": "COALESCE({c}, now()) + interval '1 day'",
}


def _ready(app_factory, tenant_id, kind=DocumentKind.SUPPLIER_INVOICE):
    """Un documento de un proveedor listo para aprobar."""
    return asyncio.run(add_in_review(app_factory, tenant_id, kind)).id


def _new_account_document(app_factory, kind=DocumentKind.SUPPLIER_INVOICE):
    tenant_id = asyncio.run(create_account(app_factory))
    return tenant_id, _ready(app_factory, tenant_id, kind)


@pytest.fixture
def purchase(app_factory, database):
    """Una cuenta con un documento y su factura de compra, y su segundo proveedor."""
    tenant_id, document_id = _new_account_document(app_factory)
    seeded = add_purchase(database, tenant_id, document_id)
    other_supplier = uuid4()
    run_transaction(
        database,
        APP_ROLE,
        [supplier_insert(tenant_id, other_supplier, tax_id=None)],
        tenant_id=tenant_id,
    )
    return tenant_id, document_id, seeded, other_supplier


def _count(database, table: str, tenant_id, *, role: str = APP_ROLE, as_tenant=None) -> int:
    rows = run_sql(
        database,
        role,
        f"SELECT count(*) FROM {table} WHERE tenant_id = :tenant",
        {"tenant": tenant_id},
        tenant_id=tenant_id if as_tenant is None else as_tenant,
    )
    return int(rows[0][0])


def _columns(database, table: str) -> list[tuple[str, str]]:
    return [
        (name, data_type)
        for name, data_type in run_sql(
            database,
            OWNER_ROLE,
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t ORDER BY ordinal_position",
            {"t": table},
        )
    ]


# ---------------------------------------------------------------- solo lectura


@pytest.mark.req("RF-CM-01")
def test_ninguna_columna_de_la_compra_salvo_el_proveedor_cambia_con_kzc01(database, purchase):
    _, _, seeded, _ = purchase
    columns = [c for c in _columns(database, "purchase_documents") if c[0] != "supplier_id"]
    assert len(columns) >= 10  # el recorrido no sale vacío

    for name, data_type in columns:
        value = _CHANGED[data_type].format(c=name)
        rejection = attempt(
            database,
            OWNER_ROLE,
            [
                (
                    f"UPDATE purchase_documents SET {name} = {value} WHERE id = :id",
                    {"id": seeded.purchase_id},
                )
            ],
        )
        assert rejection is not None, name
        assert rejection.sqlstate == "KZC01", (name, rejection)


@pytest.mark.req("RF-CM-02")
def test_la_fusion_de_proveedores_cambia_solo_el_proveedor(database, purchase):
    tenant_id, _, seeded, other_supplier = purchase
    run_sql(
        database,
        APP_ROLE,
        "UPDATE purchase_documents SET supplier_id = :supplier WHERE id = :id",
        {"supplier": other_supplier, "id": seeded.purchase_id},
        tenant_id=tenant_id,
    )
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT supplier_id FROM purchase_documents WHERE id = :id",
        {"id": seeded.purchase_id},
    )
    assert rows == [(other_supplier,)]
    # El rol de la aplicación no puede cambiar nada más, ni siquiera intentarlo.
    rejection = attempt(
        database,
        APP_ROLE,
        [("UPDATE purchase_documents SET number = 'X' WHERE id = :id", {"id": seeded.purchase_id})],
        tenant_id=tenant_id,
    )
    assert rejection is not None
    assert rejection.sqlstate == _INSUFFICIENT_PRIVILEGE


@pytest.mark.req("RF-CM-01")
@pytest.mark.parametrize("table", _CHILDREN)
def test_lineas_y_desglose_no_se_modifican_ni_se_borran_sueltos(database, purchase, table):
    _, _, seeded, _ = purchase
    row_id = seeded.line_ids[0] if table == "purchase_lines" else seeded.vat_row_id
    for statement in (
        f"UPDATE {table} SET position = position WHERE id = :id",
        f"DELETE FROM {table} WHERE id = :id",
    ):
        rejection = attempt(database, OWNER_ROLE, [(statement, {"id": row_id})])
        assert rejection is not None, statement
        assert rejection.sqlstate == "KZC01", (statement, rejection)


@pytest.mark.req("RF-CM-01")
def test_no_se_anade_una_linea_despues_de_confirmarla(database, purchase):
    tenant_id, _, seeded, _ = purchase
    rejection = attempt(
        database,
        APP_ROLE,
        [
            (
                (
                    "INSERT INTO purchase_lines (id, tenant_id, purchase_document_id, position, "
                    "description) VALUES (gen_random_uuid(), :tenant, :purchase, 2, 'Más cable')"
                ),
                {"tenant": tenant_id, "purchase": seeded.purchase_id},
            )
        ],
        tenant_id=tenant_id,
    )
    assert rejection is not None
    assert rejection.sqlstate == "KZC01"


@pytest.mark.req("RF-CM-01")
def test_una_compra_sin_todas_sus_filas_no_se_confirma(app_factory, database):
    tenant_id, document_id = _new_account_document(app_factory)
    supplier_id, purchase_id = uuid4(), uuid4()
    statements = purchase_statements(
        tenant_id, document_id, supplier_id, purchase_id, (uuid4(), uuid4()), uuid4()
    )
    # Sin la fila de IVA que dice tener.
    rejection = attempt(
        database,
        APP_ROLE,
        [
            supplier_insert(tenant_id, supplier_id),
            approve_statement(document_id),
            *statements[:-1],
        ],
        tenant_id=tenant_id,
    )
    assert rejection is not None
    assert rejection.sqlstate == "KZC01"
    # Con todas, sí.
    assert (
        attempt(
            database,
            APP_ROLE,
            [
                supplier_insert(tenant_id, supplier_id),
                approve_statement(document_id),
                *statements,
            ],
            tenant_id=tenant_id,
        )
        is None
    )


@pytest.mark.req("RF-CM-01")
@pytest.mark.parametrize("table", ["purchase_documents", *_CHILDREN])
def test_truncate_rechazado(database, table):
    rejection = attempt(database, OWNER_ROLE, [(f"TRUNCATE {table} CASCADE", {})])
    assert rejection is not None
    assert rejection.sqlstate == "KZF00"


# ---------------------------------------------------------------- exclusión


@pytest.mark.req("RN-08")
def test_borrar_la_compra_se_lleva_sus_filas_en_la_misma_transaccion(database, purchase):
    tenant_id, document_id, seeded, _ = purchase
    delete = ("DELETE FROM purchase_documents WHERE id = :id", {"id": seeded.purchase_id})
    # Sola no se borra: un documento aprobado tiene su compra.
    rejection = attempt(database, APP_ROLE, [delete], tenant_id=tenant_id)
    assert rejection is not None
    assert rejection.sqlstate == "KZF08"

    run_transaction(
        database,
        APP_ROLE,
        [
            delete,
            (
                (
                    "UPDATE source_documents SET status = 'excluded', approved_at = NULL "
                    "WHERE id = :id"
                ),
                {"id": document_id},
            ),
        ],
        tenant_id=tenant_id,
    )
    for table in ("purchase_documents", *_CHILDREN):
        assert _count(database, table, tenant_id) == 0, table
    # El proveedor se queda: puede tener otras compras.
    assert _count(database, "suppliers", tenant_id) == 2


@pytest.mark.req("RN-08")
def test_borrar_el_documento_fuente_borra_su_compra(database, purchase):
    tenant_id, document_id, _, _ = purchase
    run_sql(
        database,
        OWNER_ROLE,
        "DELETE FROM source_documents WHERE id = :id",
        {"id": document_id},
    )
    for table in ("purchase_documents", *_CHILDREN):
        assert _count(database, table, tenant_id, role=OWNER_ROLE) == 0, table


# ---------------------------------------------------------------- cuentas y restricciones


@pytest.mark.req("RN-10")
def test_otra_cuenta_no_ve_las_compras_ni_las_enlaza(app_factory, database, purchase):
    tenant_id, document_id, seeded, _ = purchase
    other_tenant, other_document = _new_account_document(app_factory)

    for table in _TABLES:
        assert _count(database, table, tenant_id) > 0, table
        assert _count(database, table, tenant_id, as_tenant=other_tenant) == 0, table

    # Una compra de la otra cuenta con el proveedor o el documento de esta.
    for supplier, document in ((seeded.supplier_id, other_document), (uuid4(), document_id)):
        statements = purchase_statements(
            other_tenant, document, supplier, uuid4(), (uuid4(), uuid4()), uuid4()
        )
        statements.insert(0, approve_statement(document))
        if supplier != seeded.supplier_id:
            statements = [supplier_insert(other_tenant, supplier), *statements]
        rejection = attempt(database, APP_ROLE, statements, tenant_id=other_tenant)
        assert rejection is not None
        assert rejection.sqlstate == _FOREIGN_KEY_VIOLATION, rejection


@pytest.mark.req("RF-CM-02")
def test_el_nif_del_proveedor_es_unico_por_cuenta_y_aparte_de_los_clientes(
    app_factory, database, purchase
):
    tenant_id, _, _, _ = purchase
    # El mismo NIF ya es proveedor: no se repite en la cuenta.
    rejection = attempt(
        database, APP_ROLE, [supplier_insert(tenant_id, uuid4())], tenant_id=tenant_id
    )
    assert rejection is not None
    assert rejection.sqlstate == _UNIQUE_VIOLATION
    # Pero puede ser también cliente de la cuenta, y proveedor de otra.
    asyncio.run(add_customer(app_factory, tenant_id, tax_id=TaxId("B12345674")))
    other_tenant = asyncio.run(create_account(app_factory))
    assert (
        attempt(
            database, APP_ROLE, [supplier_insert(other_tenant, uuid4())], tenant_id=other_tenant
        )
        is None
    )


@pytest.mark.req("RF-CM-02")
@pytest.mark.parametrize(
    ("tax_id", "kind", "country", "accepted"),
    [
        ("FR12345678901", "nif_iva", "FR", True),
        ("EL123456789", "nif_iva", "GR", True),
        ("GB123456789", "otro", None, True),
        ("B12345674", "nif", "FR", False),
        ("FR12345678901", "nif_iva", "ES", False),
        ("GB123456789", "otro", "GB", False),
        ("b12345674", "nif", "ES", False),
        (None, "nif", "ES", False),
    ],
)
def test_forma_del_nif_del_proveedor(database, app_factory, tax_id, kind, country, accepted):
    tenant_id = asyncio.run(create_account(app_factory))
    rejection = attempt(
        database,
        APP_ROLE,
        [
            (
                (
                    "INSERT INTO suppliers (id, tenant_id, name, tax_id, tax_id_type, "
                    "tax_id_country, created_at) VALUES (gen_random_uuid(), :tenant, 'Proveedor', "
                    ":tax_id, :kind, :country, now())"
                ),
                {"tenant": tenant_id, "tax_id": tax_id, "kind": kind, "country": country},
            )
        ],
        tenant_id=tenant_id,
    )
    if accepted:
        assert rejection is None
    else:
        assert rejection is not None
        assert rejection.sqlstate == _CHECK_VIOLATION


@pytest.mark.req("RN-16")
@pytest.mark.parametrize(
    ("printed", "missing", "vat_rows"),
    [("'2026/118'", "NULL", 1), ("14520", "NULL", 1), ("14520, 2, 1", "14520, 2, 0", 0)],
    ids=["sin-numero", "sin-total", "sin-desglose"],
)
def test_una_factura_de_compra_lleva_numero_total_y_desglose(
    app_factory, database, printed, missing, vat_rows
):
    tenant_id, document_id = _new_account_document(app_factory)
    supplier_id, purchase_id = uuid4(), uuid4()
    header, first_line, second_line, vat_row = purchase_statements(
        tenant_id, document_id, supplier_id, purchase_id, (uuid4(), uuid4()), uuid4()
    )
    statement, params = header
    assert printed in statement
    statement = statement.replace(printed, missing, 1)
    rows = [first_line, second_line, *[vat_row] * vat_rows]
    rejection = attempt(
        database,
        APP_ROLE,
        [
            supplier_insert(tenant_id, supplier_id),
            approve_statement(document_id),
            (statement, params),
            *rows,
        ],
        tenant_id=tenant_id,
    )
    assert rejection is not None
    assert rejection.sqlstate == _CHECK_VIOLATION


@pytest.mark.req("RF-CM-01")
def test_un_albaran_sin_valorar_y_un_abono_caben(app_factory, database):
    tenant_id, note_document = _new_account_document(
        app_factory, DocumentKind.SUPPLIER_DELIVERY_NOTE
    )
    credit_document = _ready(app_factory, tenant_id)
    supplier_id = uuid4()
    run_transaction(
        database,
        APP_ROLE,
        [
            supplier_insert(tenant_id, supplier_id),
            approve_statement(note_document),
            approve_statement(credit_document),
            (
                (
                    "INSERT INTO purchase_documents (id, tenant_id, source_document_id, "
                    "supplier_id, kind, number, issue_date, line_count, vat_row_count, "
                    "approved_at) VALUES (:id, :tenant, :document, :supplier, 'delivery_note', "
                    "NULL, DATE '2026-11-10', 1, 0, now())"
                ),
                {
                    "id": (note := uuid4()),
                    "tenant": tenant_id,
                    "document": note_document,
                    "supplier": supplier_id,
                },
            ),
            (
                (
                    "INSERT INTO purchase_lines (id, tenant_id, purchase_document_id, position, "
                    "description, quantity, unit) VALUES (gen_random_uuid(), :tenant, :id, 0, "
                    "'Cable 2,5 mm', 100, 'm')"
                ),
                {"id": note, "tenant": tenant_id},
            ),
            (
                (
                    "INSERT INTO purchase_documents (id, tenant_id, source_document_id, "
                    "supplier_id, kind, number, issue_date, printed_total, line_count, "
                    "vat_row_count, approved_at) VALUES (:id, :tenant, :document, :supplier, "
                    "'invoice', 'A-7', DATE '2026-11-20', -2904, 1, 1, now())"
                ),
                {
                    "id": (credit := uuid4()),
                    "tenant": tenant_id,
                    "document": credit_document,
                    "supplier": supplier_id,
                },
            ),
            (
                (
                    "INSERT INTO purchase_lines (id, tenant_id, purchase_document_id, position, "
                    "description, quantity, unit, unit_price, amount) VALUES (gen_random_uuid(), "
                    ":tenant, :id, 0, 'Devolución de cable', 20, 'm', -1.20, -2400)"
                ),
                {"id": credit, "tenant": tenant_id},
            ),
            (
                (
                    "INSERT INTO purchase_vat_rows (id, tenant_id, purchase_document_id, position, "
                    "rate, base, tax) VALUES (gen_random_uuid(), :tenant, :id, 0, 21, -2400, -504)"
                ),
                {"id": credit, "tenant": tenant_id},
            ),
        ],
        tenant_id=tenant_id,
    )
    assert _count(database, "purchase_documents", tenant_id) == 2


@pytest.mark.req("RF-CM-01")
def test_la_compra_es_una_por_documento(app_factory, database, purchase):
    tenant_id, document_id, _, _ = purchase
    supplier_id = uuid4()
    statements = purchase_statements(
        tenant_id, document_id, supplier_id, uuid4(), (uuid4(), uuid4()), uuid4()
    )
    rejection = attempt(
        database,
        APP_ROLE,
        [supplier_insert(tenant_id, supplier_id, tax_id=None), *statements],
        tenant_id=tenant_id,
    )
    assert rejection is not None
    assert rejection.sqlstate == _UNIQUE_VIOLATION


@pytest.mark.req("RF-CM-02")
def test_de_un_proveedor_la_app_solo_cambia_su_ficha_y_no_lo_borra_con_compras(database, purchase):
    """Desde la migración 0041 se corrige; lo que lo identifica sigue fuera de su alcance."""
    tenant_id, _, seeded, _ = purchase
    for statement, sqlstate in (
        ("UPDATE suppliers SET id = gen_random_uuid() WHERE id = :id", _INSUFFICIENT_PRIVILEGE),
        ("UPDATE suppliers SET tenant_id = :id WHERE id = :id", _INSUFFICIENT_PRIVILEGE),
        ("UPDATE suppliers SET created_at = now() WHERE id = :id", _INSUFFICIENT_PRIVILEGE),
        ("DELETE FROM suppliers WHERE id = :id", _FOREIGN_KEY_VIOLATION),
    ):
        rejection = attempt(
            database, APP_ROLE, [(statement, {"id": seeded.supplier_id})], tenant_id=tenant_id
        )
        assert rejection is not None, statement
        assert rejection.sqlstate == sqlstate, statement


# ---------------------------------------------------------------- aprobación (migración 0030)


@pytest.mark.req("RN-08")
@pytest.mark.parametrize(
    ("kind", "approve"),
    [
        (DocumentKind.SUPPLIER_INVOICE, False),
        (DocumentKind.INVOICE, True),
        (DocumentKind.SUPPLIER_OFFER, True),
    ],
    ids=["sin-aprobar", "documento-propio", "otra-clase-de-proveedor"],
)
def test_una_compra_solo_nace_de_un_documento_aprobado_de_su_clase(
    app_factory, database, kind, approve
):
    tenant_id, document_id = _new_account_document(app_factory, kind)
    supplier_id = uuid4()
    statements = [
        supplier_insert(tenant_id, supplier_id),
        *([approve_statement(document_id)] if approve else []),
        *purchase_statements(
            tenant_id, document_id, supplier_id, uuid4(), (uuid4(), uuid4()), uuid4()
        ),
    ]
    # También como propietario, que no pasa por RLS.
    for role in (APP_ROLE, OWNER_ROLE):
        rejection = attempt(database, role, statements, tenant_id=tenant_id)
        assert rejection is not None
        assert rejection.sqlstate == "KZF08"


@pytest.mark.req("RN-08")
def test_un_documento_de_proveedor_no_se_aprueba_sin_su_compra(app_factory, database):
    tenant_id, document_id = _new_account_document(app_factory)
    rejection = attempt(database, APP_ROLE, [approve_statement(document_id)], tenant_id=tenant_id)
    assert rejection is not None
    assert rejection.sqlstate == "KZF08"


@pytest.mark.req("RN-14")
def test_un_documento_de_emisor_dudoso_no_se_aprueba(app_factory, database):
    tenant_id, document_id = _new_account_document(app_factory)
    doubt = "UPDATE source_documents SET {changes} WHERE id = :id"
    in_review = "status = 'needs_review', issuer_doubt = 'issuer_is_professional'"
    params = {"id": document_id}
    assert (
        attempt(
            database,
            APP_ROLE,
            [(doubt.format(changes=in_review), params)],
            tenant_id=tenant_id,
        )
        is None
    )
    for changes in (
        "issuer_doubt = 'issuer_is_professional'",  # sigue listo para aprobar
        f"{in_review}, kind_chosen = true",
        "status = 'needs_review', issuer_doubt = 'otra_cosa'",
    ):
        rejection = attempt(
            database, APP_ROLE, [(doubt.format(changes=changes), params)], tenant_id=tenant_id
        )
        assert rejection is not None, changes
        assert rejection.sqlstate == _CHECK_VIOLATION


@pytest.mark.req("RN-16")
def test_cada_linea_de_una_factura_de_compra_lleva_importe(app_factory, database):
    tenant_id, document_id = _new_account_document(app_factory)
    supplier_id = uuid4()
    header, first, second, vat = purchase_statements(
        tenant_id, document_id, supplier_id, uuid4(), (uuid4(), uuid4()), uuid4()
    )
    without_amount = (first[0].replace("NULL, 12000, 21)", "NULL, NULL, 21)"), first[1])
    assert without_amount != first
    rejection = attempt(
        database,
        APP_ROLE,
        [
            supplier_insert(tenant_id, supplier_id),
            approve_statement(document_id),
            header,
            without_amount,
            second,
            vat,
        ],
        tenant_id=tenant_id,
    )
    assert rejection is not None
    assert rejection.sqlstate == "KZC01"


@pytest.mark.req("RN-10")
def test_cambiar_de_cuenta_antes_de_confirmar_no_salta_las_comprobaciones(app_factory, database):
    # S9b-07: al confirmar, RLS esconde la compra y no se podría contar sus filas.
    tenant_id, document_id = _new_account_document(app_factory)
    other_tenant = asyncio.run(create_account(app_factory))
    supplier_id = uuid4()
    statements = [
        supplier_insert(tenant_id, supplier_id),
        approve_statement(document_id),
        *purchase_statements(
            tenant_id, document_id, supplier_id, uuid4(), (uuid4(), uuid4()), uuid4()
        ),
    ]
    assert attempt(database, APP_ROLE, statements, tenant_id=tenant_id) is None
    for account in (str(other_tenant), ""):
        switch = ("SELECT set_config('app.tenant_id', :t, true)", {"t": account})
        rejection = attempt(database, APP_ROLE, [*statements, switch], tenant_id=tenant_id)
        assert rejection is not None
        assert rejection.sqlstate == "KZC01"
