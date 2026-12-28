"""El acceso contra PostgreSQL: contadores, enlaces y limpieza, también a la vez (ADR-025).

Las peticiones simultáneas van cada una por su conexión (``NullPool``): la única
coordinación posible es la de la base de datos.
"""

import asyncio
from collections import Counter
from collections.abc import Awaitable
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.use_cases.authenticate_session import AuthenticateSession
from kapataz.application.use_cases.purge_access_data import PurgeAccessData
from kapataz.application.use_cases.session_opening import LoggedIn
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import NotAuthenticatedError
from kapataz.domain.accounts.throttling import Attempts, ThrottleKey, ThrottleScope
from tests.access_support import KEYS, Access, new_email, new_ip
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.support import START, STRONG_PASSWORD

pytestmark = [pytest.mark.req("RF-AC-01"), pytest.mark.req("RF-AC-03"), pytest.mark.owasp("A07")]

WRONG = "contrasena-equivocada"


@pytest.fixture
def access(app_factory) -> Access:
    return Access(app_factory)


async def _together(*calls: Awaitable[object]) -> Counter[str]:
    """Cuántas acaban de cada manera: el nombre del error, o «bien»."""
    results = await asyncio.wait_for(asyncio.gather(*calls, return_exceptions=True), timeout=60)
    return Counter(type(r).__name__ if isinstance(r, BaseException) else "bien" for r in results)


def _counters(database, email: str) -> list[tuple[str, int]]:
    rows = run_sql(
        database,
        OWNER_ROLE,
        "SELECT scope, cardinality(attempts) FROM auth_throttles WHERE email_hash = :e ORDER BY 1",
        {"e": KEYS.email(email)},
    )
    return [tuple(row) for row in rows]


def test_muchos_intentos_a_la_vez_no_prueban_mas_contrasenas_de_la_cuenta(access, database):
    """El fallo se apunta antes de calcular: ni en paralelo se pasa de cinco."""
    email, ip = new_email(), new_ip()

    async def run() -> Counter[str]:
        return await _together(*(access.log_in.execute(email, WRONG, ip=ip) for _ in range(20)))

    assert asyncio.run(run()) == {"InvalidCredentialsError": 5, "TooManyAttemptsError": 15}
    assert access.hasher.verified == 5
    assert _counters(database, email) == [("login_email", 5), ("login_email_ip", 5)]


