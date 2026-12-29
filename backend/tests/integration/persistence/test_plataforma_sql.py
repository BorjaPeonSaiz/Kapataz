"""La plataforma contra PostgreSQL real (migración 0036, ADR-031, K8, K28).

La sesión la valida la propia base de datos con su hora: aquí el reloj es el de
verdad. Los ajustes son de toda la base de datos, así que cada prueba los deja
como estaban.
"""

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from kapataz.application.ai_usage.metering import AiUsagePolicy
from kapataz.application.ai_usage.monthly_usage import MonthlyUsageReader
from kapataz.application.auth_throttle import AuthThrottle
from kapataz.application.ports.structured_llm import LlmRoute
from kapataz.application.use_cases.admin.platform_admins import SetUpPlatformAdmin
from kapataz.application.use_cases.platform.access import (
    AuthenticatedAdmin,
    AuthenticatePlatformSession,
    ClosePlatformSession,
    ConfirmPlatformCode,
    OpenPlatformSession,
    SessionChanges,
)
from kapataz.application.use_cases.platform.administer import AdministerPlatform
from kapataz.application.use_cases.platform.overview import ViewPlatform
from kapataz.application.use_cases.purge_access_data import PurgeAccessData
from kapataz.application.use_cases.register_account import RegisterAccount
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import EmailAlreadyRegisteredError
from kapataz.domain.accounts.model import TenantKind
from kapataz.domain.ai_usage.model import ModelPrices, MonthlyTokenLimit
from kapataz.domain.platform.admin import PLATFORM_SESSION_TTL, ServerAuthor, SessionAuthor
from kapataz.domain.platform.errors import (
    InvalidPlatformSettingError,
    ModelNotAllowedError,
    NoPreviousModelError,
    PlatformAccessError,
    PlatformAdminExistsError,
    PlatformCodeRequiredError,
    PlatformSubjectNotFoundError,
)
from kapataz.domain.platform.settings import PlatformSetting
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.persistence.platform_changes import SqlPlatformOperator
from kapataz.infrastructure.persistence.platform_settings import SqlAiSettings
from tests.access_support import CODES, KEYS, new_email, new_ip, totp_code
from tests.billing_support import create_account
from tests.demo_support import add_demo_space
from tests.integration.conftest import APP_ROLE, OPERATOR_ROLE, OWNER_ROLE, VOICE_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.support import STRONG_PASSWORD, fast_hasher

pytestmark = [pytest.mark.req("RF-SA-01", "RF-SA-06"), pytest.mark.owasp("A01")]

CLOCK = SystemClock()
SERVER = ServerAuthor()
PRICES = ModelPrices.parse(input="4", output="20", cache_creation="5", cache_read="0.2")
_MUTABLE = (
    "claude_model, previous_claude_model, effort_chat, effort_classification, "
    "effort_extraction, allowed_models, newest_opus, newest_opus_released_at, "
    "models_checked_at, ai_account_token_limit, ai_global_token_limit, grace_days, "
    "read_only_days, registration_open, support_email"
)


@dataclass
class Platform:
    """Un superadministrador con la sesión abierta, y lo que puede hacer."""

    admin: AuthenticatedAdmin
    token: str
    secret: str
    email: str
    administer: AdministerPlatform
    view: ViewPlatform
    open: OpenPlatformSession
    confirm: ConfirmPlatformCode
    operator: SqlPlatformOperator

    @property
    def author(self) -> SessionAuthor:
        return self.admin.author


