"""Migraciones reversibles y sin desfase respecto a los modelos."""

import asyncio
from hashlib import sha256
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kapataz.domain.documents.duplicates import duplicate_key
from kapataz.infrastructure.persistence.tables import Base
from tests.documents_api_support import model_supplier_extraction
from tests.integration.conftest import OWNER_ROLE, run_alembic
from tests.support import START
from tests.unit.domain.document_factories import SUPPLIER_NIF, none, ok, party


async def _tables(db) -> set[str]:
    engine = db.engine(OWNER_ROLE)
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
        names = {row[0] for row in rows}
    await engine.dispose()
    return names


@pytest.mark.infra(
    "reversibilidad y desfase de las migraciones; el aislamiento (RNF-13) va en test_rls.py"
)
def test_upgrade_downgrade_upgrade(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert {"tenants", "users", "sessions", "email_verifications"} <= asyncio.run(_tables(db))

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "base")))
    assert asyncio.run(_tables(db)) <= {"alembic_version"}

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert "tenants" in asyncio.run(_tables(db))


@pytest.mark.infra(
    "reversibilidad y desfase de las migraciones; el aislamiento (RNF-13) va en test_rls.py"
)
def test_modelos_y_migraciones_coinciden(database):
    async def diff():
        engine = database.engine(OWNER_ROLE)
        async with engine.connect() as conn:
            result = await conn.run_sync(
                lambda sync: compare_metadata(MigrationContext.configure(sync), Base.metadata)
            )
        await engine.dispose()
        return result

    assert asyncio.run(diff()) == []


_TENANTS_STATE = """
SELECT
    (SELECT string_agg(indexname || ':' || (indexdef LIKE 'CREATE UNIQUE%')::text, ',')
       FROM pg_indexes WHERE tablename = 'tenants' AND indexdef LIKE '%(parent_tenant_id)%'),
    (SELECT count(*) FROM pg_trigger WHERE tgname = 'tenants_check_hierarchy'),
    (SELECT count(*) FROM pg_proc WHERE proname = 'tenants_check_hierarchy'),
    (SELECT string_agg(policyname, ',' ORDER BY policyname) FROM pg_policies
       WHERE tablename = 'tenants'),
    has_column_privilege('kapataz_app', 'public.tenants', 'kind', 'UPDATE'),
    has_column_privilege('kapataz_app', 'public.tenants', 'name', 'UPDATE')
"""


async def _tenants_state(db) -> tuple[object, ...]:
    engine = db.engine(OWNER_ROLE)
    async with engine.connect() as conn:
        row = (await conn.execute(text(_TENANTS_STATE))).one()
    await engine.dispose()
    return tuple(row)


@pytest.mark.req("RF-CF-04")
def test_la_0004_se_deshace_y_se_rehace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    hardened = (
        "uq_tenants_parent_tenant_id:true",
        1,
        1,
        "demo_space_from_parent,platform_only,tenant_isolation",
        False,
        True,
    )
    assert asyncio.run(_tenants_state(db)) == hardened

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0003_facturacion")))
    assert asyncio.run(_tenants_state(db)) == (
        "ix_tenants_parent_tenant_id:false",
        0,
        0,
        "tenant_isolation",
        True,
        True,
    )

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_tenants_state(db)) == hardened


# S3-R-05: filas que la 0004 no admite, insertadas con la 0003 (sin índice
# único ni trigger). La de «sin cuenta padre» solo se puede crear quitando la
# clave foránea, que en la 0003 ya lo impide.
_DROP_PARENT_FK = "ALTER TABLE tenants DROP CONSTRAINT fk_tenants_parent_tenant_id_tenants"

_A, _D1, _D2 = (uuid4() for _ in range(3))
_BAD_ROWS = {
    "dos-espacios-en-una-cuenta": (
        False,
        [(_A, "standard", None), (_D1, "demo", _A), (_D2, "demo", _A)],
        "padre: 0; espacios dentro de otro espacio: 0; cuentas con más de un espacio: 1.",
    ),
    "espacio-dentro-de-otro": (
        False,
        [(_A, "standard", None), (_D1, "demo", _A), (_D2, "demo", _D1)],
        "padre: 0; espacios dentro de otro espacio: 1; cuentas con más de un espacio: 0.",
    ),
    "espacio-sin-cuenta-padre": (
        True,
        [(_D1, "demo", _A)],
        "padre: 1; espacios dentro de otro espacio: 0; cuentas con más de un espacio: 0.",
    ),
}


async def _owner_sql(db, *statements: tuple[str, dict[str, object]]) -> list[tuple[object, ...]]:
    engine = db.engine(OWNER_ROLE)
    rows: list[tuple[object, ...]] = []
    async with engine.begin() as conn:
        for statement, params in statements:
            result = await conn.execute(text(statement), params)
            if result.returns_rows:
                rows = [tuple(row) for row in result]
    await engine.dispose()
    return rows


_INSERT_TENANT = (
    "INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at) "
    "VALUES (:id, NULL, :kind, :parent, now())"
)


def _insert_tenant(tenant_id, kind, parent) -> tuple[str, dict[str, object]]:
    return _INSERT_TENANT, {"id": tenant_id, "kind": kind, "parent": parent}


@pytest.mark.req("RF-CF-04")
@pytest.mark.parametrize(("without_fk", "rows", "counts"), _BAD_ROWS.values(), ids=list(_BAD_ROWS))
def test_la_0004_no_se_aplica_si_hay_filas_que_la_incumplen(
    create_database, without_fk, rows, counts
):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0003_facturacion")))
    drop_fk: list[tuple[str, dict[str, Any]]] = [(_DROP_PARENT_FK, {})] if without_fk else []
    asyncio.run(_owner_sql(db, *drop_fk, *(_insert_tenant(*row) for row in rows)))

    with pytest.raises(DBAPIError) as failure:
        asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))

    error = failure.value.orig
    assert getattr(error, "sqlstate", None) == "KZF14"
    message = str(error)
    assert counts in message
    # Ni ids ni nombres: solo cuántas filas hay de cada caso.
    assert not any(str(tenant_id) in message for tenant_id in (_A, _D1, _D2))
    # No ha cambiado nada: sigue en la 0003, con sus filas.
    version = asyncio.run(_owner_sql(db, ("SELECT version_num FROM alembic_version", {})))
    assert version == [("0003_facturacion",)]
    assert asyncio.run(_tenants_state(db))[:3] == ("ix_tenants_parent_tenant_id:false", 0, 0)
    tenants = asyncio.run(_owner_sql(db, ("SELECT count(*) FROM tenants", {})))
    assert tenants == [(len(rows),)]

    # Corregidas las filas, se aplica.
    asyncio.run(_owner_sql(db, ("DELETE FROM tenants WHERE kind = 'demo'", {})))
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_tenants_state(db))[0] == "uq_tenants_parent_tenant_id:true"

    # La base queda como la dejan las migraciones, con su clave foránea.
    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "base")))
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


_DOCUMENTS_AND_QUEUE_STATE = """
SELECT
    (SELECT count(*) FROM pg_namespace WHERE nspname = 'procrastinate'),
    (SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename = ANY(
        ARRAY['source_documents', 'extractions', 'extraction_fields', 'historical_invoices',
              'historical_quotes', 'historical_vat_rows', 'historical_lines'])),
    (SELECT count(*) FROM pg_proc WHERE pronamespace = 'public'::regnamespace AND proname = ANY(
        ARRAY['historical_read_only', 'document_row_immutable',
              'document_row_deleted_with_parent', 'document_rows_complete',
              'document_header_complete', 'historical_insert_bound',
              'source_document_historical_consistent', 'source_documents_notify_progress',
              'customer_name_key'])),
    (SELECT count(*) FROM pg_indexes WHERE indexname = 'ix_customers_name_trgm'),
    (SELECT count(*) FROM pg_extension WHERE extname IN ('pg_trgm', 'unaccent'))
"""


async def _documents_and_queue_state(db) -> tuple[object, ...]:
    engine = db.engine(OWNER_ROLE)
    async with engine.connect() as conn:
        row = (await conn.execute(text(_DOCUMENTS_AND_QUEUE_STATE))).one()
    await engine.dispose()
    return tuple(row)


@pytest.mark.infra("reversibilidad de las migraciones 0005 (ingesta) y 0006 (cola)")
def test_la_0006_y_la_0005_se_deshacen_y_se_rehacen(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    complete = (1, 7, 9, 1, 2)
    assert asyncio.run(_documents_and_queue_state(db)) == complete

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0005_documentos")))
    assert asyncio.run(_documents_and_queue_state(db)) == (0, 7, 9, 1, 2)

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0004_espacio_de_demostracion")))
    assert asyncio.run(_documents_and_queue_state(db)) == (0, 0, 0, 0, 0)

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_documents_and_queue_state(db)) == complete


