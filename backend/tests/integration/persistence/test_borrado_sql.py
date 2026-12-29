"""Borrado de los datos de una cuenta y de los documentos descartados (migración 0038, ADR-039).

Contra PostgreSQL y casi todo con SQL directo: lo que se prueba es que la base
de datos se defiende sola. ``delete_account_data`` se llama con el rol de la
app, que es quien la usa; lo que queda se mira con el propietario, que ve las
filas de todas las cuentas.
"""

import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kapataz.application.ai_usage.metering import PENDING_TTL
from kapataz.application.ports.file_storage import FileKey, FileNamespace
from kapataz.application.use_cases.demo_space import DemoContent
from kapataz.application.use_cases.empty_demo_space import EmptyDemoSpace
from kapataz.application.use_cases.load_demo_space import LoadDemoSpace
from kapataz.application.use_cases.purge_account_files import PurgeAccountFiles
from kapataz.domain.accounts.errors import DemoSpaceBeingEmptiedError, DemoSpaceUnavailableError
from kapataz.domain.accounts.model import (
    AccountSpace,
    AuthenticatedUser,
    Session,
    SessionId,
    TenantId,
    UserId,
    demo_tenant_id,
)
from kapataz.domain.billing.ids import InvoiceId
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.domain.documents.source_document import FailureReason, OtherDocumentKind, TextSource
from kapataz.domain.settings.professional import Professional
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.infrastructure.clock import FrozenClock, SystemClock
from kapataz.infrastructure.persistence.account_repository import SqlAccountRepository
from kapataz.infrastructure.persistence.document_repository import SqlSourceDocumentRepository
from kapataz.infrastructure.persistence.sql_errors import sqlstate_of
from tests.ai_usage_support import CountingLlm, classification_request, meter
from tests.billing_support import SEED_AT, add_account_user, create_account, issuable_drafts
from tests.demo_support import add_demo_space
from tests.documents_support import add_document, new_document
from tests.fakes.file_storage import MemoryFileStorage
from tests.integration.conftest import APP_ROLE, OPERATOR_ROLE, OWNER_ROLE, VOICE_ROLE
from tests.integration.persistence.conftest import issue_use_case, run_sql
from tests.integration.persistence.every_table import SeededAccount, seed_every_table
from tests.integration.persistence.sql_support import attempt, run_transaction

DELETE = "SELECT public.delete_account_data(:tenant)"
NOT_DELETABLE = "KZD01"
INSUFFICIENT_PRIVILEGE = "42501"

# Tablas sin ``tenant_id``, y qué pasa con ellas al borrar una demostración. Si aparece otra,
# hay que decidir aquí si guarda algo de la cuenta (T-78).
WITHOUT_TENANT = {
    "alembic_version": "infraestructura",
    # La propia cuenta: se borra por su id.
    "tenants": "se borra",
    # Del usuario, que es de la cuenta padre: siguen.
    "sessions": "del usuario",
    "password_resets": "del usuario",
    "login_challenges": "del usuario",
    "email_verifications": "del usuario",
    "auth_throttles": "del usuario",
    # De la plataforma, sin datos de cuentas.
    "platform_settings": "de la plataforma",
    "platform_admins": "de la plataforma",
    "platform_sessions": "de la plataforma",
    "platform_allowed_emails": "de la plataforma",
    "platform_audit_events": "de la plataforma",
}
# La que recuerda que falta borrar la carpeta: tiene que quedar.
PENDING_FOLDER = "account_file_purges"


def _tables_with_tenant(database) -> list[str]:
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT c.relname, EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid "
        "AND a.attname = 'tenant_id' AND NOT a.attisdropped) FROM pg_class c "
        "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') "
        "ORDER BY c.relname",
    )
    assert {name for name, has_tenant in rows if not has_tenant} == set(WITHOUT_TENANT)
    return [name for name, has_tenant in rows if has_tenant]