@pytest.fixture
def platform(database, app_factory) -> Iterator[Platform]:
    before = run_sql(database, OWNER_ROLE, "SELECT to_jsonb(s)::text FROM platform_settings s")
    engine = database.engine(OPERATOR_ROLE)
    operator = SqlPlatformOperator(engine)
    hasher, email = fast_hasher(), new_email()
    throttle = AuthThrottle(app_factory, KEYS, CLOCK)
    opening = OpenPlatformSession(app_factory, hasher, throttle, CODES, CLOCK)

    async def enter() -> tuple[str, str, AuthenticatedAdmin]:
        setup_case = SetUpPlatformAdmin(operator, hasher, CODES, CLOCK)
        setup = await setup_case.prepare_new(email, STRONG_PASSWORD)
        # El alta gasta el código anterior al de ahora, y así el de ahora sirve para entrar.
        previous = totp_code(setup.secret, CLOCK.now() - timedelta(seconds=30))
        await setup_case.finish(setup, previous)
        code = totp_code(setup.secret, CLOCK.now())
        issued = await opening.execute(email, STRONG_PASSWORD, code, ip=new_ip())
        admin = await AuthenticatePlatformSession(app_factory, CLOCK).execute(issued.token)
        return setup.secret, issued.token, admin

    secret, token, admin = asyncio.run(enter())
    yield Platform(
        admin=admin,
        token=token,
        secret=secret,
        email=email,
        administer=AdministerPlatform(SessionChanges(app_factory), hasher),
        view=ViewPlatform(app_factory, CLOCK),
        open=opening,
        confirm=ConfirmPlatformCode(app_factory, throttle, CODES, CLOCK),
        operator=operator,
    )
    asyncio.run(engine.dispose())
    run_sql(
        database,
        OWNER_ROLE,
        f"UPDATE platform_settings SET ({_MUTABLE}) = (SELECT {_MUTABLE} FROM "
        "jsonb_populate_record(NULL::platform_settings, CAST(:before AS jsonb)))",
        {"before": before[0][0]},
    )


def _events(database, column: str, value: object) -> list[tuple[Any, ...]]:
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT action, actor, admin_id, setting, old_value, new_value FROM platform_audit_events "
        f"WHERE {column} = :v ORDER BY occurred_at, id",
        {"v": value},
    )
    return [tuple(row) for row in rows]


# ------------------------------------------------------------ permisos


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE platform_settings SET grace_days = 20",
        (
            "INSERT INTO platform_admins (id, email, password_hash, second_factor_secret, "
            "second_factor_last_step) VALUES (gen_random_uuid(), 'x@example.com', 'x', '\\x00', 0)"
        ),
        "UPDATE platform_admins SET password_hash = 'x'",
        "UPDATE platform_sessions SET expires_at = now()",
        # Con fechas inventadas, una sesión fabricada no caducaría (S10-40).
        (
            "INSERT INTO platform_sessions (id, admin_id, token_hash, created_at, expires_at) "
            "VALUES (gen_random_uuid(), gen_random_uuid(), 'x', '2099-01-01', '2099-01-01')"
        ),
        "INSERT INTO platform_allowed_emails (id, email) VALUES (gen_random_uuid(), 'x@e.com')",
        "SELECT * FROM platform_audit_events",
        "UPDATE tenants SET ai_token_limit = 1",
        "SELECT operator_change_setting('grace_days', '20')",
        "SELECT operator_create_admin(gen_random_uuid(), 'x@example.com', 'x', '\\x00', 0)",
        "SELECT platform_core_change_setting(NULL, 'grace_days', '20')",
        "SELECT platform_core_record(NULL, 'setting_changed', 'grace_days', NULL, '1', '2')",
        "SELECT platform_session_admin('x')",
    ],
)
def test_la_app_no_cambia_nada_de_la_plataforma_sin_sus_funciones(database, statement):
    with pytest.raises(DBAPIError) as error:
        run_sql(database, APP_ROLE, statement)
    assert getattr(error.value.orig, "sqlstate", None) == "42501"


def test_la_app_no_crea_cuentas_de_cortesia_ni_con_limite_propio(database):
    for kind, limit in (("courtesy", "NULL"), ("standard", "5")):
        tenant_id = uuid4()
        with pytest.raises(DBAPIError) as error:
            run_sql(
                database,
                APP_ROLE,
                "INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at, "
                f"ai_token_limit) VALUES (:id, NULL, '{kind}', NULL, now(), {limit})",
                {"id": tenant_id},
                tenant_id=tenant_id,
            )
        assert getattr(error.value.orig, "sqlstate", None) == "42501"