_PROFESSIONAL_CONTACT_STATE = """
SELECT
    (SELECT string_agg(column_name, ',' ORDER BY column_name) FROM information_schema.columns
       WHERE table_schema = 'public' AND table_name = 'professional'
         AND column_name IN ('trade_name', 'phone', 'email', 'iban') AND is_nullable = 'YES'),
    (SELECT count(*) FROM pg_constraint WHERE conrelid = 'public.professional'::regclass
       AND contype = 'c'),
    (SELECT count(*) FROM pg_policies WHERE tablename = 'professional'
       AND policyname = 'tenant_isolation'),
    has_column_privilege('kapataz_app', 'public.professional', 'name', 'UPDATE')
"""


async def _professional_contact_state(db) -> tuple[object, ...]:
    engine = db.engine(OWNER_ROLE)
    async with engine.connect() as conn:
        row = (await conn.execute(text(_PROFESSIONAL_CONTACT_STATE))).one()
    await engine.dispose()
    return tuple(row)


@pytest.mark.req("RF-CF-01")
def test_la_0009_se_deshace_y_se_rehace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    # Cuatro CHECK de la 0009 y tres de la 0021: plazo de pago, serie y lock_version.
    complete = ("email,iban,phone,trade_name", 7, 1, True)
    assert asyncio.run(_professional_contact_state(db)) == complete

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0008_uso_de_ia")))
    assert asyncio.run(_professional_contact_state(db)) == (None, 0, 1, True)

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_professional_contact_state(db)) == complete


_DOCUMENT_LIST_INDEX = """
SELECT indexdef FROM pg_indexes
 WHERE schemaname = 'public' AND tablename = 'source_documents'
   AND indexname = 'ix_source_documents_tenant_id_uploaded_at'
"""


async def _document_list_index(db) -> str | None:
    engine = db.engine(OWNER_ROLE)
    async with engine.connect() as conn:
        value = await conn.scalar(text(_DOCUMENT_LIST_INDEX))
    await engine.dispose()
    return value


@pytest.mark.req("RF-IN-06")
def test_la_0010_se_deshace_y_se_rehace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    created = asyncio.run(_document_list_index(db))
    assert created is not None
    assert created.endswith("(tenant_id, uploaded_at, id)")

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0009_contacto_del_profesional")))
    assert asyncio.run(_document_list_index(db)) is None

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_document_list_index(db)) == created


_EXCLUSION_CHECKS = """
SELECT string_agg(conname || '=' || pg_get_constraintdef(oid), ' | ' ORDER BY conname)
  FROM pg_constraint
 WHERE conrelid = 'public.source_documents'::regclass
   AND conname IN ('ck_source_documents_discarded', 'ck_source_documents_failed',
                   'ck_source_documents_extraction', 'ck_source_documents_text_source',
                   'ck_source_documents_excluded')
"""

_INSERT_DOCUMENT = (
    "INSERT INTO source_documents (id, tenant_id, filename, content_hash, status, kind, "
    "text_source, discarded_as, failure, uploaded_at{origin}) VALUES (:id, :tenant, "
    "'Documento.pdf', :hash, :status, :kind, :text_source, :discarded_as, :failure, now(){value})"
)


def _document(
    tenant_id,
    status,
    *,
    kind=None,
    text_source=None,
    discarded_as=None,
    failure=None,
    origin=None,
):
    """Fila de ``source_documents``. ``origin`` solo desde la 0029."""
    document_id = uuid4()
    params = {
        "id": document_id,
        "hash": sha256(document_id.bytes).hexdigest(),
        "tenant": tenant_id,
        "status": status,
        "kind": kind,
        "text_source": text_source,
        "discarded_as": discarded_as,
        "failure": failure,
    }
    if origin is None:
        statement = _INSERT_DOCUMENT.format(origin="", value="")
    else:
        statement = _INSERT_DOCUMENT.format(origin=", origin", value=", :origin")
        params["origin"] = origin
    return document_id, (statement, params)


@pytest.mark.req("RN-08")
def test_la_0011_se_deshace_reabriendo_los_fallidos_y_descartados_excluidos(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    upgraded = asyncio.run(_owner_sql(db, (_EXCLUSION_CHECKS, {})))
    assert "ck_source_documents_excluded" in str(upgraded)

    tenant_id = uuid4()
    failed, insert_failed = _document(tenant_id, "excluded", failure="encrypted", origin="pdf")
    discarded, insert_discarded = _document(
        tenant_id,
        "excluded",
        kind="otro",
        text_source="pdf_text",
        discarded_as="desconocido",
        origin="pdf",
    )
    pending, insert_pending = _document(tenant_id, "uploaded", origin="pdf")
    asyncio.run(
        _owner_sql(
            db,
            _insert_tenant(tenant_id, "standard", None),
            insert_failed,
            insert_discarded,
            insert_pending,
        )
    )

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0010_listado_de_documentos")))
    rows = asyncio.run(_owner_sql(db, ("SELECT id, status FROM source_documents", {})))
    statuses = {row[0]: row[1] for row in rows}
    restored = asyncio.run(_owner_sql(db, (_EXCLUSION_CHECKS, {})))

    assert statuses == {failed: "failed", discarded: "discarded", pending: "uploaded"}
    assert "ck_source_documents_excluded" not in str(restored)
    assert "((status)::text = 'failed'::text) = (failure IS NOT NULL)" in str(restored)

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (_EXCLUSION_CHECKS, {}))) == upgraded


_INSERT_USER = (
    "INSERT INTO users (id, tenant_id, email, password_hash, email_verified_at, created_at) "
    "VALUES (:id, :tenant, :email, 'hash-del-usuario', NULL, now())"
)
_INSERT_LINK_0011 = (
    "INSERT INTO email_verifications (id, user_id, token_hash, expires_at, used_at) "
    "VALUES (:id, :user, :token, now() + interval '1 day', :used)"
)
_LINKS = "SELECT id, used_at IS NOT NULL FROM email_verifications ORDER BY used_at NULLS FIRST"
_INSERT_LINK_0012 = (
    "INSERT INTO email_verifications "
    "(id, user_id, token_hash, expires_at, used_at, password_hash) "
    "VALUES (:id, :user, :token, now(), :used, :hash)"
)
_PASSWORD_HASH_COLUMN = (
    "SELECT count(*) FROM information_schema.columns "
    "WHERE table_name = 'email_verifications' AND column_name = 'password_hash'"
)


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_la_0012_borra_los_enlaces_pendientes_sin_contrasena_y_se_deshace(create_database):
    """F-02: un enlace pendiente de antes no lleva la contraseña de su registro."""
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0011_excluir_fallidos")))
    tenant, user, pending, used = uuid4(), uuid4(), uuid4(), uuid4()
    asyncio.run(
        _owner_sql(
            db,
            _insert_tenant(tenant, "standard", None),
            (_INSERT_USER, {"id": user, "tenant": tenant, "email": "f02@example.com"}),
            (_INSERT_LINK_0011, {"id": pending, "user": user, "token": "a" * 64, "used": None}),
            (_INSERT_LINK_0011, {"id": used, "user": user, "token": "b" * 64, "used": START}),
        )
    )

    # Hasta la 0012 y no más: la 0034 cambia esta tabla.
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0012_contrasena_verificacion")))
    assert asyncio.run(_owner_sql(db, (_LINKS, {}))) == [(used, True)]

    # Pendiente si y solo si lleva contraseña.
    for used_at, password_hash in ((None, None), (START, "hash")):
        with pytest.raises(DBAPIError, match="ck_email_verifications_password_hash_pending"):
            asyncio.run(
                _owner_sql(
                    db,
                    (
                        _INSERT_LINK_0012,
                        {
                            "id": uuid4(),
                            "user": user,
                            "token": sha256(uuid4().bytes).hexdigest(),
                            "used": used_at,
                            "hash": password_hash,
                        },
                    ),
                )
            )

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0011_excluir_fallidos")))
    assert asyncio.run(_owner_sql(db, (_PASSWORD_HASH_COLUMN, {}))) == [(0,)]
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (_LINKS, {}))) == [(used, True)]


_SEARCH_STATE = """
SELECT
    (SELECT string_agg(tablename, ',' ORDER BY tablename) FROM pg_tables
       WHERE schemaname = 'public' AND tablename IN ('chunks', 'chunk_embeddings')),
    (SELECT count(*) FROM pg_ts_config WHERE cfgname = 'kapataz_es'),
    (SELECT count(*) FROM pg_constraint WHERE conname IN (
        'uq_historical_invoices_tenant_id_id_customer_id',
        'uq_historical_quotes_tenant_id_id_customer_id')),
    (SELECT count(*) FROM pg_extension WHERE extname = 'vector')
"""


@pytest.mark.req("RF-CO-04")
def test_la_0015_se_deshace_y_se_rehace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    complete = [("chunk_embeddings,chunks", 1, 2, 1)]
    assert asyncio.run(_owner_sql(db, (_SEARCH_STATE, {}))) == complete

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0014_asunto_del_historico")))
    # pgvector se queda: la crea el superusuario, no la migración.
    assert asyncio.run(_owner_sql(db, (_SEARCH_STATE, {}))) == [(None, 0, 0, 1)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (_SEARCH_STATE, {}))) == complete


