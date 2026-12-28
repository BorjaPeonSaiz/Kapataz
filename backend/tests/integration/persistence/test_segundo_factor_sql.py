"""El segundo factor contra PostgreSQL: a la vez, el operador y su registro (RF-AC-04, K6)."""

import asyncio
from collections import Counter
from collections.abc import Awaitable
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy.exc import DBAPIError

from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.use_cases.authenticate_session import AuthenticateSession
from kapataz.application.use_cases.open_sessions import CloseOtherSessions, ListOpenSessions
from kapataz.application.use_cases.purge_access_data import PurgeAccessData
from kapataz.domain.accounts.device import Device
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import LoginChallengeExpiredError, SecondFactorStateError
from kapataz.infrastructure.persistence.platform_changes import SqlPlatformOperator
from tests.access_support import KEYS, Access, new_email, new_ip, totp_code
from tests.integration.conftest import APP_ROLE, OPERATOR_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql

pytestmark = [pytest.mark.req("RF-AC-04"), pytest.mark.owasp("A07")]


@pytest.fixture
def access(app_factory) -> Access:
    return Access(app_factory)


def _code(access: Access, secret: str) -> str:
    access.clock.advance(timedelta(seconds=30))
    return totp_code(secret, access.clock.now())


async def _together(*calls: Awaitable[object]) -> Counter[str]:
    results = await asyncio.wait_for(asyncio.gather(*calls, return_exceptions=True), timeout=60)
    return Counter(type(result).__name__ for result in results)


def _one(database, statement: str, email: str) -> tuple[object, ...]:
    [row] = run_sql(database, OWNER_ROLE, statement, {"e": email})
    return tuple(row)


@pytest.mark.parametrize("kind", ["app", "recuperacion"])
def test_el_mismo_codigo_a_la_vez_desde_varias_entradas_solo_abre_una(access, kind):
    email = new_email()

    async def run() -> Counter[str]:
        secret, codes = await access.activate_second_factor(email)
        halves = [await access.half_enter(email) for _ in range(4)]
        code = codes[0] if kind == "recuperacion" else _code(access, secret)
        return await _together(*(access.complete.execute(h, code, ip=new_ip()) for h in halves))

    asyncio.run(access.sign_up(email))
    assert asyncio.run(run()) == {"LoggedIn": 1, "WrongSecondFactorCodeError": 3}


def test_una_entrada_a_medias_solo_sirve_una_vez_y_se_anula_a_los_cinco_fallos(access, database):
    email = new_email()

    async def run() -> tuple[Counter[str], Counter[str]]:
        await access.sign_up(email)
        _, codes = await access.activate_second_factor(email)
        half = await access.half_enter(email)
        good = await _together(
            *(access.complete.execute(half, code, ip=new_ip()) for code in codes[:4])
        )
        half = await access.half_enter(email)
        bad = await _together(
            *(access.complete.execute(half, "ABCDE-FGHJK", ip=new_ip()) for _ in range(8))
        )
        return good, bad

    good, bad = asyncio.run(run())
    assert good == {"LoggedIn": 1, "LoginChallengeExpiredError": 3}
    # Ni a la vez se prueban más de cinco: cuatro fallos y, desde el quinto, anulada.
    assert bad == {"WrongSecondFactorCodeError": 4, "LoginChallengeExpiredError": 4}
    left = "SELECT count(*) FROM login_challenges c JOIN users u ON u.id = c.user_id"
    assert _one(database, f"{left} WHERE u.email = :e", email) == (0,)


def test_cambiar_la_contrasena_anula_la_entrada_a_medias(access):
    email = new_email()

    async def run() -> None:
        await access.sign_up(email)
        _, codes = await access.activate_second_factor(email)
        half = await access.half_enter(email)
        await access.reset.execute(await access.reset_token(email), "otra-contrasena-bien-larga")
        with pytest.raises(LoginChallengeExpiredError):
            await access.complete.execute(half, codes[0], ip=new_ip())

    asyncio.run(run())


def test_recuperar_la_contrasena_no_borra_los_contadores_de_codigos(access, database):
    email = new_email()

    async def run() -> None:
        await access.sign_up(email)
        await access.activate_second_factor(email)
        half = await access.half_enter(email)
        await _together(access.complete.execute(half, "ABCDE-FGHJK", ip=new_ip()))
        await _together(access.log_in.execute(email, "contrasena-equivocada", ip=new_ip()))
        await access.reset.execute(await access.reset_token(email), "otra-contrasena-bien-larga")

    asyncio.run(run())
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT scope, cardinality(attempts) FROM auth_throttles WHERE email_hash = :h ORDER BY 1",
        {"h": KEYS.email(email)},
    )
    assert [tuple(row) for row in rows] == [
        ("second_factor", 1),
        ("second_factor", 1),
        ("second_factor_alert", 1),
    ]