@pytest.mark.parametrize("role", [OPERATOR_ROLE, VOICE_ROLE])
def test_el_operador_y_la_voz_no_leen_ni_una_tabla_de_la_app(database, role):
    readable = run_sql(
        database,
        OWNER_ROLE,
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm') "
        "AND c.relname <> 'transcriptions' AND has_any_column_privilege(CAST(:role AS name), "
        "c.oid, 'SELECT, INSERT, UPDATE')",
        {"role": role},
    )
    assert readable == []


def test_cada_rol_solo_ejecuta_sus_funciones_de_la_plataforma(database):
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT p.proname, r.role FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "CROSS JOIN (VALUES ('kapataz_app'), ('kapataz_operator'), ('kapataz_voice')) r(role) "
        "WHERE n.nspname = 'public' AND (p.proname LIKE 'platform\\_%' "
        "OR p.proname LIKE 'operator\\_%') "
        # Las de trigger no se pueden llamar.
        "AND p.prorettype <> 'trigger'::regtype "
        "AND has_function_privilege(r.role, p.oid, 'EXECUTE')",
    )
    granted: dict[str, set[str]] = {}
    for name, role in rows:
        granted.setdefault(role, set()).add(name)
    assert VOICE_ROLE not in granted
    assert all(name.startswith("operator_") for name in granted[OPERATOR_ROLE])
    assert all(name.startswith("platform_") for name in granted[APP_ROLE])
    assert not [name for name in granted[APP_ROLE] if name.startswith("platform_core_")]
    assert "platform_session_admin" not in granted[APP_ROLE]


# ------------------------------------------------------------ la sesión


@pytest.mark.owasp("A07")
def test_la_hora_y_el_plazo_de_la_sesion_los_pone_la_base_de_datos(database, platform):
    [(lasts, from_now)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT expires_at - created_at, now() - created_at FROM platform_sessions "
        "WHERE admin_id = :a",
        {"a": platform.admin.id},
    )
    assert lasts == PLATFORM_SESSION_TTL
    assert timedelta(0) <= from_now < timedelta(minutes=5)


@pytest.mark.owasp("A07")
@pytest.mark.parametrize(
    "aged",
    [
        "last_seen_at = now() - interval '30 minutes'",
        "created_at = now() - interval '8 hours', expires_at = now()",
    ],
)
def test_la_base_de_datos_no_acepta_una_sesion_caducada(database, platform, aged):
    """Aunque la app se equivocara: sin sesión vigente no hay autor, y sin autor no hay cambio."""
    run_sql(
        database,
        OWNER_ROLE,
        f"UPDATE platform_sessions SET {aged} WHERE admin_id = :a",
        {"a": platform.admin.id},
    )
    calls: tuple[Callable[[], Awaitable[object]], ...] = (
        lambda: platform.administer.change_setting(
            platform.author, PlatformSetting.GRACE_DAYS, "33"
        ),
        lambda: platform.administer.allow_email(platform.author, new_email()),
        lambda: platform.view.overview(platform.admin),
        lambda: platform.view.accounts(platform.admin, search=None, after=None),
        lambda: platform.view.changes(platform.admin, after=None),
    )

    async def run(call: Callable[[], Awaitable[object]]) -> None:
        with pytest.raises(PlatformAccessError):
            await call()

    for call in calls:
        asyncio.run(run(call))
    assert _events(database, "admin_id", platform.admin.id) == []


async def _second_admin(platform) -> tuple[AuthenticatedAdmin, str]:
    """Uno con la sesión cualquiera: confirmar solo mira su id, su email y su código."""
    setup_case = SetUpPlatformAdmin(platform.operator, fast_hasher(), CODES, CLOCK)
    email = new_email()
    setup = await setup_case.prepare_new(email, STRONG_PASSWORD)
    await setup_case.finish(setup, totp_code(setup.secret, CLOCK.now()))
    admin = replace(platform.admin, id=setup.admin_id, email=email)
    return admin, totp_code(setup.secret, CLOCK.now() + timedelta(seconds=30))