_STALLED_JOBS_STATE = """
SELECT
    to_regclass('procrastinate.kapataz_stalled_jobs') IS NOT NULL,
    coalesce(has_table_privilege(
        'kapataz_app', to_regclass('procrastinate.kapataz_stalled_jobs'), 'UPDATE'), false)
"""


@pytest.mark.req("RNF-08")
def test_la_0016_se_deshace_y_se_rehace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (_STALLED_JOBS_STATE, {}))) == [(True, True)]

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0015_fragmentos_de_busqueda")))
    assert asyncio.run(_owner_sql(db, (_STALLED_JOBS_STATE, {}))) == [(False, False)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (_STALLED_JOBS_STATE, {}))) == [(True, True)]


_AGENT_STATE = """
SELECT
    (SELECT string_agg(tablename, ',' ORDER BY tablename) FROM pg_tables
       WHERE schemaname = 'public' AND tablename IN ('conversations', 'conversation_messages',
             'agent_runs', 'agent_steps', 'pending_actions')),
    (SELECT count(*) FROM pg_policies WHERE schemaname = 'public'
       AND policyname = 'tenant_isolation' AND tablename IN ('conversations',
           'conversation_messages', 'agent_runs', 'agent_steps', 'pending_actions')),
    (SELECT string_agg(proname, ',' ORDER BY proname) FROM pg_proc
       WHERE pronamespace = 'public'::regnamespace
         AND proname IN ('global_ai_usage', 'pending_actions_check_update')),
    (SELECT count(*) FROM pg_constraint WHERE conname = 'uq_users_tenant_id_id')
"""


@pytest.mark.req("RN-04")
@pytest.mark.req("RNF-13")
def test_la_0017_se_deshace_y_se_rehace(create_database):
    db = create_database()
    # Hasta la 0020: la 0021 quita la unicidad de users, que ya no usa ninguna clave.
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0020_fragmentos_de_presupuestos")))
    complete = [
        (
            "agent_runs,agent_steps,conversation_messages,conversations,pending_actions",
            5,
            "global_ai_usage,pending_actions_check_update",
            1,
        )
    ]
    assert asyncio.run(_owner_sql(db, (_AGENT_STATE, {}))) == complete

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0016_tareas_atascadas")))
    assert asyncio.run(_owner_sql(db, (_AGENT_STATE, {}))) == [(None, 0, None, 0)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0020_fragmentos_de_presupuestos")))
    assert asyncio.run(_owner_sql(db, (_AGENT_STATE, {}))) == complete


_TURN_USAGE_STATE = """
SELECT
    (SELECT is_nullable FROM information_schema.columns
       WHERE table_schema = 'public' AND table_name = 'ai_usage'
         AND column_name = 'agent_run_id'),
    (SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'fk_ai_usage_agent_run'),
    (SELECT string_agg(indexname, ',' ORDER BY indexname) FROM pg_indexes
       WHERE schemaname = 'public' AND indexname IN (
         'ix_ai_usage_tenant_id_agent_run_id',
         'ix_invoices_tenant_id_issue_date',
         'ix_historical_invoices_tenant_id_issue_date',
         'ix_historical_quotes_tenant_id_issue_date',
         'ix_quotes_tenant_id_created_at',
         'ix_invoice_lines_description_search',
         'ix_historical_lines_description_search'))
"""


@pytest.mark.req("RF-CO-03")
@pytest.mark.req("RNF-04")
@pytest.mark.req("RNF-13")
def test_la_0018_se_deshace_y_se_rehace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    complete = [
        (
            "YES",
            # Borrar el turno suelta el enlace sin tocar la cuenta del consumo.
            (
                "FOREIGN KEY (tenant_id, agent_run_id) REFERENCES agent_runs(tenant_id, id) "
                "ON DELETE SET NULL (agent_run_id)"
            ),
            (
                "ix_ai_usage_tenant_id_agent_run_id,ix_historical_invoices_tenant_id_issue_date,"
                "ix_historical_lines_description_search,ix_historical_quotes_tenant_id_issue_date,"
                "ix_invoice_lines_description_search,ix_invoices_tenant_id_issue_date,"
                "ix_quotes_tenant_id_created_at"
            ),
        )
    ]
    assert asyncio.run(_owner_sql(db, (_TURN_USAGE_STATE, {}))) == complete

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0017_agente")))
    assert asyncio.run(_owner_sql(db, (_TURN_USAGE_STATE, {}))) == [(None, None, None)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (_TURN_USAGE_STATE, {}))) == complete


# ------------------------------------------------------------------ 0019

_T19 = uuid4()
_C19 = uuid4()
_SENT_QUOTE, _SENT_VERSION = uuid4(), uuid4()
_LONG_QUOTE, _LONG_VERSION = uuid4(), uuid4()
_DRAFT_QUOTE, _DRAFT_VERSION = uuid4(), uuid4()
_CATALOG_ITEM = uuid4()

# Lo que cargaba seed_demo con la 0018: enviados con su validez y borradores
# con fecha de validez; una línea del catálogo con su muestra suelta.
_SEED_0018: list[tuple[str, dict[str, object]]] = [
    (
        (
            "INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at) "
            "VALUES (:t, NULL, 'standard', NULL, '2026-03-01T10:00:00+00')"
        ),
        {},
    ),
    (
        (
            "INSERT INTO customers (id, tenant_id, name, created_at) "
            "VALUES (:c, :t, 'Cliente Ejemplo', '2026-03-01T10:00:00+00')"
        ),
        {},
    ),
    (
        (
            "INSERT INTO quotes (id, tenant_id, customer_id, series, year, number, status, "
            "created_at) "
            "VALUES (:sq, :t, :c, 'P', 2026, 1, 'accepted', '2026-03-01T23:30:00+00'), "
            "(:lq, :t, :c, 'P', 2026, 2, 'sent', '2026-03-02T10:00:00+00'), "
            "(:dq, :t, :c, 'P', 2026, 3, 'draft', '2026-03-03T10:00:00+00')"
        ),
        {},
    ),
    (
        (
            "INSERT INTO quote_versions (id, tenant_id, quote_id, version, recipient_type, "
            "dwelling_over_two_years, valid_until, created_at) VALUES "
            # 23:30 UTC del 1 de marzo es ya el 2 en España: 15 días desde el 2.
            "(:sv, :t, :sq, 1, 'private', true, '2026-03-17', '2026-03-01T23:30:00+00'), "
            "(:lv, :t, :lq, 1, 'business', NULL, '2027-06-01', '2026-03-02T10:00:00+00'), "
            "(:dv, :t, :dq, 1, 'private', true, '2026-04-02', '2026-03-03T10:00:00+00')"
        ),
        {},
    ),
    (
        (
            "INSERT INTO quote_lines (id, tenant_id, quote_version_id, position, description, "
            "quantity, unit_price, price_source, price_source_samples, price_source_reference_id, "
            "discount_pct, is_material, outside_works) VALUES "
            "(gen_random_uuid(), :t, :sv, 1, 'Punto de luz', 2, 4500, 'catalog', 4, :item, "
            "NULL, false, false), "
            "(gen_random_uuid(), :t, :lv, 1, 'Alicatado', 12, 2450, 'manual', NULL, NULL, "
            "NULL, false, false), "
            "(gen_random_uuid(), :t, :dv, 1, 'Pintura', 1, NULL, 'none', NULL, NULL, "
            "NULL, false, false)"
        ),
        {},
    ),
]
_IDS_0019: dict[str, object] = {
    "t": _T19,
    "c": _C19,
    "sq": _SENT_QUOTE,
    "sv": _SENT_VERSION,
    "lq": _LONG_QUOTE,
    "lv": _LONG_VERSION,
    "dq": _DRAFT_QUOTE,
    "dv": _DRAFT_VERSION,
    "item": _CATALOG_ITEM,
}
_VERSIONS_0019 = (
    "SELECT id, sent_at IS NOT NULL, validity_days, valid_until::text "
    "FROM quote_versions WHERE tenant_id = :t ORDER BY created_at"
)


def _with_ids(statements):
    return [(statement, _IDS_0019) for statement, _ in statements]


@pytest.mark.req("RF-PR-04")
@pytest.mark.req("RF-PR-05")
def test_la_0019_rellena_lo_cargado_y_se_deshace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0018_uso_por_turno_y_consultas")))
    asyncio.run(_owner_sql(db, *_with_ids(_SEED_0018)))

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))

    versions = asyncio.run(_owner_sql(db, (_VERSIONS_0019, _IDS_0019)))
    assert versions == [
        # Enviada: el envío es el alta y la validez cuenta desde el día en España.
        (_SENT_VERSION, True, 15, "2026-03-17"),
        # Más de 365 días no es una validez: 30 desde el envío.
        (_LONG_VERSION, True, 30, "2026-04-01"),
        # Borrador: los días desde el alta y sin fecha hasta enviarlo.
        (_DRAFT_VERSION, False, 30, None),
    ]
    lines = asyncio.run(
        _owner_sql(
            db,
            (
                (
                    "SELECT price_source_reference_kind, price_source_samples FROM quote_lines "
                    "WHERE quote_version_id = :sv"
                ),
                _IDS_0019,
            ),
        )
    )
    assert lines == [("catalog_item", None)]

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0018_uso_por_turno_y_consultas")))
    restored = asyncio.run(
        _owner_sql(
            db,
            (
                (
                    "SELECT id, valid_until::text FROM quote_versions WHERE tenant_id = :t "
                    "ORDER BY created_at"
                ),
                _IDS_0019,
            ),
        )
    )
    # El borrador vuelve a tener fecha: el alta en España más sus días.
    assert restored == [
        (_SENT_VERSION, "2026-03-17"),
        (_LONG_VERSION, "2026-04-01"),
        (_DRAFT_VERSION, "2026-04-02"),
    ]
    tables = asyncio.run(_tables(db))
    assert not {"audit_events", "catalog_suggestion_dismissals"} & tables

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert {"audit_events", "catalog_suggestion_dismissals"} <= asyncio.run(_tables(db))