def test_la_limpieza_borra_las_entradas_a_medias_viejas(access, app_factory, database):
    email = new_email()

    async def run() -> None:
        await access.sign_up(email)
        await access.activate_second_factor(email)
        await access.half_enter(email)
        access.clock.advance(timedelta(hours=25))
        await PurgeAccessData(app_factory, access.clock).execute()

    asyncio.run(run())
    left = "SELECT count(*) FROM login_challenges c JOIN users u ON u.id = c.user_id"
    assert _one(database, f"{left} WHERE u.email = :e", email) == (0,)


# ------------------------------------------------------------ el operador (K6)


@pytest.mark.owasp("A09")
def test_el_operador_lo_quita_queda_apuntado_y_avisa(access, database):
    email = new_email()
    operator = SqlPlatformOperator(database.engine(OPERATOR_ROLE))

    async def run() -> UUID:
        await access.sign_up(email)
        await access.activate_second_factor(email)
        half = await access.half_enter(email)
        await access.jobs.skip_queued()
        user_id = await operator.remove_second_factor(EmailAddress.parse(email.upper()))
        assert await access.jobs.take() == [(AccountEmailKind.SECOND_FACTOR_REMOVED, user_id)]
        with pytest.raises(LoginChallengeExpiredError):
            await access.complete.execute(half, "123456", ip=new_ip())
        # Ya no pide código, y una segunda vez no apunta nada.
        await access.enter(email)
        with pytest.raises(SecondFactorStateError):
            await operator.remove_second_factor(EmailAddress.parse(email))
        return user_id

    user_id = asyncio.run(run())
    events = "SELECT action FROM platform_audit_events WHERE subject_id = :id"
    assert run_sql(database, OWNER_ROLE, events, {"id": user_id}) == [("second_factor_removed",)]
    state = (
        "SELECT second_factor_secret, second_factor_activated_at, second_factor_last_step, "
        "recovery_code_hashes FROM users WHERE email = :e"
    )
    assert _one(database, state, email) == (None, None, None, [])


@pytest.mark.owasp("A09")
def test_el_registro_del_operador_solo_admite_inserciones_y_la_app_no_lo_toca(database):
    insert = (
        "INSERT INTO platform_audit_events (action, actor, subject_id) "
        "VALUES ('second_factor_removed', 'server', gen_random_uuid())"
    )
    run_sql(database, OWNER_ROLE, insert)
    for statement in (
        "UPDATE platform_audit_events SET occurred_at = now()",
        "DELETE FROM platform_audit_events",
        "TRUNCATE platform_audit_events",
    ):
        with pytest.raises(DBAPIError) as error:
            run_sql(database, OWNER_ROLE, statement)
        assert getattr(error.value.orig, "sqlstate", None) == "KZA01"
    for statement in (insert, "SELECT * FROM platform_audit_events"):
        with pytest.raises(DBAPIError) as error:
            run_sql(database, APP_ROLE, statement)
        assert getattr(error.value.orig, "sqlstate", None) == "42501"


# ------------------------------------------------------------ sesiones


@pytest.mark.req("RF-AC-02")
def test_las_sesiones_guardan_el_dispositivo_y_cerrar_las_demas_solo_toca_las_suyas(
    access, app_factory, database
):
    ana, luis = new_email(), new_email()
    phone = Device("Chrome", "Android")

    async def run() -> None:
        for email in (ana, luis):
            await access.sign_up(email)
            await access.log_in.execute(email, "caballo-grapa-bateria-correcta", ip=new_ip())
        await access.log_in.execute(
            ana, "caballo-grapa-bateria-correcta", ip=new_ip(), device=phone
        )
        token = (await access.enter(ana)).token
        user = await AuthenticateSession(app_factory, access.clock).execute(token)
        sessions = await ListOpenSessions(app_factory, access.clock).execute(user)
        assert sessions[0].id == user.session_id
        assert Counter(s.device for s in sessions) == {phone: 1, Device(): 2}
        await CloseOtherSessions(app_factory, access.clock).execute(user)
        assert len(await ListOpenSessions(app_factory, access.clock).execute(user)) == 1

    asyncio.run(run())
    alive = (
        "SELECT count(*) FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE u.email = :e AND s.revoked_at IS NULL"
    )
    assert _one(database, alive, luis) == (1,)