@pytest.mark.owasp("A07")
def test_el_mismo_codigo_a_la_vez_solo_abre_una_sesion_y_confirma_un_cambio(platform):
    async def together(calls: list[Awaitable[object]]) -> Counter[str]:
        found = await asyncio.wait_for(asyncio.gather(*calls, return_exceptions=True), 60)
        return Counter(type(item).__name__ for item in found)

    async def run() -> tuple[Counter[str], Counter[str]]:
        # El siguiente al de ahora también vale: el de ahora ya abrió la sesión.
        code = totp_code(platform.secret, CLOCK.now() + timedelta(seconds=30))
        opened = await together(
            [
                platform.open.execute(platform.email, STRONG_PASSWORD, code, ip=new_ip())
                for _ in range(4)
            ]
        )
        # Otro superadministrador, con su código sin usar.
        admin, unused = await _second_admin(platform)
        confirmed = await together([platform.confirm.execute(admin, unused) for _ in range(4)])
        return opened, confirmed

    opened, confirmed = asyncio.run(run())
    assert opened == {"IssuedPlatformSession": 1, "PlatformCodeRejectedError": 3}
    assert confirmed == {"NoneType": 1, "WrongPlatformCodeError": 3}


def test_salir_y_renovar_cierran_la_sesion_y_la_limpieza_borra_las_caducadas(
    database, app_factory, platform
):
    count = "SELECT count(*) FROM platform_sessions WHERE admin_id = :a"
    params = {"a": platform.admin.id}
    asyncio.run(ClosePlatformSession(app_factory).execute(platform.admin))
    assert run_sql(database, OWNER_ROLE, count, params) == [(0,)]

    insert = (
        "INSERT INTO platform_sessions (id, admin_id, token_hash, created_at, last_seen_at, "
        "expires_at) VALUES (gen_random_uuid(), :a, :h, now() - interval '9 hours', now(), "
        "now() - interval '1 hour')"
    )
    run_sql(database, OWNER_ROLE, insert, {**params, "h": uuid4().hex * 2})
    asyncio.run(PurgeAccessData(app_factory, CLOCK).execute())
    assert run_sql(database, OWNER_ROLE, count, params) == [(0,)]

    live = insert.replace("now() - interval '9 hours'", "now()").replace(
        "now() - interval '1 hour'", "now() + interval '1 hour'"
    )
    run_sql(database, OWNER_ROLE, live, {**params, "h": uuid4().hex * 2})

    async def renew() -> None:
        setup_case = SetUpPlatformAdmin(platform.operator, fast_hasher(), CODES, CLOCK)
        setup = await setup_case.prepare_renewal(platform.email, None)
        await setup_case.finish(setup, totp_code(setup.secret, CLOCK.now()))

    asyncio.run(renew())
    assert run_sql(database, OWNER_ROLE, count, params) == [(0,)]
    assert _events(database, "subject_id", platform.admin.id)[-1][:2] == (
        "admin_second_factor_renewed",
        "server",
    )


def test_no_hay_dos_superadministradores_con_el_mismo_email(platform):
    setup_case = SetUpPlatformAdmin(platform.operator, fast_hasher(), CODES, CLOCK)

    async def run() -> None:
        with pytest.raises(PlatformAdminExistsError):
            await setup_case.prepare_new(platform.email.upper(), STRONG_PASSWORD)
        # Dos altas a la vez: la base de datos solo deja una.
        email = new_email()
        first = await setup_case.prepare_new(email, STRONG_PASSWORD)
        second = await setup_case.prepare_new(email, STRONG_PASSWORD)
        await setup_case.finish(first, totp_code(first.secret, CLOCK.now()))
        with pytest.raises(PlatformAdminExistsError):
            await setup_case.finish(second, totp_code(second.secret, CLOCK.now()))

    asyncio.run(run())


# ------------------------------------------------------------ los cambios