def test_entrar_fallar_y_pedir_enlaces_a_la_vez_no_se_bloquean_entre_si(access, database):
    emails, ips = [new_email() for _ in range(3)], [new_ip() for _ in range(3)]

    async def run() -> Counter[str]:
        for email in emails:
            await access.sign_up(email)
        calls: list[Awaitable[object]] = []
        for index in range(18):
            email, ip = emails[index % 3], ips[index // 3 % 3]
            password = STRONG_PASSWORD if index % 2 else WRONG
            calls.append(access.log_in.execute(email, password, ip=ip))
            if index < 6:
                calls.append(access.request_reset.execute(email, ip=ip))
        return await _together(*calls)

    # Nada de DBAPIError: un abrazo mortal saldría así.
    assert asyncio.run(run()) == {"bien": 15, "InvalidCredentialsError": 9}
    # Quitar los aciertos no se ha llevado ningún fallo: tres por email.
    for email in emails:
        assert dict(_counters(database, email))["login_email"] == 3


def test_el_cupo_de_emails_se_respeta_a_la_vez(access):
    email = new_email()

    async def run() -> int:
        await access.sign_up(email)
        await access.jobs.skip_queued()
        await asyncio.gather(*(access.request_reset.execute(email, ip=new_ip()) for _ in range(8)))
        access.email.sent.clear()
        for job in await access.jobs.take():
            await access.send.execute(*job)
        return len(access.email.sent)

    assert asyncio.run(run()) == 3


def test_recuperar_mientras_alguien_entra_con_ese_email_no_se_cruza(access, app_factory):
    """Peor caso: el borrado encuentra antes la fila de email e IP que la del email."""
    email_hash = KEYS.email(email := new_email())
    by_email = ThrottleKey(ThrottleScope.LOGIN_EMAIL, email_hash=email_hash)
    both = ThrottleKey(ThrottleScope.LOGIN_EMAIL_IP, email_hash=email_hash, ip_hash=uuid4().hex)

    async def recover() -> None:
        async with app_factory() as uow:
            for index_scan in ("enable_indexscan", "enable_bitmapscan"):
                await uow.auth_throttles._session.execute(text(f"SET LOCAL {index_scan} = off"))
            await access.throttle.clear_email(uow, email)
            await uow.commit()

    async def run() -> None:
        for key in (both, by_email):
            async with app_factory() as uow:
                await uow.auth_throttles.lock(key, START)
                await uow.auth_throttles.save(key, (START,), START)
                await uow.commit()
        async with app_factory() as uow:
            await uow.auth_throttles.lock(by_email, START)
            recovering = asyncio.create_task(recover())
            done, _ = await asyncio.wait({recovering}, timeout=0.5)
            assert not done
            await uow.auth_throttles.lock(both, START)
            await uow.commit()
        await asyncio.wait_for(recovering, timeout=10)

    asyncio.run(run())


def test_un_enlace_de_recuperacion_usado_a_la_vez_vale_una_vez(access):
    email = new_email()
    passwords = [f"contrasena-numero-{number}" for number in range(5)]

    async def run() -> tuple[Counter[str], Counter[str]]:
        await access.sign_up(email)
        first, second = await access.reset_token(email), await access.reset_token(email)
        tokens = [first, second, first, second, first]
        resets = await _together(
            *(access.reset.execute(t, p) for t, p in zip(tokens, passwords, strict=True))
        )
        entries = await _together(
            *(access.log_in.execute(email, password, ip=new_ip()) for password in passwords)
        )
        return resets, entries

    resets, entries = asyncio.run(run())
    assert resets == {"bien": 1, "InvalidVerificationLinkError": 4}
    assert entries == {"bien": 1, "InvalidCredentialsError": 4}


def test_dos_enlaces_del_mismo_email_a_la_vez_crean_una_sola_cuenta(access, database):
    email = new_email()

    async def run() -> Counter[str]:
        tokens = []
        await access.jobs.skip_queued()
        for _ in range(2):
            await access.register.execute(email, STRONG_PASSWORD, ip=new_ip())
            tokens.append(await access.token(AccountEmailKind.VERIFICATION))
        return await _together(
            *(access.verify.execute(token, STRONG_PASSWORD, ip=new_ip()) for token in tokens * 2)
        )

    assert asyncio.run(run()) == {"bien": 1, "InvalidVerificationLinkError": 3}
    users = run_sql(
        database, OWNER_ROLE, "SELECT count(*) FROM users WHERE email = :e", {"e": email}
    )
    assert users[0][0] == 1


def test_dos_cambios_de_contrasena_a_la_vez_solo_gana_uno_y_queda_una_sesion(access, app_factory):
    email = new_email()
    authenticate = AuthenticateSession(app_factory, access.clock)

    async def run() -> tuple[list[object], int]:
        await access.sign_up(email)
        issued = await access.enter(email)
        user = await authenticate.execute(issued.token)
        results = await asyncio.gather(
            *(
                access.change.execute(user, STRONG_PASSWORD, f"nueva-numero-{n}-larga", ip=new_ip())
                for n in range(4)
            ),
            return_exceptions=True,
        )
        alive = 0
        for token in [issued.token, *(r.session.token for r in results if isinstance(r, LoggedIn))]:
            try:
                await authenticate.execute(token)
            except NotAuthenticatedError:
                continue
            alive += 1
        return results, alive

    results, alive = asyncio.run(run())
    names = Counter(type(result).__name__ for result in results)
    assert names == {"LoggedIn": 1, "WrongCurrentPasswordError": 3}
    assert alive == 1


@pytest.mark.req("RNF-01")
def test_la_limpieza_borra_lo_viejo_con_el_rol_de_la_app_y_deja_lo_reciente(
    access, app_factory, database
):
    old, recent = new_email(), new_email()
    purge = PurgeAccessData(app_factory, access.clock)

    async def run() -> None:
        await access.sign_up(old)
        await access.reset_token(old)
        access.clock.advance(timedelta(hours=26))
        await access.sign_up(recent)
        await access.reset_token(recent)
        await purge.execute()

    asyncio.run(run())

    def left(email: str) -> tuple[int, int, int]:
        [row] = run_sql(
            database,
            OWNER_ROLE,
            "SELECT (SELECT count(*) FROM email_verifications WHERE email = :e), "
            "(SELECT count(*) FROM password_resets r JOIN users u ON u.id = r.user_id "
            " WHERE u.email = :e), "
            "(SELECT count(*) FROM auth_throttles WHERE email_hash = :h)",
            {"e": email, "h": KEYS.email(email)},
        )
        return tuple(row)

    assert left(old) == (0, 0, 0)
    # Los dos contadores: el de registro y el de recuperación.
    assert left(recent) == (1, 1, 2)
    # La cuenta, por supuesto, sigue.
    users = "SELECT count(*) FROM users WHERE email = :e"
    assert run_sql(database, OWNER_ROLE, users, {"e": old})[0][0] == 1


def test_la_limpieza_no_se_lleva_un_contador_en_uso(access, app_factory):
    """El contador viejo que alguien acaba de bloquear cuenta como tocado."""
    key = ThrottleKey(ThrottleScope.LOGIN_IP, ip_hash=uuid4().hex)
    later = START + timedelta(days=2)
    access.clock.advance(timedelta(days=2))
    purge = PurgeAccessData(app_factory, access.clock)

    async def run() -> Attempts:
        async with app_factory() as uow:
            await uow.auth_throttles.lock(key, START)
            await uow.auth_throttles.save(key, (START,), START)
            await uow.commit()
        async with app_factory() as uow:
            assert await uow.auth_throttles.lock(key, later) == (START,)
            # Se la salta sin esperar: no puede cruzarse con una entrada.
            await asyncio.wait_for(purge.execute(), timeout=10)
            await uow.auth_throttles.save(key, (START, later), later)
            await uow.commit()
        async with app_factory() as uow:
            return await uow.auth_throttles.lock(key, later)

    assert asyncio.run(run()) == (START, later)


def test_un_email_no_tiene_dos_usuarios_ni_con_mayusculas(access, app_factory):
    email = new_email()

    async def run() -> object:
        await access.sign_up(email.upper())
        async with app_factory() as uow:
            return await uow.accounts.get_user_by_email(EmailAddress.parse(email))

    assert asyncio.run(run()) is not None


def test_recuperar_y_verificar_solo_tocan_lo_de_esa_persona(access, database):
    """Son tablas globales, sin RLS: lo único que separa a dos personas es el ``WHERE``."""
    ana, luis, eva = new_email(), new_email(), new_email()

    async def run() -> None:
        # Eva se registra y no verifica. Ana y Luis entran, y los dos piden un enlace.
        await access.register.execute(eva, STRONG_PASSWORD, ip=new_ip())
        for email in (luis, ana):
            await access.sign_up(email)
            await access.log_in.execute(email, STRONG_PASSWORD, ip=new_ip())
        await access.reset_token(luis)
        await access.reset.execute(await access.reset_token(ana), "otra-contrasena-bien-larga")

    asyncio.run(run())

    def alive(email: str) -> tuple[int, ...]:
        """Sesiones, enlaces de recuperación y registros que siguen valiendo."""
        [row] = run_sql(
            database,
            OWNER_ROLE,
            "SELECT (SELECT count(*) FROM sessions s JOIN users u ON u.id = s.user_id "
            " WHERE u.email = :e AND s.revoked_at IS NULL), "
            "(SELECT count(*) FROM password_resets r JOIN users u ON u.id = r.user_id "
            " WHERE u.email = :e AND r.used_at IS NULL), "
            "(SELECT count(*) FROM email_verifications WHERE email = :e AND used_at IS NULL)",
            {"e": email},
        )
        return tuple(row)

    assert alive(ana) == (0, 0, 0)
    assert alive(luis) == (1, 1, 0)
    assert alive(eva) == (0, 0, 1)
