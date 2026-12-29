"""Presupuestos y registro de eventos contra PostgreSQL (migración 0019, ADR-034, ADR-035).

- Las reglas que guarda la base de datos, por SQL directo y para los dos
  roles: número y cliente fijos (``KZQ01``), versión enviada y sus líneas
  inmutables (``KZQ02``) y registro de eventos solo de inserción (``KZA01``),
  con la excepción del espacio de demostración.
- Las columnas nuevas de ida y vuelta por el repositorio.
- La numeración: dos altas a la vez reciben números distintos y seguidos.
"""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from kapataz.domain.billing.ids import QuoteId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.billing.quote import (
    PriceReferenceKind,
    PriceSource,
    PriceSourceKind,
    Quote,
)
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.billing_support import SEED_AT, create_account
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt
from tests.quote_support import (
    add_named_customer,
    add_quote,
    draft_quote,
    draft_version,
    quote_line,
)
from tests.unit.domain.billing_factories import SENT_PARTIES

ROLES = pytest.mark.parametrize("role", [APP_ROLE, OWNER_ROLE])


def _account(factory):
    tenant_id = asyncio.run(create_account(factory))
    return tenant_id, asyncio.run(add_named_customer(factory, tenant_id, "Cliente Ejemplo"))


# ----------------------------------------------------------------- KZQ01


@pytest.mark.req("RF-PR-04")
@ROLES
def test_el_numero_y_el_cliente_no_cambian_por_sql(app_factory, database, role):
    tenant_id, customer_id = _account(app_factory)
    other_customer = asyncio.run(add_named_customer(app_factory, tenant_id, "Otra Clienta"))
    quote = asyncio.run(add_quote(app_factory, tenant_id, customer_id))
    ids = {"id": quote.id, "other": other_customer}

    for assignment in ("number = 99", "year = 2027", "series = 'Q'", "customer_id = :other"):
        with pytest.raises(DBAPIError, match="ADR-034"):
            run_sql(
                database,
                role,
                f"UPDATE quotes SET {assignment} WHERE id = :id",
                ids,
                tenant_id=tenant_id,
            )
    # El estado y la versión de bloqueo sí cambian.
    run_sql(
        database,
        role,
        "UPDATE quotes SET status = 'sent', lock_version = lock_version + 1 WHERE id = :id",
        ids,
        tenant_id=tenant_id,
    )


@pytest.mark.req("RF-PR-04")
def test_la_app_no_borra_presupuestos(app_factory, database):
    tenant_id, customer_id = _account(app_factory)
    quote = asyncio.run(add_quote(app_factory, tenant_id, customer_id))

    with pytest.raises(DBAPIError, match="permission denied"):
        run_sql(
            database,
            APP_ROLE,
            "DELETE FROM quotes WHERE id = :id",
            {"id": quote.id},
            tenant_id=tenant_id,
        )


# ----------------------------------------------------------------- KZQ02


@pytest.mark.req("RF-PR-04")
@ROLES
def test_una_version_enviada_y_sus_lineas_no_cambian_por_sql(app_factory, database, role):
    tenant_id, customer_id = _account(app_factory)
    quote = asyncio.run(add_quote(app_factory, tenant_id, customer_id, sent_at=SEED_AT))
    version = quote.current_version
    ids = {"version": version.id, "line": version.lines[0].id, "tenant": tenant_id}

    for statement in (
        "UPDATE quote_versions SET validity_days = 60 WHERE id = :version",
        "UPDATE quote_versions SET sent_at = NULL, valid_until = NULL WHERE id = :version",
        "DELETE FROM quote_versions WHERE id = :version",
        "UPDATE quote_lines SET unit_price = 1 WHERE id = :line",
        "DELETE FROM quote_lines WHERE id = :line",
        (
            "INSERT INTO quote_lines (id, tenant_id, quote_version_id, position, description, "
            "quantity, unit_price, price_source, is_material, outside_works) VALUES "
            "(gen_random_uuid(), :tenant, :version, 9, 'Otra', 1, 100, 'manual', false, false)"
        ),
    ):
        with pytest.raises(DBAPIError, match="ADR-034"):
            run_sql(database, role, statement, ids, tenant_id=tenant_id)