@pytest.mark.req("RF-SA-02")
@pytest.mark.owasp("LLM03")
def test_cambiar_el_modelo_vale_para_todos_y_deja_su_rastro(database, platform):
    ai_settings = SqlAiSettings(database.engine(APP_ROLE))
    administer, author = platform.administer, platform.author
    first, second = f"m-{uuid4().hex[:8]}", f"m-{uuid4().hex[:8]}"

    async def run() -> None:
        with pytest.raises(ModelNotAllowedError):
            await administer.change_setting(author, PlatformSetting.CLAUDE_MODEL, first)
        await administer.change_setting(author, PlatformSetting.EFFORT_CHAT, "high")
        await administer.activate_model(author, first, PRICES, reviewed=True)
        await administer.activate_model(author, second, PRICES, reviewed=True)
        used = await ai_settings.for_route(LlmRoute.CHAT)
        assert used is not None
        assert used.model == second
        # Entre los permitidos se cambia sin volver a dar los precios.
        await administer.change_setting(author, PlatformSetting.CLAUDE_MODEL, first)
        await administer.revert_model(author)
        settings = await platform.view.settings()
        assert (settings.claude_model, settings.previous_claude_model) == (second, None)
        assert {m.name: m.is_allowed for m in settings.models if m.name in {first, second}} == {
            first: False,
            second: True,
        }
        assert settings.prices[first] == PRICES
        with pytest.raises(NoPreviousModelError):
            await administer.revert_model(author)

    asyncio.run(run())
    events = _events(database, "admin_id", platform.admin.id)
    assert [(event[0], event[3]) for event in events] == [
        ("setting_changed", "effort_chat"),
        ("model_activated", "claude_model"),
        ("model_activated", "claude_model"),
        ("setting_changed", "claude_model"),
        ("model_reverted", "claude_model"),
    ]
    assert events[2][4:] == (
        first,
        f"{second} (entrada 4, salida 20, escritura de caché 5, lectura de caché 0.2)",
    )


@pytest.mark.req("RF-SA-03", "RF-SA-08")
@pytest.mark.parametrize(
    ("setting", "value", "bad"),
    [
        (PlatformSetting.GRACE_DAYS, "33", "6"),
        (PlatformSetting.READ_ONLY_DAYS, "45", "9999999"),
        (PlatformSetting.ACCOUNT_TOKEN_LIMIT, "1234", "x"),
        (PlatformSetting.GLOBAL_TOKEN_LIMIT, "56789", "-1"),
        (PlatformSetting.EFFORT_EXTRACTION, "max", "adaptive"),
        (PlatformSetting.SUPPORT_EMAIL, "soporte@example.com", "no-es"),
    ],
)
def test_la_funcion_valida_por_su_cuenta_y_no_registra_lo_que_no_cambia(
    database, platform, setting, value, bad
):
    changes = platform.operator

    async def run() -> None:
        # Sin el caso de uso, que ya lo habría rechazado.
        with pytest.raises(InvalidPlatformSettingError):
            async with changes(SERVER) as scope:
                await scope.change_setting(setting, bad)
        async with changes(SERVER) as scope:
            assert await scope.change_setting(setting, value) is True
            assert await scope.change_setting(setting, value) is False

    before = len(_events(database, "setting", setting.value))
    asyncio.run(run())
    events = _events(database, "setting", setting.value)
    assert len(events) == before + 1
    assert (events[-1][1], events[-1][2], events[-1][5]) == ("server", None, value)


def test_si_falla_lo_que_va_detras_no_queda_ni_el_cambio_ni_el_registro(database, platform):
    before = _events(database, "setting", "grace_days")

    async def run() -> None:
        async with platform.operator(SERVER) as scope:
            await scope.change_setting(PlatformSetting.GRACE_DAYS, "77")
            await scope.disallow_email(uuid4())

    with pytest.raises(PlatformSubjectNotFoundError):
        asyncio.run(run())
    assert _events(database, "setting", "grace_days") == before
    assert asyncio.run(platform.view.settings()).grace_days != 77