@pytest.mark.req("RN-07")
def test_la_0019_no_se_aplica_con_lineas_de_mediana_sin_rango(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0018_uso_por_turno_y_consultas")))
    seed = _with_ids(_SEED_0018[:4])
    seed.append(
        (
            (
                "INSERT INTO quote_lines (id, tenant_id, quote_version_id, position, description, "
                "quantity, unit_price, price_source, price_source_samples, discount_pct, "
                "is_material, outside_works) VALUES (gen_random_uuid(), :t, :dv, 1, "
                "'Mano de obra', 8, 3500, 'history_median', 5, NULL, false, false)"
            ),
            _IDS_0019,
        )
    )
    asyncio.run(_owner_sql(db, *seed))

    with pytest.raises(DBAPIError) as failure:
        asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))

    assert getattr(failure.value.orig, "sqlstate", None) == "KZQ02"
    version = asyncio.run(_owner_sql(db, ("SELECT version_num FROM alembic_version", {})))
    assert version == [("0018_uso_por_turno_y_consultas",)]
    # La base queda como la dejan las migraciones.
    asyncio.run(_owner_sql(db, ("DELETE FROM quote_lines", {})))
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


# ------------------------------------------------------------------ 0020

_QUOTE_CHUNK = (
    "INSERT INTO chunks (id, tenant_id, quote_version_id, document_kind, chunk_kind, "
    "customer_id, issue_date, amount, content) VALUES (gen_random_uuid(), :t, :sv, "
    "'presupuesto', 'document', :c, '2026-03-02', 9000, 'Punto de luz')"
)
_CHUNKS_0020 = """
SELECT
    (SELECT count(*) FROM information_schema.columns
       WHERE table_schema = 'public' AND table_name = 'chunks'
         AND column_name = 'quote_version_id'),
    (SELECT pg_get_constraintdef(oid) LIKE '%quote_version_id%' FROM pg_constraint
       WHERE conname = 'ck_chunks_one_document'),
    (SELECT pg_get_constraintdef(oid) LIKE '%NULLS NOT DISTINCT%' FROM pg_constraint
       WHERE conname = 'uq_chunks_position'),
    (SELECT count(*) FROM chunks)
"""


@pytest.mark.req("RF-CO-04")
def test_la_0020_se_deshace_sin_los_fragmentos_de_presupuestos_y_se_rehace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0018_uso_por_turno_y_consultas")))
    asyncio.run(_owner_sql(db, *_with_ids(_SEED_0018)))
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    asyncio.run(_owner_sql(db, (_QUOTE_CHUNK, _IDS_0019)))
    assert asyncio.run(_owner_sql(db, (_CHUNKS_0020, {}))) == [(1, True, True, 1)]

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0019_presupuestos")))
    assert asyncio.run(_owner_sql(db, (_CHUNKS_0020, {}))) == [(0, False, True, 0)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (_CHUNKS_0020, {}))) == [(1, True, True, 0)]


# ------------------------------------------------------------------ 0021

_PARENT, _DEMO = uuid4(), uuid4()
_USER = uuid4()
_IDS_0021: dict[str, object] = {
    "parent": _PARENT,
    "demo": _DEMO,
    "user": _USER,
    "conversation": uuid4(),
    "run": uuid4(),
    "invoice": uuid4(),
    "customer": uuid4(),
    "payment": uuid4(),
}
_SEED_0020 = (
    (
        "INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at) VALUES "
        "(:parent, NULL, 'standard', NULL, now()), (:demo, NULL, 'demo', :parent, now())"
    ),
    (
        "INSERT INTO professional (tenant_id, name, updated_at) VALUES "
        "(:parent, 'Cuenta Ejemplo', now()), (:demo, 'Demo Ejemplo', now())"
    ),
    (
        "INSERT INTO users (id, tenant_id, email, password_hash, created_at) "
        "VALUES (:user, :parent, 'usuario@ejemplo.test', 'x', now())"
    ),
    (
        "INSERT INTO customers (id, tenant_id, name, created_at) "
        "VALUES (:customer, :demo, 'Cliente Ejemplo', now())"
    ),
    (
        "INSERT INTO invoices (id, tenant_id, customer_id, status, invoice_type, series, "
        "regime_key, operation_class, tax_rate, base_total, tax_total, total_amount, "
        "withholding_amount, guarantee_amount, amount_due, created_at) "
        "VALUES (:invoice, :demo, :customer, 'draft', 'F1', 'F', '01', 'S1', 21, "
        "0, 0, 0, 0, 0, 0, now())"
    ),
)
_DEMO_CONVERSATION = (
    (
        "INSERT INTO conversations (id, tenant_id, user_id, created_at, last_message_at) "
        "VALUES (:conversation, :demo, :user, now(), now())"
    ),
    (
        "INSERT INTO agent_runs (id, tenant_id, user_id, conversation_id, route, "
        "prompt_version, prompt_hash, started_at) "
        "VALUES (:run, :demo, :user, :conversation, 'chat', 'v1', repeat('a', 64), now())"
    ),
)
_STATE_0021 = """
SELECT
    to_regclass('public.payment_voids') IS NOT NULL,
    (SELECT count(*) FROM pg_proc WHERE proname = 'check_user_of_account'),
    -- Los de la 0021; la 0026 añade el de transcriptions.
    (SELECT count(*) FROM pg_trigger WHERE tgname LIKE '%_check_user'
       AND tgname <> 'transcriptions_check_user'),
    (SELECT count(*) FROM pg_trigger WHERE tgname = 'payments_invoice_issued'),
    (SELECT count(*) FROM pg_constraint WHERE conname = 'uq_users_tenant_id_id'),
    (SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public'
       AND (table_name, column_name) IN (
         ('professional', 'payment_days'), ('professional', 'invoice_series'),
         ('professional', 'lock_version'), ('customers', 'lock_version'),
         ('invoices', 'lock_version'), ('invoices', 'issuer_iban'), ('invoice_lines', 'unit'),
         ('quote_versions', 'recipient_name'), ('payments', 'kind'), ('sessions', 'in_demo'))),
    (SELECT count(*) FROM conversations),
    (SELECT count(*) FROM agent_runs WHERE user_id IS NOT NULL)
"""


def _with_ids_0021(statements):
    return [(statement, _IDS_0021) for statement in statements]


@pytest.mark.req("RF-CF-01")
@pytest.mark.req("RF-CF-04")
def test_la_0021_rellena_las_series_y_se_deshace_sin_las_conversaciones_de_la_demo(
    create_database,
):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0020_fragmentos_de_presupuestos")))
    asyncio.run(_owner_sql(db, *_with_ids_0021(_SEED_0020)))

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))

    # La demostración ya cargada pasa a la serie que usa seed_demo.
    series = (
        "SELECT tenant_id, invoice_series, payment_days, lock_version FROM professional "
        "ORDER BY tenant_id = :demo"
    )
    assert asyncio.run(_owner_sql(db, (series, _IDS_0021))) == [
        (_PARENT, "F", 30, 0),
        (_DEMO, "FK", 30, 0),
    ]
    # El usuario de la cuenta padre conversa en la demostración.
    asyncio.run(_owner_sql(db, *_with_ids_0021(_DEMO_CONVERSATION)))
    assert asyncio.run(_owner_sql(db, (_STATE_0021, {}))) == [(True, 1, 4, 1, 0, 10, 1, 1)]

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0020_fragmentos_de_presupuestos")))
    # La traza se queda, sin usuario ni conversación.
    assert asyncio.run(_owner_sql(db, (_STATE_0021, {}))) == [(False, 0, 0, 0, 1, 0, 0, 0)]
    assert asyncio.run(_owner_sql(db, ("SELECT count(*) FROM agent_runs", {}))) == [(1,)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (_STATE_0021, {}))) == [(True, 1, 4, 1, 0, 10, 0, 0)]


