"""Cargar los datos de ejemplo por la API (RF-CF-04, RN-13, ``docs/11`` §7, ADR-024).

Con los datos que lleva la app y los PDF de ``samples/``. Lo que no puede pasar:
quedarse con una demostración a medias, entrar en ella o tocar otra cuenta.
"""

import asyncio
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest

from kapataz.application.errors import AccountInUseError
from kapataz.application.use_cases.demo_space import (
    MAX_CONCURRENT_DEMO_LOADS,
    MAX_DEMO_LOADS_PER_MINUTE,
    DemoContent,
    DemoTrade,
)
from kapataz.application.use_cases.demo_space_billing import DemoBiller
from kapataz.application.use_cases.empty_demo_space import EmptyDemoSpace
from kapataz.application.use_cases.set_up_demo_space import SetUpDemoSpace
from kapataz.domain.accounts.errors import DemoSpaceBeingLoadedError
from kapataz.domain.accounts.model import (
    DEMO_LOAD_TIMEOUT,
    AuthenticatedUser,
    SessionId,
    TenantId,
    UserId,
    demo_tenant_id,
)
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.demo.packaged import PackagedDemoDataset
from tests.demo_support import add_demo_space, enter_demo
from tests.documents_api_support import log_in, switch_to
from tests.fakes.fiscal import FakeBillingRecordSubmission
from tests.fakes.memory_uow import MemoryAccounts, MemoryUnitOfWorkFactory
from tests.support import Harness, harness, make_settings

pytestmark = [pytest.mark.req("RF-CF-04"), pytest.mark.req("RN-13")]

EMAIL = "ana@example.com"
SPACE = "/api/auth/space"
SECRET = "Cliente Muy Secreto 12345678Z"


def _load(h: Harness, trade: str = "electricista") -> Any:
    return h.post(SPACE, {"trade": trade})


def _assert_problem(response: Any, status: int, slug: str) -> None:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["type"] == f"/problemas/{slug}"


def _someone() -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=UserId(uuid4()),
        tenant_id=TenantId(uuid4()),
        email=EMAIL,
        session_id=SessionId(uuid4()),
    )


def _nothing_left(h: Harness, account: TenantId) -> None:
    """Ni la demostración ni un fichero suyo: solo la cuenta, y se puede volver a cargar."""
    assert demo_tenant_id(account) not in h.memory_uow.state.tenants
    assert h.memory_storage.files == {}
    me = h.client.get("/api/auth/me").json()
    assert (me["space"], me["demo_available"]) == ("own", False)


@pytest.mark.req("RN-10")
@pytest.mark.req("RN-14")
@pytest.mark.parametrize("trade", [trade.value for trade in DemoTrade])
def test_carga_todo_y_despues_se_entra_sin_mezclar_nada_con_la_cuenta(trade):
    with harness() as h:
        account = log_in(h, EMAIL)
        loaded = _load(h, trade)
        own_customers = h.client.get("/api/customers").json()["items"]
        entered = h.put(SPACE, {"space": "demo"})
        h.space = "demo"
        invoices = h.client.get("/api/invoices").json()["items"]
        state = h.memory_uow.state

    assert loaded.status_code == 200, loaded.text
    # Cargar no entra: eso lo hace PUT.
    assert (loaded.json()["space"], loaded.json()["demo_available"]) == ("own", True)
    assert own_customers == []
    assert (entered.json()["space"], entered.json()["can_issue"]) == ("demo", True)
    assert sorted(item["number"] for item in invoices) == [f"FK-2026-000{n}" for n in range(1, 5)]
    demo = demo_tenant_id(account)
    assert state.tenants[demo].demo_loading_since is None
    kinds = Counter(
        document.extraction.kind
        for document in state.documents.values()
        if document.id in state.purchases and document.extraction is not None
    )
    assert kinds[DocumentKind.SUPPLIER_OFFER] == 4
    assert sum(kinds.values()) == 6
    assert state.payments
    for rows in (state.customers, state.documents, state.invoices, state.quotes, state.suppliers):
        assert {row.tenant_id for row in rows.values()} == {demo}
    assert {key.tenant_id for key in h.memory_storage.files} == {demo}


