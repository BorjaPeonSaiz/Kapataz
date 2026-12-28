"""El envío de los emails de la cuenta y las carreras del acceso, en memoria (ADR-025, F-03)."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest

from kapataz.application.ports.email import AccountEmailKind, EmailDeliveryError
from kapataz.application.use_cases.authenticate_session import AuthenticateSession
from kapataz.domain.accounts.errors import (
    InvalidCredentialsError,
    InvalidVerificationLinkError,
    WrongCurrentPasswordError,
)
from kapataz.domain.accounts.model import AuthenticatedUser
from kapataz.domain.accounts.tokens import hash_token
from tests.access_support import Access, new_ip
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import STRONG_PASSWORD

pytestmark = [pytest.mark.req("RF-AC-03"), pytest.mark.owasp("A07")]

EMAIL = "ana@example.com"
NEW = "otra-contrasena-bien-larga"


@pytest.fixture
def factory() -> MemoryUnitOfWorkFactory:
    return MemoryUnitOfWorkFactory()


@pytest.fixture
def access(factory) -> Access:
    return Access(factory)


def test_si_el_envio_se_repite_vale_el_ultimo_enlace_de_esa_peticion(access):
    async def run() -> tuple[str, str]:
        await access.sign_up(EMAIL)
        await access.request_reset.execute(EMAIL, ip=new_ip())
        [(kind, reference)] = await access.jobs.take()
        assert await access.send.execute(kind, reference)
        first = access.email.sent[-1].url.split("token=")[1]
        assert await access.send.execute(kind, reference)
        second = access.email.sent[-1].url.split("token=")[1]
        with pytest.raises(InvalidVerificationLinkError):
            await access.reset.execute(first, NEW)
        await access.reset.execute(second, NEW)
        # Usado, el reintento ya no envía nada.
        assert not await access.send.execute(kind, reference)
        return first, second

    first, second = asyncio.run(run())
    assert first != second


def test_el_resumen_se_guarda_antes_de_que_salga_el_enlace(access, factory):
    """Al revés, un enlace podría llegar sin que el servidor lo conozca."""
    stored: list[str | None] = []

    class Failing:
        async def send_password_reset(self, to, url):
            [(_, token_hash)] = factory.state.password_resets.values()
            stored.append(token_hash)
            assert token_hash == hash_token(url.split("token=")[1])
            raise EmailDeliveryError("caído")

    async def run() -> None:
        await access.sign_up(EMAIL)
        await access.request_reset.execute(EMAIL, ip=new_ip())
        [job] = await access.jobs.take()
        access.send._email = Failing()
        with pytest.raises(EmailDeliveryError):
            await access.send.execute(*job)

    asyncio.run(run())
    assert len(stored) == 1


@pytest.mark.req("RF-AC-01")
def test_no_envia_nada_de_una_peticion_caducada_ni_de_una_que_no_existe(access):
    async def run() -> list[bool]:
        await access.sign_up(EMAIL)
        await access.request_reset.execute(EMAIL, ip=new_ip())
        await access.register.execute("luis@example.com", STRONG_PASSWORD, ip=new_ip())
        jobs = await access.jobs.take()
        assert len(jobs) == 2
        access.email.sent.clear()
        access.clock.advance(timedelta(days=1))
        late = [await access.send.execute(*job) for job in jobs]
        return late + [await access.send.execute(kind, uuid4()) for kind in AccountEmailKind]

    assert asyncio.run(run()) == [False] * 5
    assert access.email.sent == []


async def _user(access: Access, factory) -> AuthenticatedUser:
    issued = await access.log_in.execute(EMAIL, STRONG_PASSWORD, ip=new_ip())
    return await AuthenticateSession(factory, access.clock).execute(issued.token)


def test_una_entrada_a_medias_no_sobrevive_a_un_cambio_de_contrasena(access, factory):
    """La contraseña cambia mientras se comprueba la anterior: no nace ninguna sesión."""

    async def run() -> None:
        await access.sign_up(EMAIL)
        token = await access.reset_token(EMAIL)
        access.hasher.before_answer = lambda: access.reset.execute(token, NEW)
        with pytest.raises(InvalidCredentialsError):
            await access.log_in.execute(EMAIL, STRONG_PASSWORD, ip=new_ip())

    asyncio.run(run())
    assert factory.state.sessions == {}


def test_un_cambio_a_medias_no_pisa_la_contrasena_recien_recuperada(access, factory):
    """Quien robó la sesión no puede deshacer la recuperación de la dueña."""

    async def run() -> None:
        await access.sign_up(EMAIL)
        user = await _user(access, factory)
        token = await access.reset_token(EMAIL)
        access.hasher.before_answer = lambda: access.reset.execute(token, NEW)
        with pytest.raises(WrongCurrentPasswordError):
            await access.change.execute(user, STRONG_PASSWORD, "la-del-intruso-larga", ip=new_ip())
        await access.log_in.execute(EMAIL, NEW, ip=new_ip())

    asyncio.run(run())
    assert [s.revoked_at is None for s, _ in factory.state.sessions.values()].count(True) == 1
