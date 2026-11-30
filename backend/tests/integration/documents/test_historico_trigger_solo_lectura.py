"""El histórico importado no se modifica por SQL directo (RF-IN-09, ADR-017).

Ni siquiera el propietario de la base de datos. De una factura o un
presupuesto del histórico solo cambia el cliente (fusión confirmada,
RF-IN-08). Sus líneas y sus filas de IVA no cambian, no se borran sueltas y
no se les añade ninguna después de aprobarlo: sería modificarlo.
"""

import asyncio
from uuid import uuid4

import pytest

from kapataz.domain.documents.extraction import DocumentKind
from tests.billing_support import add_customer, create_account
from tests.documents_support import add_approved
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt

pytestmark = [pytest.mark.req("RF-IN-09"), pytest.mark.req("RN-F-08")]

HEADERS = {DocumentKind.INVOICE: "historical_invoices", DocumentKind.QUOTE: "historical_quotes"}

# Un valor distinto del que hay, por tipo de columna. Las CHECK no llegan a
# evaluarse: el trigger BEFORE rechaza antes.
_CHANGED = {
    "uuid": "gen_random_uuid()",
    "character varying": "COALESCE({c}, '') || 'X'",
    "date": "COALESCE({c}, DATE '2000-01-01') + 1",
    "integer": "COALESCE({c}, 0) + 1",
    "numeric": "COALESCE({c}, 0) + 1",
    "boolean": "NOT COALESCE({c}, false)",
    "timestamp with time zone": "COALESCE({c}, now()) + interval '1 day'",
}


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


@pytest.fixture
def approved(app_factory):
    """Una cuenta con un cliente de más y una factura y un presupuesto aprobados."""
    tenant_id = asyncio.run(create_account(app_factory))
    customer_id = asyncio.run(add_customer(app_factory, tenant_id))
    other_customer = asyncio.run(add_customer(app_factory, tenant_id, tax_id=None))
    historicals = {
        kind: asyncio.run(add_approved(app_factory, tenant_id, customer_id, kind))[1]
        for kind in HEADERS
    }
    return tenant_id, other_customer, historicals


@pytest.mark.parametrize("kind", list(HEADERS), ids=lambda kind: kind.value)
def test_ninguna_columna_salvo_el_cliente_cambia_con_kzf08(database, approved, kind):
    _, _, historicals = approved
    table, historical_id = HEADERS[kind], historicals[kind].id
    columns = [column for column in _columns(database, table) if column[0] != "customer_id"]
    assert len(columns) >= 20  # el recorrido no sale vacío

    for name, data_type in columns:
        value = _CHANGED[data_type].format(c=name)
        rejection = attempt(
            database,
            OWNER_ROLE,
            [(f"UPDATE {table} SET {name} = {value} WHERE id = :id", {"id": historical_id})],
        )
        assert rejection is not None, name
        assert rejection.sqlstate == "KZF08", (name, rejection)


@pytest.mark.parametrize("kind", list(HEADERS), ids=lambda kind: kind.value)
def test_la_app_solo_puede_actualizar_el_cliente(database, approved, kind):
    tenant_id, _, historicals = approved
    table = HEADERS[kind]

    rejection = attempt(
        database,
        APP_ROLE,
        [(f"UPDATE {table} SET number = 'F-1' WHERE id = :id", {"id": historicals[kind].id})],
        tenant_id=tenant_id,
    )

    # Sin permiso sobre la columna: ni llega al trigger.
    assert rejection is not None
    assert rejection.sqlstate == "42501", rejection


@pytest.mark.req("RF-IN-08")
@pytest.mark.parametrize("role", [OWNER_ROLE, APP_ROLE])
def test_el_cliente_si_se_puede_reasignar(database, approved, role):
    tenant_id, other_customer, historicals = approved
    for kind, table in HEADERS.items():
        rejection = attempt(
            database,
            role,
            [
                (
                    f"UPDATE {table} SET customer_id = :c WHERE id = :id",
                    {"c": other_customer, "id": historicals[kind].id},
                )
            ],
            tenant_id=tenant_id,
        )
        assert rejection is None, (table, rejection)


@pytest.mark.parametrize("table", ["historical_lines", "historical_vat_rows"])
def test_una_linea_o_una_fila_de_iva_no_cambian_nunca(database, approved, table):
    tenant_id, _, historicals = approved
    invoice_id = historicals[DocumentKind.INVOICE].id
    where = "historical_invoice_id = :id AND position = 0"

    # Ni siquiera un UPDATE que deja la fila igual: el propietario choca con el
    # trigger y la app, antes, con su falta de permiso.
    owner = attempt(
        database,
        OWNER_ROLE,
        [(f"UPDATE {table} SET position = position WHERE {where}", {"id": invoice_id})],
    )
    app = attempt(
        database,
        APP_ROLE,
        [(f"UPDATE {table} SET position = position WHERE {where}", {"id": invoice_id})],
        tenant_id=tenant_id,
    )

    assert owner is not None
    assert owner.sqlstate == "KZF08"
    assert app is not None
    assert app.sqlstate == "42501"


@pytest.mark.parametrize("table", ["historical_lines", "historical_vat_rows"])
def test_una_linea_no_se_borra_suelta(database, approved, table):
    _, _, historicals = approved
    rejection = attempt(
        database,
        OWNER_ROLE,
        [
            (
                f"DELETE FROM {table} WHERE historical_invoice_id = :id AND position = 0",
                {"id": historicals[DocumentKind.INVOICE].id},
            )
        ],
    )
    assert rejection is not None
    assert rejection.sqlstate == "KZF08"


@pytest.mark.parametrize("role", [OWNER_ROLE, APP_ROLE])
@pytest.mark.parametrize("kind", list(HEADERS), ids=lambda kind: kind.value)
def test_no_se_anade_una_linea_a_un_historico_aprobado(database, approved, role, kind):
    tenant_id, _, historicals = approved
    column = "historical_invoice_id" if kind is DocumentKind.INVOICE else "historical_quote_id"
    rejection = attempt(
        database,
        role,
        [
            (
                (
                    f"INSERT INTO historical_lines (id, tenant_id, {column}, position, "
                    "description, amount) VALUES (:id, :t, :h, 99, 'Partida añadida después', 100)"
                ),
                {"id": uuid4(), "t": tenant_id, "h": historicals[kind].id},
            )
        ],
        tenant_id=tenant_id,
    )

    # Al confirmar, la cabecera dice que tiene dos líneas y ya serían tres.
    assert rejection is not None
    assert rejection.sqlstate == "KZF08", rejection
    assert "no cuadra" in rejection.message


@pytest.mark.parametrize("table", ["historical_invoices", "historical_quotes"])
def test_truncate_se_rechaza_con_kzf00(database, table):
    rejection = attempt(database, OWNER_ROLE, [(f"TRUNCATE {table} CASCADE", {})])
    assert rejection is not None
    assert rejection.sqlstate == "KZF00"