@pytest.mark.req("RF-SA-04", "RN-13")
def test_una_cuenta_de_cortesia_queda_verificada_y_puede_tener_demostracion(
    database, app_factory, platform
):
    email = new_email()

    asyncio.run(
        platform.administer.create_courtesy_account(platform.author, email, STRONG_PASSWORD)
    )
    [(tenant_id, kind, is_verified)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT t.id, t.kind, u.email_verified_at IS NOT NULL FROM users u "
        "JOIN tenants t ON t.id = u.tenant_id WHERE u.email = :e",
        {"e": email},
    )
    assert (kind, is_verified) == ("courtesy", True)
    assert asyncio.run(add_demo_space(app_factory, tenant_id))
    with pytest.raises(EmailAlreadyRegisteredError):
        asyncio.run(
            platform.administer.create_courtesy_account(platform.author, email, STRONG_PASSWORD)
        )
    # El registro lleva la cuenta por su id, nunca el email (ADR-039).
    assert _events(database, "subject_id", tenant_id) == [
        ("courtesy_account_created", "admin", platform.admin.id, None, None, None)
    ]


@pytest.mark.req("RF-SA-07", "RN-13")
def test_con_el_registro_cerrado_solo_se_registra_un_email_habilitado(
    app_factory, platform, database
):
    listed, other = new_email(), new_email()
    register = RegisterAccount(
        app_factory, fast_hasher(), AuthThrottle(app_factory, KEYS, CLOCK), CLOCK
    )

    async def run() -> UUID:
        await platform.administer.change_setting(
            platform.author, PlatformSetting.REGISTRATION_OPEN, "false"
        )
        assert await register.is_open() is False
        email_id = await platform.administer.allow_email(platform.author, listed)
        assert await platform.administer.allow_email(platform.author, listed) == email_id
        assert listed in [row.email for row in await platform.view.allowed_emails()]
        for email in (listed, other):
            await register.execute(email, STRONG_PASSWORD, ip=new_ip())
        await platform.administer.disallow_email(platform.author, email_id)
        with pytest.raises(PlatformSubjectNotFoundError):
            await platform.administer.disallow_email(platform.author, email_id)
        return email_id

    email_id = asyncio.run(run())
    saved = run_sql(
        database,
        OWNER_ROLE,
        "SELECT email FROM email_verifications WHERE email IN (:a, :b)",
        {"a": listed, "b": other},
    )
    assert saved == [(listed,)]
    assert [event[0] for event in _events(database, "subject_id", email_id)] == [
        "email_allowed",
        "email_disallowed",
    ]


# ------------------------------------------------------------ límites y consultas


def _confirmed(platform) -> SessionAuthor:
    return replace(platform.author, confirmed=True)


@pytest.mark.req("RF-SA-03")
@pytest.mark.owasp("A07")
@pytest.mark.parametrize(
    "setting", [PlatformSetting.ACCOUNT_TOKEN_LIMIT, PlatformSetting.GLOBAL_TOKEN_LIMIT]
)
def test_sin_confirmar_no_se_sube_un_limite_de_la_plataforma(app_factory, platform, setting):
    change = platform.administer.change_setting

    async def run() -> None:
        assert await change(platform.author, setting, "1000") is True
        assert await change(platform.author, setting, "1000") is False
        with pytest.raises(PlatformCodeRequiredError):
            await change(platform.author, setting, "1001")
        # Ni con un texto que PostgreSQL leería como 1001 y el caso de uso no deja pasar.
        with pytest.raises(InvalidPlatformSettingError):
            async with SessionChanges(app_factory)(platform.author) as scope:
                await scope.change_setting(setting, " +1001 ")
        assert await change(_confirmed(platform), setting, "1001") is True

    asyncio.run(run())