@pytest.mark.req("RF-FA-08")
@pytest.mark.req("RN-F-10")
def test_la_0021_no_se_deshace_si_hay_datos_de_facturacion_que_se_perderian(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0021_facturas")))
    asyncio.run(_owner_sql(db, *_with_ids_0021(_SEED_0020)))
    # Un destinatario que la 0020 no conoce.
    rented = (
        "UPDATE invoices SET recipient_type = 'rented_dwelling', dwelling_over_two_years = true"
    )
    asyncio.run(_owner_sql(db, (rented, {})))

    with pytest.raises(DBAPIError) as failure:
        asyncio.run(
            run_alembic(db, lambda c: command.downgrade(c, "0020_fragmentos_de_presupuestos"))
        )

    assert getattr(failure.value.orig, "sqlstate", None) == "KZF00"
    version = asyncio.run(_owner_sql(db, ("SELECT version_num FROM alembic_version", {})))
    assert version == [("0021_facturas",)]


# ------------------------------------------------------------------ 0023

_CITING_LINES = (
    (
        "INSERT INTO invoice_lines (id, tenant_id, invoice_id, position, description, quantity, "
        "unit_price, is_material, outside_works) "
        "VALUES (gen_random_uuid(), :demo, :invoice, 1, 'Mano de obra', 1, 1000, false, false)"
    ),
    (
        "INSERT INTO invoice_lines (id, tenant_id, invoice_id, position, description, quantity, "
        "unit_price, is_material, outside_works, rectified_invoice_id, "
        "rectified_position) "
        "VALUES (gen_random_uuid(), :demo, :invoice, 2, 'Mano de obra', 1, -100, false, false, "
        ":invoice, 1)"
    ),
)
_STATE_0023 = """
SELECT
    (SELECT count(*) FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'invoice_lines'
       AND column_name IN ('rectified_invoice_id', 'rectified_position')),
    to_regclass('public.ix_invoice_lines_rectified') IS NOT NULL,
    (SELECT count(*) FROM pg_constraint
     WHERE conname IN ('ck_invoice_lines_rectified', 'fk_invoice_lines_rectified')),
    (SELECT count(*) FROM invoice_lines)
"""


@pytest.mark.req("RF-FA-04")
def test_la_0023_va_y_vuelve_si_no_se_pierde_que_linea_corrige_cada_una(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0020_fragmentos_de_presupuestos")))
    asyncio.run(_owner_sql(db, *_with_ids_0021(_SEED_0020)))
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0022_fecha_de_expedicion")))
    asyncio.run(_owner_sql(db, *_with_ids_0021(_CITING_LINES[:1])))

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0023_rectificativas")))
    assert asyncio.run(_owner_sql(db, (_STATE_0023, {}))) == [(2, True, 2, 1)]
    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0022_fecha_de_expedicion")))
    assert asyncio.run(_owner_sql(db, (_STATE_0023, {}))) == [(0, False, 0, 1)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0023_rectificativas")))
    asyncio.run(_owner_sql(db, *_with_ids_0021(_CITING_LINES[1:])))
    with pytest.raises(DBAPIError) as failure:
        asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0022_fecha_de_expedicion")))
    assert getattr(failure.value.orig, "sqlstate", None) == "KZF00"


# ------------------------------------------------------------------ 0024

_INVOICE_CHUNK = (
    "INSERT INTO chunks (id, tenant_id, invoice_id, document_kind, chunk_kind, "
    "customer_id, issue_date, amount, content) VALUES (gen_random_uuid(), :demo, :invoice, "
    "'factura', 'document', :customer, '2026-12-17', 9000, 'Punto de luz')"
)
# Con «[^_]», para no contar historical_invoice_id.
_STATE_0024 = """
SELECT
    (SELECT count(*) FROM information_schema.columns
       WHERE table_schema = 'public' AND table_name = 'chunks' AND column_name = 'invoice_id'),
    (SELECT pg_get_constraintdef(oid) ~ '[^_]invoice_id' FROM pg_constraint
       WHERE conname = 'ck_chunks_one_document'),
    (SELECT pg_get_constraintdef(oid) ~ '[^_]invoice_id' FROM pg_constraint
       WHERE conname = 'ck_chunks_document_kind'),
    (SELECT pg_get_constraintdef(oid) ~ '[^_]invoice_id' FROM pg_constraint
       WHERE conname = 'uq_chunks_position'),
    to_regclass('public.ix_chunks_tenant_id_invoice_id') IS NOT NULL,
    (SELECT count(*) FROM chunks)
"""


@pytest.mark.req("RF-CO-04")
@pytest.mark.req("RN-F-08")
def test_la_0024_se_deshace_sin_los_fragmentos_de_facturas_y_se_rehace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0020_fragmentos_de_presupuestos")))
    asyncio.run(_owner_sql(db, *_with_ids_0021(_SEED_0020)))
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    asyncio.run(_owner_sql(db, (_INVOICE_CHUNK, _IDS_0021)))
    assert asyncio.run(_owner_sql(db, (_STATE_0024, {}))) == [(1, True, True, True, True, 1)]

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0023_rectificativas")))
    assert asyncio.run(_owner_sql(db, (_STATE_0024, {}))) == [(0, False, False, False, False, 0)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (_STATE_0024, {}))) == [(1, True, True, True, True, 0)]


# ------------------------------------------------------------------ 0025

_CORRECTED_LINE = (
    "INSERT INTO invoice_lines (id, tenant_id, invoice_id, position, description, quantity, "
    "unit_price, is_material, outside_works, rectified_invoice_id, rectified_position, "
    "corrected_quantity) "
    "VALUES (gen_random_uuid(), :demo, :invoice, 3, 'Mano de obra', 1, -100, false, false, "
    ":invoice, 1, 0)"
)
_STATE_0025 = """
SELECT
    (SELECT count(*) FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'invoice_lines'
       AND column_name = 'corrected_quantity'),
    (SELECT count(*) FROM pg_constraint WHERE conname = 'ck_invoice_lines_corrected_quantity'),
    (SELECT count(*) FROM invoice_lines)
"""


@pytest.mark.req("RN-F-11")
def test_la_0025_va_y_vuelve_si_no_se_pierde_ninguna_cantidad_corregida(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0020_fragmentos_de_presupuestos")))
    asyncio.run(_owner_sql(db, *_with_ids_0021(_SEED_0020)))
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0024_fragmentos_de_facturas")))
    asyncio.run(_owner_sql(db, *_with_ids_0021(_CITING_LINES)))

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0025_cantidad_corregida")))
    assert asyncio.run(_owner_sql(db, (_STATE_0025, {}))) == [(1, 1, 2)]
    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0024_fragmentos_de_facturas")))
    assert asyncio.run(_owner_sql(db, (_STATE_0025, {}))) == [(0, 0, 2)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0025_cantidad_corregida")))
    asyncio.run(_owner_sql(db, *_with_ids_0021((_CORRECTED_LINE,))))
    with pytest.raises(DBAPIError) as failure:
        asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0024_fragmentos_de_facturas")))
    assert getattr(failure.value.orig, "sqlstate", None) == "KZF00"


# ------------------------------------------------------------------ 0026

_INSERT_TRANSCRIPTION = (
    "INSERT INTO transcriptions (id, tenant_id, user_id, status, duration_ms, created_at) "
    "VALUES (gen_random_uuid(), :demo, :user, 'queued', 3000, now())"
)
_STATE_0026 = """
SELECT
    to_regclass('public.transcriptions') IS NOT NULL,
    (SELECT count(*) FROM pg_trigger WHERE tgname = 'transcriptions_check_user'),
    (SELECT count(*) FROM pg_indexes WHERE indexname = 'uq_transcriptions_active_user'),
    (SELECT count(*) FROM pg_policies WHERE tablename = 'transcriptions')
"""


@pytest.mark.req("RF-VO-03")
def test_la_0026_crea_las_transcripciones_y_se_deshace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0020_fragmentos_de_presupuestos")))
    asyncio.run(_owner_sql(db, *_with_ids_0021(_SEED_0020)))
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0026_transcripciones")))
    # En la demostración dicta el usuario de la cuenta padre.
    asyncio.run(_owner_sql(db, *_with_ids_0021((_INSERT_TRANSCRIPTION,))))
    assert asyncio.run(_owner_sql(db, (_STATE_0026, {}))) == [(True, 1, 1, 1)]

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0025_cantidad_corregida")))
    assert asyncio.run(_owner_sql(db, (_STATE_0026, {}))) == [(False, 0, 0, 0)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (_STATE_0026, {}))) == [(True, 1, 1, 1)]


_ORIGINS = "SELECT id, origin, failure FROM source_documents"


@pytest.mark.req("RF-IN-01")
@pytest.mark.req("RF-IN-10")
def test_la_0029_rellena_el_origen_y_se_deshace_sin_los_fallos_de_foto(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0028_compras")))
    tenant_id = uuid4()
    pdf, insert_pdf = _document(tenant_id, "read", text_source="pdf_text")
    scan, insert_scan = _document(tenant_id, "read", text_source="ocr")
    pending, insert_pending = _document(tenant_id, "uploaded")
    asyncio.run(
        _owner_sql(
            db, _insert_tenant(tenant_id, "standard", None), insert_pdf, insert_scan, insert_pending
        )
    )

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    origins = {row[0]: row[1] for row in asyncio.run(_owner_sql(db, (_ORIGINS, {})))}
    assert origins == {pdf: "pdf", scan: "scan", pending: "pdf"}

    # Lo que el esquema no admite: un fallo de foto en un PDF y un escaneado sin OCR.
    for bad in (
        _document(tenant_id, "failed", failure="photo_unreadable", origin="pdf")[1],
        _document(tenant_id, "read", text_source="pdf_text", origin="scan")[1],
        _document(tenant_id, "uploaded", origin="fax")[1],
    ):
        with pytest.raises(DBAPIError, match="check constraint"):
            asyncio.run(_owner_sql(db, bad))

    unreadable, insert_unreadable = _document(
        tenant_id, "failed", failure="photo_unreadable", origin="photo"
    )
    read_photo, insert_read_photo = _document(tenant_id, "read", text_source="ocr", origin="photo")
    asyncio.run(_owner_sql(db, insert_unreadable, insert_read_photo))

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0028_compras")))
    rows = asyncio.run(_owner_sql(db, ("SELECT id, failure FROM source_documents", {})))

    # Las fotos ya convertidas son PDF; su fallo de foto, ilegible.
    assert {row[0]: row[1] for row in rows} == {
        pdf: None,
        scan: None,
        pending: None,
        unreadable: "unreadable",
        read_photo: None,
    }

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    origins = {row[0]: row[1] for row in asyncio.run(_owner_sql(db, (_ORIGINS, {})))}
    assert origins[read_photo] == "scan"


@pytest.mark.req("RF-IN-10")
def test_la_0029_no_se_deshace_con_fotos_sin_convertir(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0029_fotos")))
    tenant_id = uuid4()
    _, insert_photos = _document(tenant_id, "uploaded", origin="photo")
    asyncio.run(_owner_sql(db, _insert_tenant(tenant_id, "standard", None), insert_photos))

    with pytest.raises(DBAPIError) as failure:
        asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0028_compras")))

    assert getattr(failure.value.orig, "sqlstate", None) == "KZF00"
    version = asyncio.run(_owner_sql(db, ("SELECT version_num FROM alembic_version", {})))
    assert version == [("0029_fotos",)]


# ------------------------------------------------- compras confirmadas (migración 0030)


_KINDS = "SELECT id, discarded_as, kind_chosen, issuer_doubt FROM source_documents"


@pytest.mark.req("RF-IN-02")
@pytest.mark.req("RN-14")
def test_la_0030_convierte_los_descartes_de_proveedor_y_se_deshace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0029_fotos")))
    tenant_id = uuid4()
    read = {"text_source": "pdf_text", "origin": "pdf"}
    (invoice, note, letter, rescued), inserts = zip(
        _document(tenant_id, "discarded", kind="otro", discarded_as="factura_proveedor", **read),
        _document(tenant_id, "excluded", kind="otro", discarded_as="albaran_proveedor", **read),
        _document(tenant_id, "discarded", kind="otro", discarded_as="carta_comunidad", **read),
        _document(tenant_id, "read", kind="factura", **read),
        strict=True,
    )
    asyncio.run(_owner_sql(db, _insert_tenant(tenant_id, "standard", None), *inserts))

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))

    rows = {row[0]: tuple(row[1:]) for row in asyncio.run(_owner_sql(db, (_KINDS, {})))}
    assert rows == {
        invoice: ("desconocido", False, None),
        note: ("desconocido", False, None),
        letter: ("carta_comunidad", False, None),
        # Rescatarlo no es elegir la clase con los NIF leídos (S9b-17).
        rescued: (None, False, None),
    }
    # Ya no es un motivo de descarte.
    _, supplier_discard = _document(
        tenant_id, "discarded", kind="otro", discarded_as="factura_proveedor", **read
    )
    with pytest.raises(DBAPIError, match="ck_source_documents_discarded_as_values"):
        asyncio.run(_owner_sql(db, supplier_discard))

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0029_fotos")))
    asyncio.run(_owner_sql(db, supplier_discard))
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


@pytest.mark.req("RN-14")
def test_la_0030_no_se_deshace_con_documentos_de_proveedor(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0030_compras_confirmadas")))
    tenant_id = uuid4()
    _, insert_rescued = _document(
        tenant_id, "read", kind="factura_proveedor", text_source="pdf_text", origin="pdf"
    )
    asyncio.run(_owner_sql(db, _insert_tenant(tenant_id, "standard", None), insert_rescued))

    with pytest.raises(DBAPIError) as failure:
        asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0029_fotos")))

    assert getattr(failure.value.orig, "sqlstate", None) == "KZF00"
    version = asyncio.run(_owner_sql(db, ("SELECT version_num FROM alembic_version", {})))
    assert version == [("0030_compras_confirmadas",)]


# --------------------------------------------- consultas de compras del agente (migración 0032)


@pytest.mark.req("RF-CO-07")
@pytest.mark.req("RF-CM-03")
def test_la_0032_admite_las_consultas_de_compras_en_la_traza_y_se_deshace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0031_posible_duplicado")))
    tenant_id, user_id, conversation_id, run_id = (uuid4() for _ in range(4))
    ids: dict[str, object] = {
        "t": tenant_id,
        "u": user_id,
        "c": conversation_id,
        "r": run_id,
    }

    def step(position, tool):
        return (
            (
                "INSERT INTO agent_steps (id, tenant_id, agent_run_id, position, iteration, tool, "
                "allowed, valid, duration_ms, started_at) VALUES (gen_random_uuid(), :t, :r, "
                ":p, 1, :tool, true, true, 1, now())"
            ),
            {"t": tenant_id, "r": run_id, "p": position, "tool": tool},
        )

    asyncio.run(
        _owner_sql(
            db,
            _insert_tenant(tenant_id, "standard", None),
            (
                (
                    "INSERT INTO users (id, tenant_id, email, password_hash, created_at) "
                    "VALUES (:u, :t, 'usuario@ejemplo.test', 'x', now())"
                ),
                ids,
            ),
            (
                (
                    "INSERT INTO conversations (id, tenant_id, user_id, created_at, "
                    "last_message_at) VALUES (:c, :t, :u, now(), now())"
                ),
                ids,
            ),
            (
                (
                    "INSERT INTO agent_runs (id, tenant_id, user_id, conversation_id, route, "
                    "prompt_version, prompt_hash, started_at) "
                    "VALUES (:r, :t, :u, :c, 'chat', 'v1', repeat('a', 64), now())"
                ),
                ids,
            ),
            step(0, "total_facturado"),
        )
    )
    with pytest.raises(DBAPIError, match="ck_agent_steps_tool"):
        asyncio.run(_owner_sql(db, step(1, "total_comprado")))

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0032_consultas_de_compras")))
    added = ("buscar_proveedores", "total_comprado", "precio_de_coste")
    asyncio.run(_owner_sql(db, *(step(n, tool) for n, tool in enumerate(added, start=1))))
    with pytest.raises(DBAPIError, match="ck_agent_steps_tool"):
        asyncio.run(_owner_sql(db, step(9, "otra")))

    # Una con un resultado sospechoso: cierra las escrituras de su conversación (S6-06).
    asyncio.run(
        _owner_sql(
            db,
            (
                (
                    "UPDATE agent_steps SET suspicious = true, "
                    """parameters = '{"desde": "2026-01-01"}' WHERE tool = 'precio_de_coste'"""
                ),
                {},
            ),
        )
    )

    # Al volver atrás se van las llamadas que la versión anterior no conoce, menos esa.
    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0031_posible_duplicado")))
    kept = "SELECT tool, suspicious, parameters::text FROM agent_steps ORDER BY position"
    assert asyncio.run(_owner_sql(db, (kept, {}))) == [
        ("total_facturado", False, "{}"),
        ("listar_facturas", True, "{}"),
    ]
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


# ------------------------------------- posible duplicado y listado de compras (migración 0031)


_LISTING_INDEXES = (
    "SELECT indexdef FROM pg_indexes WHERE tablename = 'purchase_documents' "
    "AND indexname LIKE 'ix\\_purchase\\_documents\\_%' ORDER BY indexname"
)


def _extracted_document(tenant_id, extraction):
    """Un documento listo con los cuatro campos de los que sale su clave, como los guarda la app."""
    document_id, insert = _document(tenant_id, "read", text_source="pdf_text", origin="pdf")
    issuer = extraction.issuer
    issued = extraction.issue_date.value
    values = {
        "issuer.name": issuer.name.value,
        "issuer.tax_id": issuer.tax_id.value,
        "number": extraction.number.value,
        "issue_date": None if issued is None else issued.isoformat(),
    }
    ids = {"id": extraction.id, "tenant": tenant_id, "document": document_id}
    return document_id, [
        insert,
        (
            (
                "INSERT INTO extractions (id, tenant_id, source_document_id, origin, kind, "
                "field_count, created_at) VALUES (:id, :tenant, :document, 'model', "
                "'factura_proveedor', 4, now())"
            ),
            ids,
        ),
        *(
            (
                (
                    "INSERT INTO extraction_fields (tenant_id, extraction_id, path, value, "
                    "confidence) VALUES (:tenant, :id, :path, :value, 'high')"
                ),
                {"tenant": tenant_id, "id": extraction.id, "path": path, "value": value},
            )
            for path, value in values.items()
        ),
        (
            (
                "UPDATE source_documents SET status = 'ready', kind = 'factura_proveedor', "
                "current_extraction_id = :id WHERE id = :document"
            ),
            {"id": extraction.id, "document": document_id},
        ),
    ]


@pytest.mark.req("RF-IN-05")
def test_la_0031_calcula_la_misma_clave_que_el_dominio_y_se_deshace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0030_compras_confirmadas")))
    before = asyncio.run(_owner_sql(db, (_LISTING_INDEXES, {})))
    tenant_id = uuid4()
    extractions = [
        model_supplier_extraction(),
        model_supplier_extraction(issuer=party("Otro", f"ES{SUPPLIER_NIF}"), number=ok("F 9 / a")),
        model_supplier_extraction(issuer=party("Suministros  PÉREZ", None)),
        model_supplier_extraction(issuer=party("Fournitures", "FR12345678901")),
        model_supplier_extraction(number=none()),
        model_supplier_extraction(issuer=party(None, None)),
        model_supplier_extraction(issue_date=none()),
    ]
    documents = [_extracted_document(tenant_id, extraction) for extraction in extractions]
    asyncio.run(
        _owner_sql(
            db,
            _insert_tenant(tenant_id, "standard", None),
            *(statement for _, statements in documents for statement in statements),
        )
    )

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0031_posible_duplicado")))

    rows = asyncio.run(
        _owner_sql(db, ("SELECT id, duplicate_key, duplicate_of FROM source_documents", {}))
    )
    assert {row[0]: row[1] for row in rows} == {
        document_id: duplicate_key(extraction)
        for (document_id, _), extraction in zip(documents, extractions, strict=True)
    }
    assert {row[2] for row in rows} == {None}
    listing = [row[0] for row in asyncio.run(_owner_sql(db, (_LISTING_INDEXES, {})))]
    assert [str(definition).rsplit("(", 1)[1] for definition in listing] == [
        "tenant_id, issue_date, id)",
        "tenant_id, supplier_id, issue_date, id)",
    ]

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0030_compras_confirmadas")))
    assert asyncio.run(_owner_sql(db, (_LISTING_INDEXES, {}))) == before
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


# --------------------------------------------------------- aviso de IA (Bloque 10, migración 0033)


@pytest.mark.req("RNF-01")
def test_la_0033_guarda_la_version_y_la_fecha_juntas_y_se_deshace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0032_consultas_de_compras")))
    tenant_id = uuid4()
    asyncio.run(
        _owner_sql(
            db,
            _insert_tenant(tenant_id, "standard", None),
            (
                (
                    "INSERT INTO users (id, tenant_id, email, password_hash, created_at) "
                    "VALUES (gen_random_uuid(), :t, 'usuario@ejemplo.test', 'x', now())"
                ),
                {"t": tenant_id},
            ),
        )
    )

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0033_aviso_de_ia")))
    accepted = "SELECT ai_notice_version, ai_notice_accepted_at FROM users"
    # Quien ya tenía cuenta no ha aceptado nada.
    assert asyncio.run(_owner_sql(db, (accepted, {}))) == [(None, None)]
    with pytest.raises(DBAPIError, match="ck_users_ai_notice"):
        asyncio.run(_owner_sql(db, ("UPDATE users SET ai_notice_version = '2026-12-27'", {})))
    both = "UPDATE users SET ai_notice_version = '2026-12-27', ai_notice_accepted_at = now()"
    asyncio.run(_owner_sql(db, (both, {})))

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0032_consultas_de_compras")))
    columns = (
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'users' AND column_name LIKE 'ai_notice%'"
    )
    assert asyncio.run(_owner_sql(db, (columns, {}))) == [(0,)]
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


# --------------------------------------------------------------- acceso (Bloque 10, migración 0034)


@pytest.mark.req("RF-AC-01", "RF-AC-03")
def test_la_0034_conserva_los_enlaces_pendientes_y_se_deshace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0033_aviso_de_ia")))
    tenant, user, pending, used = uuid4(), uuid4(), uuid4(), uuid4()
    link = {"user": user, "token": "a" * 64}
    asyncio.run(
        _owner_sql(
            db,
            _insert_tenant(tenant, "standard", None),
            (_INSERT_USER, {"id": user, "tenant": tenant, "email": "f03@example.com"}),
            (_INSERT_LINK_0012, {**link, "id": pending, "used": None, "hash": "hash"}),
            (
                _INSERT_LINK_0012,
                {"id": used, "user": user, "token": "b" * 64, "used": START, "hash": None},
            ),
        )
    )

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0034_acceso")))
    links = "SELECT id, email FROM email_verifications ORDER BY used_at NULLS FIRST"
    both = [(pending, "f03@example.com"), (used, "f03@example.com")]
    assert asyncio.run(_owner_sql(db, (links, {}))) == both
    # Una petición de alguien sin cuenta, y una sin nada que enviar.
    asyncio.run(
        _owner_sql(
            db,
            (
                (
                    "INSERT INTO email_verifications (id, email, expires_at, password_hash) VALUES "
                    "(gen_random_uuid(), 'nueva@example.com', now(), 'hash'), "
                    "(gen_random_uuid(), NULL, now(), NULL)"
                ),
                {},
            ),
        )
    )

    # Al deshacerla solo quedan las que tenían usuario y enlace.
    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0033_aviso_de_ia")))
    owners = "SELECT id, user_id FROM email_verifications ORDER BY used_at NULLS FIRST"
    assert asyncio.run(_owner_sql(db, (owners, {}))) == [(pending, user), (used, user)]
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (links, {}))) == both


@pytest.mark.req("RF-AC-02", "RF-AC-04")
def test_la_0035_deja_a_todos_sin_segundo_factor_y_se_deshace(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0034_acceso")))
    tenant, user = uuid4(), uuid4()
    asyncio.run(
        _owner_sql(
            db,
            _insert_tenant(tenant, "standard", None),
            (_INSERT_USER, {"id": user, "tenant": tenant, "email": "k5@example.com"}),
        )
    )
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0035_segundo_factor")))
    state = "SELECT second_factor_secret, recovery_code_hashes FROM users"
    assert asyncio.run(_owner_sql(db, (state, {}))) == [(None, [])]

    # Activo sin secreto o con más de diez códigos no se guarda.
    active = "UPDATE users SET second_factor_activated_at = now(), second_factor_last_step = 1"
    hashes = ", second_factor_secret = 'x', recovery_code_hashes = array_fill('a'::varchar, '{11}')"
    for bad in (active, active + hashes):
        with pytest.raises(DBAPIError, match="ck_users_"):
            asyncio.run(_owner_sql(db, (bad, {})))

    counter = (
        "INSERT INTO auth_throttles (email_hash, ip_hash, scope, attempts, updated_at) "
        "VALUES ('e', '', :scope, '{}', now())"
    )
    counters: list[tuple[str, dict[str, object]]] = [
        (counter, {"scope": s})
        for s in ("login_email", "login_device", "second_factor", "second_factor_alert")
    ]
    asyncio.run(
        _owner_sql(
            db,
            (f"{active}, second_factor_secret = 'x'", {}),
            *counters,
            ("SELECT remove_second_factor(:u)", {"u": user}),
        )
    )

    # Al deshacerla se quedan el usuario y los contadores de antes.
    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0034_acceso")))
    scopes = "SELECT scope FROM auth_throttles"
    assert asyncio.run(_owner_sql(db, (scopes, {}))) == [("login_email",)]
    assert asyncio.run(_owner_sql(db, ("SELECT id FROM users", {}))) == [(user,)]
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


@pytest.mark.req("RF-SA-06")
def test_la_0036_se_deshace_con_datos_de_la_plataforma(create_database):
    """Las cuentas de cortesía quedan como normales, y su registro no se puede conservar."""
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    tenant, admin = uuid4(), uuid4()
    asyncio.run(
        _owner_sql(
            db,
            (
                "SELECT operator_create_admin(:a, 'a@example.com', 'x', '\\x00', 1)",
                {"a": admin},
            ),
            (
                (
                    "SELECT operator_create_courtesy_account(:t, gen_random_uuid(), "
                    "'c@example.com', 'x')"
                ),
                {"t": tenant},
            ),
            ("SELECT operator_change_account_limit(:t, 5)", {"t": tenant}),
            ("SELECT operator_allow_email(gen_random_uuid(), 'b@example.com')", {}),
            ("SELECT operator_activate_model('modelo-1', '4', '20', '5', '0.2')", {}),
            (
                (
                    "INSERT INTO auth_throttles (scope, email_hash, ip_hash, attempts, updated_at) "
                    "VALUES ('platform_code', 'x', '', ARRAY[now()], now())"
                ),
                {},
            ),
        )
    )

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0035_segundo_factor")))
    kept = asyncio.run(
        _owner_sql(
            db,
            (
                (
                    "SELECT (SELECT kind FROM tenants WHERE id = :t), "
                    "(SELECT claude_model FROM platform_settings), "
                    "(SELECT count(*) FROM platform_audit_events), "
                    "(SELECT count(*) FROM auth_throttles)"
                ),
                {"t": tenant},
            ),
        )
    )
    assert kept == [("standard", "modelo-1", 0, 0)]

    # Al volver, el modelo que estaba en uso entra en la lista permitida.
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    allowed = "SELECT allowed_models -> 'modelo-1' ->> 'allowed' FROM platform_settings"
    assert asyncio.run(_owner_sql(db, (allowed, {}))) == [("true",)]


@pytest.mark.req("RF-CF-04")
@pytest.mark.req("RN-F-02")
def test_la_0038_da_el_permiso_a_seis_triggers_y_al_deshacerla_a_ninguno(create_database):
    db = create_database()
    with_permit = (
        "SELECT proname FROM pg_proc WHERE pronamespace = 'public'::regnamespace "
        "AND prorettype = 'trigger'::regtype AND prosrc LIKE '%account_deletions%'"
    )
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0038_borrado_de_una_cuenta")))

    assert {name for (name,) in asyncio.run(_owner_sql(db, (with_permit, {})))} == {
        "audit_events_append_only",
        "billing_records_append_only",
        "invoice_children_immutable_when_issued",
        "invoices_immutable_when_issued",
        "quote_lines_check_sent",
        "quote_versions_check_change",
    }

    # Con una carpeta pendiente no se deshace: nada recordaría que sigue en el disco.
    pending = "INSERT INTO account_file_purges (tenant_id) VALUES (gen_random_uuid())"
    asyncio.run(_owner_sql(db, (pending, {})))
    with pytest.raises(DBAPIError, match="carpetas de cuentas borradas"):
        asyncio.run(
            run_alembic(db, lambda c: command.downgrade(c, "0037_codigo_al_subir_un_limite"))
        )
    asyncio.run(_owner_sql(db, ("DELETE FROM account_file_purges", {})))
    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0037_codigo_al_subir_un_limite")))
    assert asyncio.run(_owner_sql(db, (with_permit, {}))) == []
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


@pytest.mark.req("RF-CF-04")
def test_la_0039_da_por_enteras_las_demostraciones_que_ya_hay_y_no_se_deshace_a_medias(
    create_database,
):
    db = create_database()
    account, demo = uuid4(), uuid4()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0038_borrado_de_una_cuenta")))
    asyncio.run(
        _owner_sql(
            db, _insert_tenant(account, "standard", None), _insert_tenant(demo, "demo", account)
        )
    )
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    loading = "SELECT count(*) FROM tenants WHERE demo_loading_since IS NOT NULL"
    assert asyncio.run(_owner_sql(db, (loading, {}))) == [(0,)]

    # La versión anterior la daría por entera.
    mark = "UPDATE tenants SET demo_loading_since = now() WHERE id = :id"
    asyncio.run(_owner_sql(db, (mark, {"id": demo})))
    with pytest.raises(DBAPIError, match="a medio cargar"):
        asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0038_borrado_de_una_cuenta")))

    asyncio.run(_owner_sql(db, ("UPDATE tenants SET demo_loading_since = NULL", {})))
    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0038_borrado_de_una_cuenta")))
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


@pytest.mark.req("RF-SA-01")
def test_la_0040_admite_el_contador_del_aviso_y_se_deshace_con_el(create_database):
    db = create_database()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "0039_carga_de_la_demostracion")))
    counter = (
        "INSERT INTO auth_throttles (email_hash, ip_hash, scope, attempts, updated_at) "
        "VALUES ('e', '', :scope, '{}', now())"
    )
    asyncio.run(_owner_sql(db, (counter, {"scope": "platform_code"})))
    with pytest.raises(DBAPIError, match="ck_auth_throttles_scope_known"):
        asyncio.run(_owner_sql(db, (counter, {"scope": "platform_alert"})))

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    asyncio.run(_owner_sql(db, (counter, {"scope": "platform_alert"})))
    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0039_carga_de_la_demostracion")))
    scopes = "SELECT scope FROM auth_throttles"
    assert asyncio.run(_owner_sql(db, (scopes, {}))) == [("platform_code",)]
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