def test_con_la_demostracion_cargada_no_se_repite_y_al_vaciarla_se_elige_otro_oficio():
    with harness() as h:
        account = log_in(h, EMAIL)
        assert _load(h).status_code == 200
        before = h.memory_uow.state.copy()
        again = _load(h, "albanil")
        unchanged = h.memory_uow.state.professionals == before.professionals
        first = h.memory_uow.state.professionals[demo_tenant_id(account)]
        assert h.delete(SPACE).status_code == 200
        _nothing_left(h, account)
        other_trade = _load(h, "albanil")
        second = h.memory_uow.state.professionals[demo_tenant_id(account)]

    _assert_problem(again, 409, "espacio-de-demostracion-ya-existe")
    assert unchanged
    assert other_trade.status_code == 200, other_trade.text
    assert first.name != second.name


def test_a_medio_cargar_no_se_entra_ni_se_repite_y_abandonada_la_vacia_la_siguiente_carga():
    with harness() as h:
        account = log_in(h, EMAIL)
        demo = asyncio.run(add_demo_space(h.uow_factory, account))
        tenants = h.memory_uow.state.tenants
        tenants[demo] = replace(tenants[demo], demo_loading_since=h.clock.now())
        me = h.client.get("/api/auth/me").json()
        enter = h.put(SPACE, {"space": "demo"})
        meanwhile = _load(h)
        # El servidor se paró a medias y nadie la terminó.
        h.clock.advance(DEMO_LOAD_TIMEOUT)
        assert h.log_in(EMAIL).status_code == 204
        after = _load(h)
        entered = h.put(SPACE, {"space": "demo"})

    assert me["demo_available"] is False
    _assert_problem(enter, 404, "demostracion-no-disponible")
    _assert_problem(meanwhile, 409, "demostracion-cargandose")
    assert after.status_code == 200, after.text
    assert entered.status_code == 200


def _fail_when_billing(monkeypatch: pytest.MonkeyPatch, *, before: int = 1) -> None:
    """La emisión número ``before`` + 1 falla: el contenido ya está guardado."""
    issue = DemoBiller._issue
    calls = []

    async def failing(self: DemoBiller, *args: Any) -> None:
        calls.append(args)
        if len(calls) > before:
            raise RuntimeError(SECRET)
        await issue(self, *args)

    monkeypatch.setattr(DemoBiller, "_issue", failing)


@pytest.mark.req("RNF-13")
def test_si_falla_a_medias_la_vacia_y_se_puede_repetir(monkeypatch, caplog):
    with harness() as h:
        account = log_in(h, EMAIL)
        h.post("/api/customers", {"name": "Cliente Real"})
        with monkeypatch.context() as patched:
            _fail_when_billing(patched)
            failed = _load(h)
        _nothing_left(h, account)
        mine = [item["name"] for item in h.client.get("/api/customers").json()["items"]]
        again = _load(h)

    _assert_problem(failed, 503, "demostracion-no-cargada")
    assert mine == ["Cliente Real"]
    assert again.status_code == 200, again.text
    # Del error solo queda el tipo: su texto puede llevar datos.
    assert "RuntimeError" in caplog.text
    assert SECRET not in caplog.text
    assert SECRET not in failed.text


def test_sin_los_pdf_de_ejemplo_no_carga_nada(tmp_path):
    with harness(make_settings(demo_files_dir=tmp_path)) as h:
        account = log_in(h, EMAIL)
        failed = _load(h)
        _nothing_left(h, account)

    _assert_problem(failed, 503, "demostracion-no-cargada")