def _rows(database, tenant: UUID) -> dict[str, int]:
    """Filas de la cuenta en cada tabla que las tenga, la suya y la cola incluidas."""
    counts = {
        table: run_sql(
            database,
            OWNER_ROLE,
            f"SELECT count(*) FROM public.{table} WHERE tenant_id = :tenant",
            {"tenant": tenant},
        )[0][0]
        for table in _tables_with_tenant(database)
    }
    [(counts["tenants"],)] = run_sql(
        database, OWNER_ROLE, "SELECT count(*) FROM public.tenants WHERE id = :t", {"t": tenant}
    )
    [(counts["cola"],)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM procrastinate.procrastinate_jobs WHERE args::text LIKE :t",
        {"t": f"%{tenant}%"},
    )
    return {table: count for table, count in counts.items() if count}


def _full_demo(factory, database, account: TenantId) -> SeededAccount:
    """Una fila en cada tabla, con lo más protegido: rectificativa emitida y presupuesto enviado."""
    demo = seed_every_table(factory, database, demo_of=account)
    asyncio.run(
        issue_use_case(factory).execute(demo.tenant_id, InvoiceId(demo.corrective_invoice_id))
    )
    run_sql(
        database,
        OWNER_ROLE,
        "UPDATE quote_versions SET sent_at = now(), valid_until = current_date + 30 WHERE id = :id",
        {"id": demo.quote_version_id},
    )
    return demo


def _empty(database, account: UUID, demo: UUID) -> None:
    run_transaction(database, APP_ROLE, [(DELETE, {"tenant": demo})], tenant_id=account)


@pytest.mark.req("RF-CF-04")
@pytest.mark.req("RN-F-02")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_no_queda_ni_una_fila_de_la_demostracion_y_las_demas_cuentas_no_cambian(
    app_factory, database
):
    mine = seed_every_table(app_factory, database)
    other = seed_every_table(app_factory, database)
    other_demo = _full_demo(app_factory, database, other.tenant_id)
    demo = _full_demo(app_factory, database, mine.tenant_id)
    before = {account: _rows(database, account.tenant_id) for account in (mine, other, other_demo)}
    # Todas las tablas con cuenta tienen algo que borrar, menos las propias del borrado y la de
    # los usuarios, que son de la cuenta padre.
    empty = {"account_deletions", PENDING_FOLDER, "users"}
    assert set(_rows(database, demo.tenant_id)) >= {*_tables_with_tenant(database)} - empty

    _empty(database, mine.tenant_id, demo.tenant_id)

    assert _rows(database, demo.tenant_id) == {PENDING_FOLDER: 1}
    assert run_sql(database, OWNER_ROLE, "SELECT count(*) FROM account_deletions") == [(0,)]
    for account in (other, other_demo):
        assert _rows(database, account.tenant_id) == before[account]
    # La cuenta solo gana el consumo de su demostración (ADR-028, S9-03).
    after = _rows(database, mine.tenant_id)
    gained = {t: after[t] - before[mine].get(t, 0) for t in after}
    assert {table for table, count in gained.items() if count} == {"ai_usage", "transcriptions"}


@pytest.mark.req("RF-CF-04")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize("role", [APP_ROLE, OWNER_ROLE])
def test_solo_se_borra_la_demostracion_de_la_cuenta_fijada_y_el_error_no_dice_por_que(
    app_factory, database, role
):
    mine, other = (asyncio.run(create_account(app_factory)) for _ in range(2))
    my_demo = asyncio.run(add_demo_space(app_factory, mine))
    other_demo = asyncio.run(add_demo_space(app_factory, other))

    rejections = [
        attempt(database, role, [(DELETE, {"tenant": target})], tenant_id=fixed)
        for fixed, target in (
            (mine, mine),
            (mine, other),
            (mine, other_demo),
            (mine, uuid4()),
            (my_demo, my_demo),
            (None, my_demo),
        )
    ]

    assert {r and r.sqlstate for r in rejections} == {NOT_DELETABLE}
    assert len({r.message.splitlines()[0] for r in rejections if r}) == 1
    assert attempt(database, role, [(DELETE, {"tenant": my_demo})], tenant_id=mine) is None


@pytest.mark.req("RNF-13")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize("role", [VOICE_ROLE, OPERATOR_ROLE])
def test_los_demas_roles_no_pueden_llamarla(database, role):
    rejection = attempt(database, role, [(DELETE, {"tenant": uuid4()})])

    assert rejection is not None
    assert rejection.sqlstate == INSUFFICIENT_PRIVILEGE