@pytest.mark.req("RF-CM-02")
def test_la_0041_deja_corregir_los_proveedores_que_ya_hay_y_se_deshace_sin_perderlos(
    create_database,
):
    db = create_database()
    account, supplier = uuid4(), uuid4()
    before = "0040_aviso_al_superadministrador"
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, before)))
    insert = (
        "INSERT INTO suppliers (id, tenant_id, name, created_at) "
        "VALUES (:id, :tenant, 'Suministros', now())"
    )
    asyncio.run(
        _owner_sql(
            db,
            _insert_tenant(account, "standard", None),
            (insert, {"id": supplier, "tenant": account}),
        )
    )
    privileges = (
        "SELECT has_column_privilege('kapataz_app', 'suppliers', 'name', 'UPDATE'), "
        "has_column_privilege('kapataz_app', 'suppliers', 'tenant_id', 'UPDATE'), "
        "has_table_privilege('kapataz_app', 'suppliers', 'DELETE')"
    )
    assert asyncio.run(_owner_sql(db, (privileges, {}))) == [(False, False, False)]

    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    assert asyncio.run(_owner_sql(db, (privileges, {}))) == [(True, False, True)]
    versions = "SELECT id, lock_version FROM suppliers"
    assert asyncio.run(_owner_sql(db, (versions, {}))) == [(supplier, 0)]

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, before)))
    assert asyncio.run(_owner_sql(db, (privileges, {}))) == [(False, False, False)]
    assert asyncio.run(_owner_sql(db, ("SELECT id FROM suppliers", {}))) == [(supplier,)]
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