def test_si_tampoco_se_puede_vaciar_nadie_entra_y_la_recoge_la_siguiente(monkeypatch):
    async def always_in_use(self: MemoryAccounts, tenant_id: TenantId) -> None:
        raise AccountInUseError

    with harness() as h:
        log_in(h, EMAIL)
        with monkeypatch.context() as patched:
            _fail_when_billing(patched)
            patched.setattr(MemoryAccounts, "delete_account_data", always_in_use)
            failed = _load(h)
        enter = h.put(SPACE, {"space": "demo"})
        h.clock.advance(DEMO_LOAD_TIMEOUT)
        assert h.log_in(EMAIL).status_code == 204
        again = _load(h)

    _assert_problem(failed, 503, "demostracion-no-cargada")
    _assert_problem(enter, 404, "demostracion-no-disponible")
    assert again.status_code == 200, again.text


def _while_loading(
    monkeypatch: pytest.MonkeyPatch, then: Callable[[MemoryUnitOfWorkFactory], None], h: Harness
) -> None:
    """Hace algo justo después de emitir, antes de dar la carga por terminada."""
    bill = DemoBiller.bill

    async def bill_and_then(self: DemoBiller, *args: Any) -> None:
        await bill(self, *args)
        then(h.memory_uow)

    monkeypatch.setattr(DemoBiller, "bill", bill_and_then)


def test_si_otra_carga_ocupa_su_sitio_no_la_da_por_buena_ni_la_vacia(monkeypatch):
    """Tardó más del plazo: otra petición la vació y empezó la suya, con el mismo id."""
    with harness() as h:
        demo = demo_tenant_id(log_in(h, EMAIL))
        since = h.clock.now() + DEMO_LOAD_TIMEOUT

        def replaced(factory: MemoryUnitOfWorkFactory) -> None:
            tenants = factory.state.tenants
            tenants[demo] = replace(tenants[demo], demo_loading_since=since)

        _while_loading(monkeypatch, replaced, h)
        response = _load(h)
        left = h.memory_uow.state.tenants[demo]

    _assert_problem(response, 503, "demostracion-no-cargada")
    assert left.demo_loading_since == since


def test_dos_cargas_a_la_vez_la_que_llega_tarde_no_toca_la_otra(monkeypatch):
    content = PackagedDemoDataset.content
    with harness() as h:
        account = log_in(h, EMAIL)

        def other_wins(
            self: PackagedDemoDataset, trade: DemoTrade, tenant_id: TenantId
        ) -> DemoContent:
            asyncio.run(add_demo_space(h.uow_factory, account))
            return content(self, trade, tenant_id)

        monkeypatch.setattr(PackagedDemoDataset, "content", other_wins)
        response = _load(h)
        tenants = set(h.memory_uow.state.tenants)
        customers = dict(h.memory_uow.state.customers)

    _assert_problem(response, 409, "demostracion-cargandose")
    assert demo_tenant_id(account) in tenants
    assert customers == {}


@pytest.mark.req("RN-12")
def test_sin_suscripcion_activa_no_se_carga():
    with harness() as h:
        account = log_in(h, EMAIL)
        h.subscriptions.deactivate(account)
        response = _load(h)
        _nothing_left(h, account)

    _assert_problem(response, 403, "suscripcion-inactiva")


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_exige_sesion_y_csrf_y_nunca_carga_en_otra_cuenta():
    with harness() as h:
        without_session = _load(h)
        other = log_in(h, "otra@example.com")
        mine = switch_to(h, EMAIL)
        without_csrf = h.client.post(SPACE, json={"trade": "albanil"})
        with_id = h.post(SPACE, {"trade": "albanil", "tenant_id": str(other)})
        unknown = h.post(SPACE, {"trade": "../albanil"})
        before = set(h.memory_uow.state.tenants)
        assert _load(h).status_code == 200
        after = set(h.memory_uow.state.tenants)

    _assert_problem(without_session, 401, "no-autenticado")
    _assert_problem(without_csrf, 403, "csrf-no-valido")
    assert (with_id.status_code, unknown.status_code) == (422, 422)
    assert after - before == {demo_tenant_id(mine)}