@pytest.mark.req("RF-PR-04")
def test_una_version_sin_enviar_se_cambia_y_se_borra(app_factory, database):
    tenant_id, customer_id = _account(app_factory)
    quote = asyncio.run(add_quote(app_factory, tenant_id, customer_id))
    ids = {"version": quote.current_version.id}

    run_sql(
        database,
        APP_ROLE,
        "UPDATE quote_versions SET validity_days = 60 WHERE id = :version",
        ids,
        tenant_id=tenant_id,
    )
    # Descartar una versión nueva la borra con sus líneas (en cascada).
    run_sql(
        database,
        APP_ROLE,
        "DELETE FROM quote_versions WHERE id = :version",
        ids,
        tenant_id=tenant_id,
    )
    lines = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM quote_lines WHERE quote_version_id = :version",
        ids,
    )
    assert lines == [(0,)]


# ----------------------------------------------------------------- KZA01


def _insert_event(database, tenant_id, subject_id):
    run_sql(
        database,
        APP_ROLE,
        "INSERT INTO audit_events (id, tenant_id, occurred_at, actor, user_id, event_type, "
        "subject_kind, subject_id, details) VALUES (gen_random_uuid(), :t, now(), 'system', "
        "NULL, 'quote_expired', 'quote', :s, '{\"version\": 1}')",
        {"t": tenant_id, "s": subject_id},
        tenant_id=tenant_id,
    )


@pytest.mark.req("RF-FA-08")
@pytest.mark.owasp("A08")
def test_el_registro_de_eventos_solo_admite_inserciones(app_factory, database):
    tenant_id, _ = _account(app_factory)
    _insert_event(database, tenant_id, uuid4())

    # La app no tiene permiso; el propietario choca con el trigger.
    for statement in ("UPDATE audit_events SET actor = 'user'", "DELETE FROM audit_events"):
        with pytest.raises(DBAPIError, match="permission denied"):
            run_sql(database, APP_ROLE, statement, tenant_id=tenant_id)
    for statement in (
        "UPDATE audit_events SET event_type = 'quote_sent' WHERE tenant_id = :t",
        "DELETE FROM audit_events WHERE tenant_id = :t",
        "TRUNCATE audit_events",
    ):
        with pytest.raises(DBAPIError, match="ADR-035"):
            run_sql(database, OWNER_ROLE, statement, {"t": tenant_id})
    assert run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM audit_events WHERE tenant_id = :t",
        {"t": tenant_id},
    ) == [(1,)]


@pytest.mark.req("RF-FA-08")
@pytest.mark.req("RF-CF-04")
def test_los_eventos_de_un_espacio_de_demostracion_solo_los_borra_su_vaciado(app_factory, database):
    parent, _ = _account(app_factory)
    demo = uuid4()
    run_sql(
        database,
        APP_ROLE,
        "INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at) "
        "VALUES (:d, NULL, 'demo', :p, now())",
        {"d": demo, "p": parent},
        tenant_id=parent,
    )
    _insert_event(database, demo, uuid4())

    # Desde la 0038 (ADR-039), ni el propietario los borra por su cuenta.
    rejected = attempt(
        database, OWNER_ROLE, [("DELETE FROM audit_events WHERE tenant_id = :d", {"d": demo})]
    )
    assert rejected is not None
    assert rejected.sqlstate == "KZA01"
    run_sql(database, APP_ROLE, "SELECT delete_account_data(:d)", {"d": demo}, tenant_id=parent)
    assert run_sql(
        database, OWNER_ROLE, "SELECT count(*) FROM audit_events WHERE tenant_id = :d", {"d": demo}
    ) == [(0,)]


# En tres pasos, como el repositorio: la versión sin enviar, su línea y después
# el envío (KZQ02 no deja añadir líneas a una versión enviada).
_BULK_QUOTES = (
    (
        "WITH new AS ("
        " INSERT INTO quotes (id, tenant_id, customer_id, series, year, number, status, "
        " created_at) "
        " SELECT gen_random_uuid(), CAST(:tenant AS uuid), CAST(:customer AS uuid), 'P', 2026, "
        " 100 + i, CASE WHEN i % 10 = 0 THEN 'sent' ELSE 'draft' END, "
        " CAST(:at AS timestamptz) - i * interval '1 minute' "
        " FROM generate_series(1, :rows) AS i RETURNING id, created_at) "
        "INSERT INTO quote_versions (id, tenant_id, quote_id, version, recipient_type, "
        " dwelling_over_two_years, created_at) "
        "SELECT gen_random_uuid(), CAST(:tenant AS uuid), id, 1, 'business', NULL, created_at "
        "FROM new"
    ),
    (
        "INSERT INTO quote_lines (id, tenant_id, quote_version_id, position, description, "
        " quantity, unit_price, price_source, is_material, outside_works) "
        "SELECT gen_random_uuid(), tenant_id, id, 1, 'Alicatado', 1, 1000, 'manual', false, "
        " false "
        "FROM quote_versions WHERE tenant_id = CAST(:tenant AS uuid)"
    ),
    (
        "UPDATE quote_versions v SET sent_at = v.created_at, "
        " valid_until = (v.created_at AT TIME ZONE 'Europe/Madrid')::date + v.validity_days "
        "FROM quotes q WHERE q.id = v.quote_id AND q.status = 'sent' "
        "AND v.tenant_id = CAST(:tenant AS uuid)"
    ),
)