@pytest.mark.req("RN-11")
def test_la_0042_guarda_datos_anteriores_sin_dejar_modificarlos_y_se_deshace(create_database):
    db = create_database()
    account, customer = uuid4(), uuid4()
    before = "0041_gestion_de_proveedores"
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    privileges = "SELECT " + ", ".join(
        f"has_table_privilege('kapataz_app', 'former_party_data', '{privilege}')"
        for privilege in ("SELECT", "INSERT", "DELETE", "UPDATE")
    )
    assert asyncio.run(_owner_sql(db, (privileges, {}))) == [(True, True, True, False)]
    insert_customer = (
        "INSERT INTO customers (id, tenant_id, name, created_at) "
        "VALUES (:id, :tenant, 'Cliente', now())"
    )
    insert_former = (
        "INSERT INTO former_party_data (id, tenant_id, customer_id, kind, value) "
        "VALUES (gen_random_uuid(), :tenant, :id, 'name', 'Nombre Anterior')"
    )
    ids: dict[str, object] = {"id": customer, "tenant": account}
    asyncio.run(
        _owner_sql(
            db,
            _insert_tenant(account, "standard", None),
            (insert_customer, ids),
            (insert_former, ids),
        )
    )

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, before)))
    assert asyncio.run(_owner_sql(db, ("SELECT to_regclass('former_party_data')", {}))) == [(None,)]
    assert asyncio.run(_owner_sql(db, ("SELECT id FROM customers", {}))) == [(customer,)]
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))


