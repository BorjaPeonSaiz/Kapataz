"""Flujo completo de la API contra PostgreSQL real, con el rol de la app."""

import asyncio
import hashlib
import io
import json
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from kapataz import admin_cli
from kapataz.api.cookies import SESSION_COOKIE
from kapataz.application.use_cases.admin.create_courtesy_account import CreateCourtesyAccount
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.admin.remove_second_factor import RemoveSecondFactor
from kapataz.application.use_cases.admin.verify_billing_chain import VerifyBillingChain
from kapataz.application.use_cases.password_change import replace_password
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.bootstrap import AdminContainer
from kapataz.domain.accounts.ai_notice import AI_NOTICE_VERSION, AiNoticeAcceptance
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import UserId
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.persistence.database import SqlDatabaseProbe
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.assistant_support import INSERT_CONVERSATION
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.sql_support import run_transaction
from tests.pending_action_support import RecordingExecutor, executors_with, proposal, store
from tests.support import STRONG_PASSWORD, fast_hasher, harness, make_settings, parse_sse


def _app_harness(database, **kwargs):
    engine = database.engine(APP_ROLE)
    return harness(
        uow_factory=SqlAlchemyUnitOfWorkFactory(engine),
        database_probe=SqlDatabaseProbe(engine),
        **kwargs,
    )


@pytest.mark.infra(
    "/api/health es infraestructura de despliegue; no mide la disponibilidad de RNF-03"
)
def test_health_con_base_de_datos_real(database):
    with _app_harness(database) as h:
        response = h.client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["checks"]["database"] == "ok"


@pytest.mark.req("RF-AC-01")
@pytest.mark.req("RF-CO-01")
def test_registro_verificacion_login_chat_y_logout(database):
    email = "integracion-flujo@example.com"
    with _app_harness(database) as h:
        h.register_and_verify(email)
        assert h.log_in(email).status_code == 204
        session_token = h.client.cookies.get(SESSION_COOKIE)

        me = h.client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == email

        chat = h.post("/api/chat", {"message": "hola"})
        assert [name for name, _ in parse_sse(chat.text)][-1] == "done"

        assert h.post("/api/auth/logout").status_code == 204
        h.client.cookies.set(SESSION_COOKIE, session_token)
        assert h.client.get("/api/auth/me").status_code == 401


@pytest.mark.req("RNF-01")
def test_el_aviso_de_ia_se_guarda_con_la_primera_fecha(database):
    email = "integracion-aviso@example.com"
    with _app_harness(database) as h:
        h.register_and_verify(email)
        h.log_in(email, ai_notice=False)
        blocked = h.post("/api/chat", {"message": "hola"})
        first = h.put("/api/auth/ai-notice", {"version": AI_NOTICE_VERSION}).json()["ai_notice"]
        user_id = UserId(UUID(h.client.get("/api/auth/me").json()["user_id"]))

        async def accept_later() -> None:
            async with h.uow_factory() as uow:
                later = AiNoticeAcceptance(AI_NOTICE_VERSION, h.clock.now() + timedelta(hours=1))
                await uow.accounts.accept_ai_notice(user_id, later)
                await uow.commit()

        h.client.portal.call(accept_later)
        after = h.client.get("/api/auth/me").json()["ai_notice"]
        chat = h.post("/api/chat", {"message": "hola"})

    assert (blocked.status_code, blocked.json()["type"]) == (
        403,
        "/problemas/aviso-de-ia-pendiente",
    )
    assert first["pending"] is False
    assert after == first
    assert chat.status_code == 200


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_email_repetido_no_crea_otra_cuenta(database):
    email = "integracion-repetido@example.com"
    with _app_harness(database) as h:
        h.register_and_verify(email)
        response = h.post(
            "/api/auth/register", {"email": email.upper(), "password": STRONG_PASSWORD}
        )
    assert response.status_code == 202

    async def count():
        engine = database.engine(APP_ROLE)
        async with engine.connect() as conn:
            value = await conn.scalar(
                text("SELECT count(*) FROM users WHERE email = :e"), {"e": email}
            )
        await engine.dispose()
        return value

    assert asyncio.run(count()) == 1