@pytest.mark.req("RF-SA-03")
@pytest.mark.owasp("A07")
def test_sin_confirmar_no_se_sube_el_limite_de_una_cuenta_ni_quitando_el_suyo(platform):
    email = new_email()

    async def run() -> None:
        await platform.administer.create_courtesy_account(platform.author, email, STRONG_PASSWORD)
        [account] = (await platform.view.accounts(platform.admin, search=email, after=None)).items
        default = (await platform.view.settings()).account_token_limit

        async def change(tokens: int | None, author: SessionAuthor) -> bool:
            limit = None if tokens is None else MonthlyTokenLimit(tokens)
            changed: bool = await platform.administer.change_account_limit(
                author, account.tenant_id, limit
            )
            return changed

        with pytest.raises(PlatformCodeRequiredError):
            await change(default + 1, platform.author)
        assert await change(default - 1, platform.author) is True
        with pytest.raises(PlatformCodeRequiredError):
            await change(None, platform.author)
        assert await change(default + 1, _confirmed(platform)) is True
        assert await change(None, platform.author) is True

    asyncio.run(run())


@pytest.mark.req("RF-SA-03")
@pytest.mark.owasp("A07")
def test_un_cambio_sin_confirmar_no_deshace_una_bajada_que_va_a_la_vez(app_factory, platform):
    """Al empezar no subía nada; al escribir, sí. Lo decide la base con la fila bloqueada."""
    setting = PlatformSetting.GLOBAL_TOKEN_LIMIT

    async def run() -> None:
        before = str((await platform.view.settings()).global_token_limit)
        scope = SessionChanges(app_factory)
        async with scope(platform.author) as lowering:
            await lowering.change_setting(setting, "1000")
            same = asyncio.create_task(
                platform.administer.change_setting(platform.author, setting, before)
            )
            # Tiene que estar esperando a la bajada, que aún no se ha confirmado.
            await asyncio.sleep(0.5)
            assert not same.done()
        with pytest.raises(PlatformCodeRequiredError):
            await asyncio.wait_for(same, 30)
        assert (await platform.view.settings()).global_token_limit == 1000

    asyncio.run(run())


@pytest.mark.req("RF-SA-03", "RF-SA-05")
def test_el_limite_de_la_cuenta_vale_tambien_en_su_demostracion_y_la_zona_suma_las_dos(
    database, app_factory, platform
):
    reader = MonthlyUsageReader(app_factory, CLOCK, AiUsagePolicy())
    model = f"m-{uuid4().hex[:8]}"
    email = new_email()

    async def prepare() -> tuple[Any, Any]:
        await platform.administer.create_courtesy_account(platform.author, email, STRONG_PASSWORD)
        await platform.administer.activate_model(platform.author, model, PRICES, reviewed=True)
        page = await platform.view.accounts(platform.admin, search=email.upper(), after=None)
        [account] = page.items
        demo = await add_demo_space(app_factory, account.tenant_id)
        await platform.administer.change_account_limit(
            platform.author, account.tenant_id, MonthlyTokenLimit(1_000_000)
        )
        with pytest.raises(PlatformSubjectNotFoundError):
            await platform.administer.change_account_limit(
                platform.author, demo, MonthlyTokenLimit(5)
            )
        return account.tenant_id, demo

    tenant_id, demo = asyncio.run(prepare())
    for tenant, tokens in ((tenant_id, (100_000, 0)), (demo, (0, 20_000))):
        run_sql(
            database,
            OWNER_ROLE,
            "INSERT INTO ai_usage (id, tenant_id, route, status, model, reserved_tokens, "
            "input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens, "
            "started_at, finished_at) VALUES (gen_random_uuid(), :t, 'chat', 'completed', :m, 0, "
            ":i, :o, 0, 0, now(), now())",
            {"t": tenant, "m": model, "i": tokens[0], "o": tokens[1]},
            tenant_id=tenant,
        )

    async def check() -> None:
        [account] = (await platform.view.accounts(platform.admin, search=email, after=None)).items
        assert (account.kind, account.has_own_limit) == (TenantKind.COURTESY, True)
        # 100.000 de entrada y 20.000 de salida, que pesan 5: 200.000 de 1.000.000.
        assert (account.cost.tokens, account.cost.percent_used) == (200_000, 20)
        assert str(account.cost.dollars) in {"0.8", "0.80"}
        for tenant in (tenant_id, demo):
            status = await reader.status(tenant)
            assert (status.used_tokens, status.limit_tokens) == (200_000, 1_000_000)
        overview = await platform.view.overview(platform.admin)
        assert overview.cost.tokens >= 200_000
        assert overview.accounts[TenantKind.COURTESY] >= 1
        assert TenantKind.DEMO not in overview.accounts

    asyncio.run(check())