@pytest.mark.req("RN-11")
def test_la_0043_suma_los_del_profesional_y_al_deshacerla_solo_se_pierden_esos(create_database):
    db = create_database()
    account, other, customer = uuid4(), uuid4(), uuid4()
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
    insert_professional = (
        "INSERT INTO professional (tenant_id, name, updated_at) VALUES (:tenant, 'Marta', now())"
    )
    insert_customer = (
        "INSERT INTO customers (id, tenant_id, name, created_at) "
        "VALUES (:id, :tenant, 'Cliente', now())"
    )
    insert_former = (
        "INSERT INTO former_party_data (id, tenant_id, customer_id, professional_id, kind, value) "
        "VALUES (gen_random_uuid(), :tenant, :customer, :professional, :kind, :value)"
    )

    def former(kind: str, *, of_customer: bool = False, professional=account):
        owner = {"customer": customer, "professional": None}
        if not of_customer:
            owner = {"customer": None, "professional": professional}
        return insert_former, {"tenant": account, "kind": kind, "value": "anterior", **owner}

    asyncio.run(
        _owner_sql(
            db,
            _insert_tenant(account, "standard", None),
            _insert_tenant(other, "standard", None),
            (insert_professional, {"tenant": account}),
            (insert_professional, {"tenant": other}),
            (insert_customer, {"id": customer, "tenant": account}),
            former("name", of_customer=True),
            former("iban"),
        )
    )
    for wrong, constraint in (
        (former("iban", of_customer=True), "kind"),
        (former("name", professional=other), "professional"),
    ):
        with pytest.raises(DBAPIError, match=f"ck_former_party_data_{constraint}"):
            asyncio.run(_owner_sql(db, wrong))

    asyncio.run(run_alembic(db, lambda c: command.downgrade(c, "0042_datos_anteriores")))
    left = "SELECT customer_id, kind FROM former_party_data"
    assert asyncio.run(_owner_sql(db, (left, {}))) == [(customer, "name")]
    asyncio.run(run_alembic(db, lambda c: command.upgrade(c, "head")))