@pytest.mark.req("RF-AC-01")
@pytest.mark.owasp("A07")
def test_secuestro_previo_y_cambio_de_contrasena_con_postgres(database):
    """F-02 y revocación: verificar aplica la contraseña del enlace; cambiarla cierra sesiones."""
    email = "integracion-f02@example.com"
    first_password = "contrasena-que-puso-otra-persona"
    new_password = "otra-contrasena-bastante-larga"

    async def change_password() -> None:
        engine = database.engine(APP_ROLE)
        async with SqlAlchemyUnitOfWorkFactory(engine)() as uow:
            user = await uow.accounts.get_user_by_email(EmailAddress.parse(email))
            assert user is not None
            new_hash = await fast_hasher().hash(new_password)
            await replace_password(uow, user.id, new_hash, now=SystemClock().now())
            await uow.commit()
        await engine.dispose()

    with _app_harness(database) as h:
        h.post("/api/auth/register", {"email": email, "password": first_password})
        first_link = h.last_verification_token()
        h.post("/api/auth/register", {"email": email, "password": STRONG_PASSWORD})
        own_link = h.last_verification_token()

        assert h.verify_email(own_link).status_code == 204
        assert h.log_in(email, first_password).status_code == 401
        assert h.verify_email(first_link, first_password).status_code == 400
        assert h.log_in(email).status_code == 204
        assert h.client.get("/api/auth/me").status_code == 200

        asyncio.run(change_password())
        assert h.client.get("/api/auth/me").status_code == 401
        assert h.log_in(email).status_code == 401
        assert h.log_in(email, new_password).status_code == 204

    async def stored_links() -> list[tuple[bool, bool]]:
        engine = database.engine(OWNER_ROLE)
        async with engine.connect() as conn:
            rows = await conn.execute(
                text(
                    "SELECT v.used_at IS NOT NULL, v.password_hash IS NULL "
                    "FROM email_verifications v WHERE v.email = :e"
                ),
                {"e": email},
            )
            values = [tuple(row) for row in rows]
        await engine.dispose()
        return values

    # Ningún enlace queda pendiente ni guarda una copia del hash.
    assert asyncio.run(stored_links()) == [(True, True), (True, True)]


@pytest.mark.req("RF-AC-01")
def test_la_base_de_datos_solo_guarda_el_hash_del_token(database):
    email = "integracion-hash@example.com"
    with _app_harness(database) as h:
        h.register_and_verify(email)
        h.log_in(email)
        token = h.client.cookies.get(SESSION_COOKIE)

    async def stored():
        engine = database.engine(OWNER_ROLE)
        async with engine.connect() as conn:
            rows = await conn.execute(
                text(
                    "SELECT s.token_hash FROM sessions s JOIN users u ON u.id = s.user_id "
                    "WHERE u.email = :e"
                ),
                {"e": email},
            )
            values = [row[0] for row in rows]
        await engine.dispose()
        return values

    hashes = asyncio.run(stored())
    assert hashes == [hashlib.sha256(token.encode()).hexdigest()]
    assert token not in json.dumps(hashes)


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_la_cuenta_creada_solo_es_visible_con_su_cuenta_fijada(database):
    with _app_harness(database) as h:
        h.register_and_verify("integracion-rls@example.com")
        h.log_in("integracion-rls@example.com")
        tenant_id = UUID(h.client.get("/api/auth/me").json()["tenant_id"])

    async def visible(fixed):
        engine = database.engine(APP_ROLE)
        async with engine.begin() as conn:
            if fixed is not None:
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(fixed)}
                )
            rows = await conn.execute(text("SELECT id FROM tenants"))
            ids = {row[0] for row in rows}
        await engine.dispose()
        return ids

    assert asyncio.run(visible(None)) == set()
    assert asyncio.run(visible(tenant_id)) == {tenant_id}


@pytest.mark.req("RN-13")
@pytest.mark.req("RF-SA-04")
def test_cli_crea_cuenta_de_cortesia_en_postgresql(database, monkeypatch, capsys):
    settings = make_settings(registration_open=False)

    def container_for_tests(_settings):
        engine = database.engine(APP_ROLE)
        use_case = CreateCourtesyAccount(
            SqlAlchemyUnitOfWorkFactory(engine), fast_hasher(), SystemClock()
        )
        factory = SqlAlchemyUnitOfWorkFactory(engine)
        reindex = ReindexAccount(factory, IndexHistoricalDocument(factory, None))
        return AdminContainer(
            create_courtesy_account=use_case,
            reindex_account=reindex,
            verify_billing_chain=VerifyBillingChain(factory, SystemClock()),
            remove_second_factor=RemoveSecondFactor(factory),
            engine=engine,
        )

    monkeypatch.setattr(admin_cli, "build_admin_container", container_for_tests)
    monkeypatch.setattr(admin_cli, "Settings", lambda: settings)
    monkeypatch.setattr(admin_cli, "configure_logging", lambda: None)
    monkeypatch.setattr("sys.stdin", io.StringIO(STRONG_PASSWORD + "\n"))

    assert admin_cli.main(["create-user", "--email", "cortesia-pg@example.com"]) == 0
    assert "user_id=" in capsys.readouterr().out

    with _app_harness(database, settings=settings) as h:
        assert h.log_in("cortesia-pg@example.com").status_code == 204