# Lo protegido, y el código con el que lo defiende cada trigger.
PROTECTED = [
    ("invoices", "KZF02", "status = 'issued'"),
    ("invoice_lines", "KZF02", "true"),
    ("invoice_corrections", "KZF02", "true"),
    ("billing_records", "KZF07", "true"),
    ("quote_versions", "KZQ02", "sent_at IS NOT NULL"),
    ("quote_lines", "KZQ02", "true"),
    ("audit_events", "KZA01", "true"),
]


@pytest.mark.req("RN-F-02")
@pytest.mark.req("RN-F-07")
@pytest.mark.req("RF-CF-04")
def test_fuera_de_la_funcion_nadie_borra_lo_protegido_de_una_demostracion(app_factory, database):
    account = asyncio.run(create_account(app_factory))
    demo = _full_demo(app_factory, database, account)
    other = asyncio.run(create_account(app_factory))
    params = {"demo": demo.tenant_id, "other": other}
    # Un permiso de otra transacción y uno de esta, pero de otra cuenta: ninguno vale.
    permits = {
        "sin permiso": "SELECT 1",
        "de otra transacción": (
            "INSERT INTO account_deletions (tenant_id, xact_id) "
            "VALUES (:demo, (pg_current_xact_id()::text::bigint - 1)::text::xid8)"
        ),
        "de otra cuenta": (
            "INSERT INTO account_deletions (tenant_id, xact_id) "
            "VALUES (:other, pg_current_xact_id())"
        ),
    }
    for name, permit in permits.items():
        for table, sqlstate, where in PROTECTED:
            delete = f"DELETE FROM {table} WHERE tenant_id = :demo AND {where}"
            rejection = attempt(database, OWNER_ROLE, [(permit, params), (delete, params)])
            assert rejection is not None, (name, table)
            assert rejection.sqlstate == sqlstate, (name, table, rejection)


@pytest.mark.req("RN-F-02")
@pytest.mark.req("RF-CF-04")
def test_el_permiso_no_deja_modificar_ni_vaciar_tablas_ni_sirve_despues(app_factory, database):
    account = asyncio.run(create_account(app_factory))
    demo = _full_demo(app_factory, database, account)
    params = {"demo": demo.tenant_id}
    permit = (
        "INSERT INTO account_deletions (tenant_id, xact_id) VALUES (:demo, pg_current_xact_id())"
    )
    update = "UPDATE invoices SET description = 'Otra' WHERE tenant_id = :demo"
    changed = attempt(database, OWNER_ROLE, [(permit, params), (update, params)])
    truncated = attempt(
        database, OWNER_ROLE, [(permit, params), ("TRUNCATE billing_records CASCADE", {})]
    )
    assert changed is not None
    assert truncated is not None
    assert (changed.sqlstate, truncated.sqlstate) == ("KZF02", "KZF00")

    # La demostración se vacía y se vuelve a cargar, con el mismo id: sus emitidas están
    # protegidas otra vez, también en la transacción que la vacía.
    _empty(database, account, demo.tenant_id)
    run_sql(database, OWNER_ROLE, "DELETE FROM account_file_purges WHERE tenant_id = :demo", params)
    again = _full_demo(app_factory, database, account)
    assert again.tenant_id == demo.tenant_id
    for role, fixed in ((APP_ROLE, demo.tenant_id), (OWNER_ROLE, None)):
        rejection = attempt(
            database,
            role,
            [("DELETE FROM invoices WHERE tenant_id = :demo AND status = 'issued'", params)],
            tenant_id=fixed,
        )
        assert rejection is not None
        assert rejection.sqlstate == "KZF02"
    # Tras llamar a la función, en la misma transacción, ya no hay permiso.
    [(left,)] = _in_one_transaction(
        database, account, demo.tenant_id, "SELECT count(*) FROM account_deletions"
    )
    assert left == 0


def _in_one_transaction(database, account: UUID, demo: UUID, query: str):
    async def run():
        engine = database.engine(APP_ROLE)
        try:
            async with engine.connect() as conn:
                transaction = await conn.begin()
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(account)}
                )
                await conn.execute(text(DELETE), {"tenant": demo})
                rows = (await conn.execute(text(query))).all()
                await transaction.rollback()
                return rows
        finally:
            await engine.dispose()

    return asyncio.run(run())