@pytest.mark.req("RF-SA-05")
def test_las_paginas_de_cuentas_y_cambios_no_repiten_ni_se_dejan_filas(app_factory, platform):
    async def run() -> None:
        for _ in range(3):
            await create_account(app_factory)
        for days in range(100, 153):
            await platform.administer.change_setting(
                platform.author, PlatformSetting.GRACE_DAYS, str(days)
            )
        first = await platform.view.changes(platform.admin, after=None)
        second = await platform.view.changes(platform.admin, after=first.next)
        assert [c.new_value for c in first.items[:2]] == ["152", "151"]
        assert {c.admin_email for c in first.items} == {platform.email}
        ids = [c.id for c in (*first.items, *second.items)]
        assert len(ids) == len(set(ids))
        assert [c.new_value for c in second.items[:3]] == ["102", "101", "100"]

    asyncio.run(run())


@pytest.mark.req("RF-SA-02")
def test_el_worker_apunta_el_opus_nuevo_sin_tocar_el_modelo(app_factory, platform):
    async def run() -> None:
        before = await platform.view.settings()
        async with app_factory() as uow:
            await uow.platform.record_newest_opus("opus-de-prueba-9", CLOCK.now())
            await uow.commit()
        after = await platform.view.settings()
        assert after.opus_to_review == "opus-de-prueba-9"
        assert after.models_checked_at is not None
        assert (after.claude_model, after.models) == (before.claude_model, before.models)

    asyncio.run(run())


@pytest.mark.req("RF-SA-05")
@pytest.mark.parametrize(
    ("query", "index"),
    [
        (
            "SELECT * FROM platform_sessions WHERE token_hash = 'x'",
            "uq_platform_sessions_token_hash",
        ),
        (
            (
                "SELECT * FROM platform_audit_events e WHERE (e.occurred_at, e.id) < (now(), "
                "gen_random_uuid()) ORDER BY e.occurred_at DESC, e.id DESC LIMIT 51"
            ),
            "ix_platform_audit_events_occurred_at",
        ),
        (
            (
                "SELECT sum(input_tokens) FROM ai_usage WHERE "
                "tenant_id = '00000000-0000-0000-0000-000000000000' AND started_at >= now()"
            ),
            "ix_ai_usage_tenant_id_started_at",
        ),
        (
            (
                "SELECT model, sum(input_tokens) FROM ai_usage WHERE started_at >= now() "
                "AND model IS NOT NULL GROUP BY model"
            ),
            "ix_ai_usage_started_at",
        ),
        (
            (
                "SELECT id FROM tenants WHERE kind <> 'demo' AND (created_at, id) < (now(), "
                "gen_random_uuid()) ORDER BY created_at DESC, id DESC LIMIT 51"
            ),
            "ix_tenants_created_at_id",
        ),
        ("SELECT 1 FROM platform_allowed_emails WHERE email = 'x'", "uq_platform_allowed_emails"),
    ],
)
def test_las_consultas_de_la_zona_tienen_indice(database, query, index):
    """Con las tablas casi vacías se prefiere leerlas enteras y ordenar: se quita esa opción."""

    async def plan() -> str:
        engine = database.engine(OWNER_ROLE)
        async with engine.connect() as connection:
            driver = (await connection.get_raw_connection()).driver_connection
            for option in ("seqscan", "bitmapscan", "sort"):
                await driver.execute(f"SET enable_{option} = off")
            rows = await driver.fetch(f"EXPLAIN {query}")
        await engine.dispose()
        return "\n".join(row[0] for row in rows)

    shown = asyncio.run(plan())
    assert index in shown, shown
    assert "Sort" not in shown


def test_el_email_del_operador_se_normaliza(platform):
    found = asyncio.run(platform.operator.find_admin(EmailAddress.parse(platform.email.upper())))
    assert found == platform.admin.id