@pytest.mark.req("RN-10")
def test_desde_dentro_o_con_la_pestana_vieja_no_se_carga_nada():
    with harness() as h:
        enter_demo(h, log_in(h, EMAIL))
        inside = _load(h)
        h.space = "own"
        stale = _load(h)
        customers = dict(h.memory_uow.state.customers)

    _assert_problem(inside, 409, "espacio-de-demostracion-ya-existe")
    _assert_problem(stale, 409, "espacio-cambiado")
    assert customers == {}


def test_si_otra_peticion_recoge_antes_la_abandonada_no_borra_su_carga(monkeypatch):
    """Dos pestañas sobre una carga abandonada: la que llega tarde ve la carga nueva de la otra."""
    empty = EmptyDemoSpace.execute
    with harness() as h:
        demo = asyncio.run(add_demo_space(h.uow_factory, log_in(h, EMAIL)))
        tenants = h.memory_uow.state.tenants
        tenants[demo] = replace(tenants[demo], demo_loading_since=h.clock.now() - DEMO_LOAD_TIMEOUT)

        async def other_was_first(self: EmptyDemoSpace, user: Any, **kwargs: Any) -> None:
            current = h.memory_uow.state.tenants
            current[demo] = replace(current[demo], demo_loading_since=h.clock.now())
            await empty(self, user, **kwargs)

        monkeypatch.setattr(EmptyDemoSpace, "execute", other_was_first)
        response = _load(h)
        left = h.memory_uow.state.tenants[demo]

    _assert_problem(response, 409, "demostracion-cargandose")
    assert left.demo_loading_since == h.clock.now()


@pytest.mark.owasp("A04")
def test_cada_usuario_tiene_un_ritmo_de_cargas():
    with harness() as h:
        log_in(h, "otra@example.com")
        tries = [_load(h).status_code for _ in range(MAX_DEMO_LOADS_PER_MINUTE)]
        limited = _load(h)
        switch_to(h, EMAIL)
        someone_else = _load(h)

    assert tries == [200, *[409] * (MAX_DEMO_LOADS_PER_MINUTE - 1)]
    _assert_problem(limited, 429, "demasiadas-peticiones")
    assert int(limited.headers["Retry-After"]) >= 1
    assert someone_else.status_code == 200


@pytest.mark.req("RN-F-07")
def test_lo_emitido_al_cargar_nunca_va_al_envio_de_verdad():
    submission = FakeBillingRecordSubmission()
    with harness(billing_submission=submission) as h:
        log_in(h, EMAIL)
        assert _load(h).status_code == 200
        issued = len(h.memory_uow.state.invoices)

    assert issued == 4
    assert submission.submitted == []


@pytest.mark.owasp("A04")
def test_una_carga_a_la_vez_por_cuenta_y_pocas_en_total(monkeypatch):
    """Las que no caben esperan antes de abrir nada en la base de datos."""
    running: list[int] = [0, 0]

    async def slow(self: SetUpDemoSpace, *_args: Any) -> None:
        running[0] += 1
        running[1] = max(running)
        await asyncio.sleep(0.02)
        running[0] -= 1

    monkeypatch.setattr(SetUpDemoSpace, "_set_up", slow)
    with harness() as h:
        load = h.app.state.services.set_up_demo_space
    users = [_someone() for _ in range(MAX_CONCURRENT_DEMO_LOADS + 2)]

    async def all_at_once() -> list[BaseException | None]:
        tries = [load.execute(user, DemoTrade.ELECTRICIAN) for user in [*users, users[0]]]
        return await asyncio.gather(*tries, return_exceptions=True)

    *first, repeated = asyncio.run(all_at_once())

    assert first == [None] * len(users)
    assert isinstance(repeated, DemoSpaceBeingLoadedError)
    assert running == [0, MAX_CONCURRENT_DEMO_LOADS]
    # Al terminar, la cuenta puede volver a cargar.
    asyncio.run(load.execute(users[0], DemoTrade.ELECTRICIAN))