@pytest.mark.req("RNF-13")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO account_deletions (tenant_id, xact_id) VALUES (:id, pg_current_xact_id())",
        "UPDATE account_deletions SET xact_id = pg_current_xact_id()",
        "DELETE FROM account_deletions",
        "INSERT INTO account_file_purges (tenant_id) VALUES (:id)",
        "UPDATE account_file_purges SET tenant_id = :id",
        "DELETE FROM tenants WHERE id = :id",
    ],
)
def test_la_app_no_se_da_permiso_ni_manda_borrar_una_carpeta(database, statement):
    params = {"id": uuid4()} if ":id" in statement else {}
    rejection = attempt(database, APP_ROLE, [(statement, params)])

    assert rejection is not None
    assert rejection.sqlstate == INSUFFICIENT_PRIVILEGE


@pytest.mark.req("RNF-04")
@pytest.mark.req("RF-CF-04")
def test_vaciarla_no_devuelve_el_consumo_del_mes_ni_el_del_dia(app_factory, database):
    account = asyncio.run(create_account(app_factory))
    user = asyncio.run(add_account_user(app_factory, account))
    demo = asyncio.run(add_demo_space(app_factory, account))
    now = SystemClock().now()
    usage = (
        "INSERT INTO ai_usage (id, tenant_id, route, status, reserved_tokens, input_tokens, "
        "output_tokens, started_at, finished_at) "
        "VALUES (:id, :demo, 'chat', :status, 900, :input, :output, :at, :finished)"
    )
    done, running, abandoned = uuid4(), uuid4(), uuid4()
    pending = {"demo": demo, "status": "pending", "input": 0, "output": 0, "finished": None}
    dictation = (
        "INSERT INTO transcriptions (id, tenant_id, user_id, status, duration_ms, text, "
        "created_at, finished_at) VALUES (:id, :demo, :user, :status, 3000, :text, now(), :end)"
    )
    heard, queued = uuid4(), uuid4()
    spoken = {"demo": demo, "user": user}
    run_transaction(
        database,
        OWNER_ROLE,
        [
            (
                usage,
                {
                    **pending,
                    "id": done,
                    "status": "completed",
                    "input": 100,
                    "output": 20,
                    "at": now,
                    "finished": now,
                },
            ),
            (usage, {**pending, "id": running, "at": now - PENDING_TTL + timedelta(minutes=1)}),
            (usage, {**pending, "id": abandoned, "at": now - PENDING_TTL - timedelta(minutes=1)}),
            (
                dictation,
                {
                    **spoken,
                    "id": heard,
                    "status": "done",
                    "text": "Hola",
                    "end": now + timedelta(hours=1),
                },
            ),
            (dictation, {**spoken, "id": queued, "status": "queued", "text": None, "end": None}),
        ],
    )

    _empty(database, account, demo)

    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT id, status, input_tokens, output_tokens, finished_at IS NOT NULL FROM ai_usage "
        "WHERE tenant_id = :account",
        {"account": account},
    )
    # La que estaba en curso cuenta lo que reservó: nadie podrá cerrarla ya.
    assert {tuple(row) for row in rows} == {
        (done, "completed", 100, 20, True),
        (running, "failed", 900, 0, True),
        (abandoned, "failed", 0, 0, True),
    }
    dictated = run_sql(
        database,
        OWNER_ROLE,
        "SELECT id, status, duration_ms, text FROM transcriptions WHERE tenant_id = :account",
        {"account": account},
    )
    assert {tuple(row) for row in dictated} == {
        (heard, "done", 3000, None),
        (queued, "cancelled", 3000, None),
    }