@pytest.mark.req("RF-AC-01")
@pytest.mark.req("RNF-01")
def test_email_largo_no_llega_al_nombre_de_la_cuenta(database):
    # 250 caracteres: antes se copiaba en tenants.name, de 200, y el registro fallaba (F-05).
    email = "c" * 64 + "@" + ("d" * 60 + ".") * 3 + "es"
    with _app_harness(database) as h:
        h.register_and_verify(email)
        assert h.log_in(email).status_code == 204
        tenant_id = h.client.get("/api/auth/me").json()["tenant_id"]

    async def name():
        engine = database.engine(OWNER_ROLE)
        async with engine.connect() as conn:
            value = await conn.scalar(
                text("SELECT name FROM tenants WHERE id = :t"), {"t": tenant_id}
            )
        await engine.dispose()
        return value

    assert asyncio.run(name()) is None


@pytest.mark.req("RNF-01")
@pytest.mark.owasp("A09")
def test_error_de_base_de_datos_no_deja_datos_personales_en_logs(database, captured_logs):
    # PostgreSQL detalla la fila rechazada («Failing row contains …», con el email) y
    # SQLAlchemy añade los parámetros de la consulta. Ninguno de los dos debe llegar al log.
    email = "integracion-error-bd@example.com"

    async def owner(sql):
        engine = database.engine(OWNER_ROLE)
        async with engine.begin() as conn:
            await conn.execute(text(sql))
        await engine.dispose()

    asyncio.run(owner("ALTER TABLE users ADD CONSTRAINT ck_prueba_a09 CHECK (false) NOT VALID"))
    try:
        with _app_harness(database) as h:
            h.post("/api/auth/register", {"email": email, "password": STRONG_PASSWORD})
            # El usuario se crea al verificar.
            response = h.verify_email(h.last_verification_token())
    finally:
        asyncio.run(owner("ALTER TABLE users DROP CONSTRAINT ck_prueba_a09"))

    assert response.status_code == 500
    output = captured_logs.getvalue()
    lines = [json.loads(line) for line in output.splitlines() if line.strip()]
    assert any(line["event"] == "peticion_fallida" for line in lines)
    assert email not in output
    assert STRONG_PASSWORD not in output


@pytest.mark.req("RN-04")
@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_confirmar_una_propuesta_con_postgres_y_otra_cuenta_no_la_ve(database):
    executor = RecordingExecutor()
    with _app_harness(database, action_executors=executors_with(executor)) as h:
        h.register_and_verify("propuesta-ana@example.com")
        assert h.log_in("propuesta-ana@example.com").status_code == 204
        me = h.client.get("/api/auth/me").json()
        tenant_id, user_id = UUID(me["tenant_id"]), UUID(me["user_id"])
        conversation_id = uuid4()
        run_transaction(
            database,
            APP_ROLE,
            [
                (
                    INSERT_CONVERSATION,
                    {
                        "id": conversation_id,
                        "tenant": tenant_id,
                        "user": user_id,
                        "at": h.clock.now(),
                    },
                )
            ],
            tenant_id=tenant_id,
        )
        action = proposal(tenant_id, user_id, at=h.clock.now(), conversation_id=conversation_id)
        asyncio.run(store(h.uow_factory, action))

        h.post("/api/auth/logout")
        h.register_and_verify("propuesta-luis@example.com")
        assert h.log_in("propuesta-luis@example.com").status_code == 204
        foreign = h.post(f"/api/pending-actions/{action.id}/confirm")
        h.post("/api/auth/logout")
        assert h.log_in("propuesta-ana@example.com").status_code == 204
        confirmed = h.post(f"/api/pending-actions/{action.id}/confirm")
        again = h.post(f"/api/pending-actions/{action.id}/confirm")

    assert foreign.status_code == 404
    assert foreign.json()["type"] == "/problemas/accion-pendiente-no-encontrada"
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "executed"
    assert again.json() == confirmed.json()
    assert executor.executed == [action.id]