async def _seed_many_quotes(database, accounts, rows):
    """``rows`` presupuestos por cuenta (vacíos: el plan no mira las líneas) y estadísticas."""
    app_engine = database.engine(APP_ROLE)
    try:
        for tenant_id, customer_id in accounts:
            async with app_engine.begin() as conn:
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
                )
                params = {
                    "tenant": str(tenant_id),
                    "customer": str(customer_id),
                    "at": SEED_AT,
                    "rows": rows,
                }
                for statement in _BULK_QUOTES:
                    await conn.execute(text(statement), params)
    finally:
        await app_engine.dispose()
    owner_engine = database.engine(OWNER_ROLE)
    async with owner_engine.connect() as conn:
        for table in ("quotes", "quote_versions", "audit_events"):
            await conn.execute(text(f"ANALYZE {table}"))
        await conn.commit()
    await owner_engine.dispose()


async def _plans_of(database, tenant_id, marker, action):
    """EXPLAIN de cada sentencia que lanza ``action(uow)`` y contiene ``marker``."""
    engine = database.engine(APP_ROLE)
    captured: list[tuple[str, tuple[object, ...]]] = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if marker in statement:
            captured.append((statement, parameters))

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    plans = []
    try:
        async with SqlAlchemyUnitOfWorkFactory(engine)() as uow:
            await uow.set_tenant(tenant_id)
            await action(uow)
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
        for statement, parameters in captured:
            async with engine.connect() as conn:
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
                )
                raw = await conn.get_raw_connection()
                driver = raw.driver_connection
                assert driver is not None
                plan = await driver.fetchval(f"EXPLAIN (FORMAT JSON) {statement}", *parameters)
            decoded = json.loads(plan) if isinstance(plan, str) else plan
            plans.append(decoded[0]["Plan"])
    finally:
        await engine.dispose()
    return plans


def _nodes(plan):
    yield plan
    for child in plan.get("Plans", ()):
        yield from _nodes(child)


@pytest.mark.req("RF-PR-04")
@pytest.mark.req("RNF-04")
def test_el_listado_y_la_caducidad_usan_sus_indices(app_factory, database):
    """EXPLAIN de ``list_page`` y ``expirable`` con miles de presupuestos en dos cuentas."""
    mine = _account(app_factory)
    other = _account(app_factory)

    async def scenario():
        await _seed_many_quotes(database, (mine, other), 1500)
        listed = await _plans_of(
            database,
            mine[0],
            "FROM quotes JOIN customers",
            lambda uow: uow.quotes.list_page(statuses=None, search=None, after=None, limit=51),
        )
        expirable = await _plans_of(
            database,
            mine[0],
            "FROM quotes JOIN quote_versions",
            lambda uow: uow.quotes.expirable(SEED_AT.date() + timedelta(days=60)),
        )
        return listed, expirable

    [listed], [expirable] = asyncio.run(scenario())
    listed_nodes = list(_nodes(listed))
    assert listed_nodes[0]["Node Type"] == "Limit"
    assert not any(
        node["Node Type"] == "Seq Scan" and node.get("Relation Name") == "quotes"
        for node in listed_nodes
    )
    assert any(node.get("Index Name") == "ix_quotes_tenant_id_created_at" for node in listed_nodes)
    assert any(node.get("Index Name") == "ix_quotes_tenant_id_sent" for node in _nodes(expirable))


@pytest.mark.req("RF-FA-08")
def test_la_lectura_del_registro_usa_su_indice(app_factory, database):
    tenant_id, _ = _account(app_factory)
    run_sql(
        database,
        APP_ROLE,
        "INSERT INTO audit_events (id, tenant_id, occurred_at, actor, user_id, event_type, "
        "subject_kind, subject_id, details) SELECT gen_random_uuid(), :t, now(), 'system', NULL, "
        "'quote_expired', 'quote', gen_random_uuid(), '{\"version\": 1}' "
        "FROM generate_series(1, 3000)",
        {"t": tenant_id},
        tenant_id=tenant_id,
    )
    asyncio.run(_seed_many_quotes(database, (), 0))

    [plan] = asyncio.run(
        _plans_of(
            database,
            tenant_id,
            "FROM audit_events",
            lambda uow: uow.audit_events.list_for_subject(uuid4()),
        )
    )
    assert any(
        node.get("Index Name") == "ix_audit_events_tenant_id_subject_id" for node in _nodes(plan)
    )