@pytest.mark.req("RF-CF-04")
@pytest.mark.req("RNF-01")
def test_la_tarea_de_transcribir_se_queda_porque_es_la_que_borra_el_audio(app_factory, database):
    account = asyncio.run(create_account(app_factory))
    demo = asyncio.run(add_demo_space(app_factory, account))

    async def enqueue() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(demo)
            await uow.transcription_queue.enqueue(demo, TranscriptionId(uuid4()))
            await uow.ingestion_queue.enqueue(demo, SourceDocumentId(uuid4()))
            await uow.commit()

    asyncio.run(enqueue())
    _empty(database, account, demo)

    left = run_sql(
        database,
        OWNER_ROLE,
        "SELECT task_name FROM procrastinate.procrastinate_jobs WHERE args::text LIKE :t",
        {"t": f"%{demo}%"},
    )
    assert left == [("kapataz.transcribe",)]


@pytest.mark.req("RNF-14")
@pytest.mark.req("RF-CF-04")
def test_vaciarla_espera_a_quien_esta_sumando_el_dictado_del_dia(app_factory, database):
    """El tope de voz suma la cuenta y después la demostración: el traspaso no cae en medio."""
    account = asyncio.run(create_account(app_factory))
    demo = asyncio.run(add_demo_space(app_factory, account))

    async def try_to_empty_while_counting() -> str | None:
        engine = database.engine(APP_ROLE)
        try:
            async with app_factory() as counting, engine.connect() as emptying:
                await counting.set_tenant(account)
                await counting.transcriptions.lock_daily_quota(account)
                await emptying.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(account)}
                )
                await emptying.execute(text("SET LOCAL lock_timeout = '200ms'"))
                with pytest.raises(DBAPIError) as blocked:
                    await emptying.execute(text(DELETE), {"tenant": demo})
                return sqlstate_of(blocked.value)
        finally:
            await engine.dispose()

    assert asyncio.run(try_to_empty_while_counting()) == "55P03"
    _empty(database, account, demo)


@pytest.mark.req("RF-IN-07")
def test_subir_un_pdf_que_se_borra_en_ese_momento_lo_da_de_alta(app_factory, database, monkeypatch):
    account = asyncio.run(create_account(app_factory))
    old = asyncio.run(add_document(app_factory, new_document(account, content=b"%PDF-1.7 mismo")))
    find = SqlSourceDocumentRepository.find_by_hash

    async def deleted_meanwhile(self, content_hash):
        async with database.engine(OWNER_ROLE).begin() as other:
            await other.execute(text("DELETE FROM source_documents WHERE id = :id"), {"id": old.id})
        return await find(self, content_hash)

    monkeypatch.setattr(SqlSourceDocumentRepository, "find_by_hash", deleted_meanwhile)
    new = asyncio.run(add_document(app_factory, new_document(account, content=b"%PDF-1.7 mismo")))

    rows = run_sql(
        database, OWNER_ROLE, "SELECT id FROM source_documents WHERE tenant_id = :t", {"t": account}
    )
    assert rows == [(new.id,)]


# ------------------------------------------------------- con los casos de uso


def _user_in_demo(factory, account: TenantId) -> tuple[AuthenticatedUser, str]:
    """Un usuario de la cuenta con la sesión dentro de la demostración, y su token."""
    token = uuid4().hex * 2

    async def create() -> AuthenticatedUser:
        user_id: UserId = await add_account_user(factory, account)
        session = Session(
            id=SessionId(uuid4()),
            user_id=user_id,
            created_at=SEED_AT,
            last_seen_at=SEED_AT,
            expires_at=SEED_AT + timedelta(days=14),
            revoked_at=None,
        )
        async with factory() as uow:
            await uow.accounts.add_session(session, token)
            await uow.accounts.set_session_space(session.id, AccountSpace.DEMO)
            await uow.commit()
        return AuthenticatedUser(
            user_id=user_id,
            tenant_id=demo_tenant_id(account),
            email="ana@example.com",
            session_id=session.id,
            demo_of=account,
        )

    return asyncio.run(create()), token


def _content(demo: TenantId) -> DemoContent:
    professional = Professional(
        tenant_id=demo, name="Reformas Ejemplo", tax_id=None, address=None, updated_at=SEED_AT
    )
    return DemoContent(professional=professional, customers=(), catalog=(), quotes=())


@pytest.mark.req("RF-CF-04")
def test_vaciar_saca_a_las_sesiones_y_no_se_recarga_hasta_borrar_la_carpeta(app_factory, database):
    account = asyncio.run(create_account(app_factory))
    demo = asyncio.run(add_demo_space(app_factory, account))
    user, token = _user_in_demo(app_factory, account)
    stranger = asyncio.run(create_account(app_factory))
    _, other_token = _user_in_demo(app_factory, stranger)
    storage = MemoryFileStorage()
    key = FileKey(demo, FileNamespace.SOURCE_DOCUMENTS, uuid4())
    own = FileKey(account, FileNamespace.SOURCE_DOCUMENTS, uuid4())
    storage.files = {key: b"demo", own: b"mio"}
    storage.fail_on_delete = True
    purge = PurgeAccountFiles(app_factory, storage)
    load = LoadDemoSpace(app_factory, FrozenClock(SEED_AT))
    own_session = AuthenticatedUser(user.user_id, account, user.email, user.session_id)

    asyncio.run(EmptyDemoSpace(app_factory, purge).execute(user))

    async def space_of(session_token: str) -> AccountSpace:
        async with app_factory() as uow:
            found = await uow.accounts.get_session_with_user(session_token)
            assert found is not None
            return found[0].space

    assert asyncio.run(space_of(token)) is AccountSpace.OWN
    assert asyncio.run(space_of(other_token)) is AccountSpace.DEMO
    # Con la carpeta pendiente, cargarla otra vez no deja ni la fila del espacio.
    with pytest.raises(DemoSpaceBeingEmptiedError):
        asyncio.run(load.execute(own_session, _content))
    assert _rows(database, demo) == {PENDING_FOLDER: 1}
    assert asyncio.run(purge.purge(TenantId(uuid4()))) is False

    storage.fail_on_delete = False
    # Puede haber carpetas pendientes de otras pruebas: también salen.
    assert asyncio.run(purge.execute()).failed == 0
    assert storage.files == {own: b"mio"}
    assert asyncio.run(load.execute(own_session, _content)).demo_tenant_id == demo
    assert _rows(database, demo) == {"tenants": 1, "professional": 1}


@pytest.mark.req("RF-CF-04")
def test_dos_vaciados_a_la_vez_el_segundo_no_encuentra_nada(app_factory, database):
    account = asyncio.run(create_account(app_factory))
    asyncio.run(add_demo_space(app_factory, account))
    user, _ = _user_in_demo(app_factory, account)
    empty = EmptyDemoSpace(app_factory, PurgeAccountFiles(app_factory, MemoryFileStorage()))

    async def both() -> list[BaseException | None]:
        return list(
            await asyncio.gather(empty.execute(user), empty.execute(user), return_exceptions=True)
        )

    results = asyncio.run(both())

    assert [
        r for r in results if r is not None and not isinstance(r, DemoSpaceUnavailableError)
    ] == []
    assert results.count(None) == 1
    assert _rows(database, demo_tenant_id(account)) == {}


@pytest.mark.req("RF-CF-04")
def test_vaciar_mientras_se_lee_un_documento_se_repite_y_acaba(app_factory, database, monkeypatch):
    """El worker tiene el documento y va a añadirle filas; el vaciado tiene ya la cuenta."""
    account = asyncio.run(create_account(app_factory))
    demo = asyncio.run(add_demo_space(app_factory, account))
    document = asyncio.run(add_document(app_factory, new_document(demo)))
    user, _ = _user_in_demo(app_factory, account)
    empty = EmptyDemoSpace(app_factory, PurgeAccountFiles(app_factory, MemoryFileStorage()))
    waiting = text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
        "AND wait_event_type = 'Lock' AND query LIKE '%delete_account_data%'"
    )

    delete, attempts = SqlAccountRepository.delete_account_data, []

    async def counted(self: SqlAccountRepository, tenant_id: TenantId) -> None:
        attempts.append(tenant_id)
        await delete(self, tenant_id)

    monkeypatch.setattr(SqlAccountRepository, "delete_account_data", counted)

    async def clash() -> None:
        # Los dos con el rol de la app: con otro, PostgreSQL oculta la consulta que espera.
        engine, observer = database.engine(APP_ROLE), database.engine(APP_ROLE)
        try:
            async with engine.connect() as worker, observer.connect() as watch:
                await worker.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(demo)}
                )
                await worker.execute(
                    text("SELECT 1 FROM source_documents WHERE id = :id FOR UPDATE"),
                    {"id": document.id},
                )
                async with asyncio.timeout(30), asyncio.TaskGroup() as tasks:
                    tasks.create_task(empty.execute(user))
                    while not (await watch.execute(waiting)).scalar():
                        await watch.rollback()
                    # Ahora sí: cada una espera a la otra, y PostgreSQL corta el vaciado, que
                    # es quien lleva más tiempo esperando.
                    await worker.execute(
                        text(
                            "INSERT INTO customers (id, tenant_id, name, created_at) "
                            "VALUES (gen_random_uuid(), :t, 'Cliente Inventado', now())"
                        ),
                        {"t": demo},
                    )
                    await worker.commit()
        finally:
            await engine.dispose()
            await observer.dispose()

    asyncio.run(clash())

    assert attempts == [demo, demo]
    assert _rows(database, demo) == {}