# ---------------------------------------------------- columnas nuevas


@pytest.mark.req("RN-06")
@pytest.mark.req("RF-PR-02")
def test_las_lineas_guardan_su_origen_y_la_propuesta_sustituida(app_factory):
    tenant_id, customer_id = _account(app_factory)
    median = PriceSource(
        kind=PriceSourceKind.HISTORY_MEDIAN,
        sample_count=12,
        minimum=Money.of("38.00"),
        maximum=Money.of("52.00"),
        excluded_count=1,
    )
    catalog = PriceSource.catalog(uuid4())
    similar = PriceSource.similar_quote(PriceReferenceKind.HISTORICAL_QUOTE, uuid4())
    lines = (
        quote_line("45.00", price_source=median, unit="h", is_material=False),
        quote_line("45.00", price_source=catalog, unit=None, is_material=True),
        quote_line("45.00", price_source=similar).reprice(Money.of("60.00")),
        quote_line("45.00", price_source=median).reprice(Money.of("55.00")),
        quote_line(None, description="Sin precio todavía"),
    )
    version = draft_version(
        1,
        *lines,
        subject="Reforma del baño",
        conditions="Forma de pago: 50 % al empezar.\nGarantía: 2 años.",
        validity_days=45,
        recipient_type=None,
        dwelling_over_two_years=None,
    )
    quote = asyncio.run(add_quote(app_factory, tenant_id, customer_id, version=version))

    async def load() -> Quote | None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.quotes.get(quote.id)

    loaded = asyncio.run(load())
    assert loaded == quote
    assert loaded is not None
    [*_, changed, changed_median, _] = loaded.current_version.lines
    assert changed.replaced_proposal is not None
    assert changed.replaced_proposal.source == similar
    assert changed_median.replaced_proposal is not None
    assert changed_median.replaced_proposal.source == median


# ----------------------------------------------------------- numeración


@pytest.mark.req("RF-PR-05")
def test_dos_altas_a_la_vez_reciben_numeros_distintos_y_seguidos(app_factory):
    tenant_id, customer_id = _account(app_factory)
    asyncio.run(add_quote(app_factory, tenant_id, customer_id, sequence=4))
    series = Series.quotes()

    async def create() -> DocumentNumber:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            number = await uow.quotes.next_number(series, 2026)
            # Con el bloqueo tomado, la otra alta espera aquí y después ve este número.
            await asyncio.sleep(0.3)
            await uow.quotes.add(
                replace(draft_quote(tenant_id, customer_id), id=QuoteId(uuid4()), number=number)
            )
            await uow.commit()
            return number

    async def both() -> list[DocumentNumber]:
        return list(await asyncio.gather(create(), create()))

    numbers = sorted(n.sequence for n in asyncio.run(both()))
    assert numbers == [5, 6]


@pytest.mark.req("RF-PR-05")
def test_la_numeracion_de_otra_cuenta_no_cuenta(app_factory):
    tenant_id, _ = _account(app_factory)
    other_tenant, other_customer = _account(app_factory)
    asyncio.run(add_quote(app_factory, other_tenant, other_customer, sequence=40))

    async def next_number() -> DocumentNumber:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.quotes.next_number(Series.quotes(), 2026)

    assert asyncio.run(next_number()).sequence == 1


@pytest.mark.req("RF-PR-04")
def test_un_enviado_guardado_en_una_vez_queda_enviado(app_factory):
    # add() de un presupuesto ya enviado: la versión se inserta sin enviar, sus
    # líneas y después se marca (el trigger de líneas no lo impide).
    tenant_id, customer_id = _account(app_factory)
    sent = asyncio.run(
        add_quote(app_factory, tenant_id, customer_id, sent_at=SEED_AT + timedelta(hours=1))
    )
    revised = sent.revise(
        draft_version(
            2,
            quote_line("12.00", quantity=Quantity(Decimal(3))),
            created_at=SEED_AT + timedelta(hours=2),
        )
    )

    async def save_and_load() -> Quote | None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            saved = await uow.quotes.save(revised)
            await uow.quotes.save(
                saved.send(clock=FrozenClock(SEED_AT + timedelta(days=1)), parties=SENT_PARTIES)
            )
            await uow.commit()
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.quotes.get(sent.id)

    loaded = asyncio.run(save_and_load())
    assert loaded is not None
    assert [v.is_sent for v in loaded.versions] == [True, True]
    assert loaded.lock_version == 2