# ------------------------------------------------------- documentos descartados (S4-11)


@pytest.mark.req("RF-IN-02")
@pytest.mark.req("RN-08")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_la_app_solo_borra_documentos_descartados_o_fallidos_y_de_su_cuenta(app_factory, database):
    account = seed_every_table(app_factory, database)

    async def add(change):
        document = await add_document(app_factory, new_document(account.tenant_id))
        changed = change(document)
        if changed is not document:
            async with app_factory() as uow:
                await uow.set_tenant(account.tenant_id)
                await uow.documents.save(changed)
                await uow.commit()
        return changed.id

    waiting = asyncio.run(add(lambda d: d))
    failed = asyncio.run(add(lambda d: d.fail(FailureReason.ENCRYPTED)))
    # Se leyó con la IA antes de fallar: lo gastado sigue contando, ya sin documento.
    metered = meter(app_factory).bind(CountingLlm(), account.tenant_id, document_id=failed)
    asyncio.run(metered.generate(classification_request()))
    usage = "SELECT count(*), count(source_document_id) FROM ai_usage WHERE tenant_id = :t"
    [(entries, linked)] = run_sql(database, OWNER_ROLE, usage, {"t": account.tenant_id})
    discarded = asyncio.run(
        add(
            lambda d: d.mark_read(TextSource.PDF_TEXT).discard_as_other(
                OtherDocumentKind.COMMUNITY_LETTER
            )
        )
    )
    [(total,)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM source_documents WHERE tenant_id = :t",
        {"t": account.tenant_id},
    )
    delete_all = "DELETE FROM source_documents RETURNING id"

    # Desde otra cuenta, y sin ninguna fijada, no se borra nada.
    assert run_sql(database, APP_ROLE, delete_all, tenant_id=uuid4()) == []
    assert run_sql(database, APP_ROLE, delete_all) == []
    # Ni con un DELETE sin condiciones se borra uno aprobado o en la cola.
    deleted = run_sql(database, APP_ROLE, delete_all, tenant_id=account.tenant_id)
    assert {row[0] for row in deleted} == {failed, discarded}
    after = run_sql(database, OWNER_ROLE, usage, {"t": account.tenant_id})
    assert after == [(entries, linked - 1)]

    async def delete_waiting() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(account.tenant_id)
            await uow.documents.delete(waiting)

    with pytest.raises(LookupError):
        asyncio.run(delete_waiting())
    assert run_sql(
        database,
        OWNER_ROLE,
        "SELECT count(*) FROM source_documents WHERE tenant_id = :t",
        {"t": account.tenant_id},
    ) == [(total - 2,)]


@pytest.mark.req("RN-F-02")
def test_una_emitida_de_una_cuenta_normal_sigue_sin_poder_borrarse(app_factory, database):
    tenant, [draft] = asyncio.run(issuable_drafts(app_factory, 1))
    asyncio.run(issue_use_case(app_factory).execute(tenant, draft))

    rejection = attempt(
        database, OWNER_ROLE, [("DELETE FROM invoices WHERE tenant_id = :t", {"t": tenant})]
    )

    assert rejection is not None
    assert rejection.sqlstate == "KZF02"
