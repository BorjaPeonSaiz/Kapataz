"""Cargar y vaciar la demostración desde la app contra PostgreSQL, con RLS (RF-CF-04, 0039)."""

import asyncio
from uuid import UUID, uuid4

import pytest

from kapataz.application.errors import DemoLoadFailedError
from kapataz.application.use_cases.demo_space import DemoTrade
from kapataz.application.use_cases.demo_space_billing import DemoBiller
from kapataz.application.use_cases.empty_demo_space import EmptyDemoSpace
from kapataz.application.use_cases.load_demo_space import LoadDemoSpace
from kapataz.application.use_cases.purchases.get_cost_price import GetCostPrice
from kapataz.application.use_cases.purge_account_files import PurgeAccountFiles
from kapataz.application.use_cases.set_up_demo_space import SetUpDemoSpace
from kapataz.bootstrap import build_system_info
from kapataz.domain.accounts.errors import (
    DemoSpaceAlreadyExistsError,
    DemoSpaceBeingEmptiedError,
    DemoSpaceBeingLoadedError,
)
from kapataz.domain.accounts.model import (
    AuthenticatedUser,
    SessionId,
    TenantId,
    UserId,
    demo_tenant_id,
)
from kapataz.infrastructure.clock import SystemClock
from kapataz.infrastructure.demo.packaged import PackagedDemoDataset
from kapataz.infrastructure.fiscal.null_submission import NullBillingRecordSubmission
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage
from tests.billing_support import add_account_user, create_account
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt
from tests.support import DEMO_FILES_DIR, make_settings

pytestmark = pytest.mark.req("RF-CF-04")

CHECK_VIOLATION = "23514"


def _use_case(factory, storage) -> SetUpDemoSpace:
    clock, subscriptions = SystemClock(), FakeSubscriptions()
    return SetUpDemoSpace(
        factory,
        clock,
        subscriptions,
        PackagedDemoDataset(DEMO_FILES_DIR),
        LoadDemoSpace(factory, clock, storage=storage),
        DemoBiller(
            uow_factory=factory,
            subscriptions=subscriptions,
            submission=NullBillingRecordSubmission(),
            system=build_system_info(make_settings()),
        ),
        EmptyDemoSpace(factory, PurgeAccountFiles(factory, storage)),
    )


def _user(factory) -> AuthenticatedUser:
    account = asyncio.run(create_account(factory))
    return AuthenticatedUser(
        user_id=UserId(asyncio.run(add_account_user(factory, account))),
        tenant_id=TenantId(account),
        email="ana@example.com",
        session_id=SessionId(uuid4()),
    )


def _counts(database, tenant: UUID) -> dict[str, int]:
    return {
        table: run_sql(database, APP_ROLE, f"SELECT count(*) FROM {table}", tenant_id=tenant)[0][0]
        for table in ("customers", "quotes", "invoices", "payments", "purchase_documents")
    }


def _loading(database, tenant: UUID) -> list[tuple[object, ...]]:
    query = "SELECT demo_loading_since IS NOT NULL FROM tenants WHERE id = :id"
    return [tuple(row) for row in run_sql(database, OWNER_ROLE, query, {"id": tenant})]


def _files(folder) -> list[object]:
    return [path for path in folder.rglob("*") if path.is_file()]


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize("trade", list(DemoTrade))
def test_carga_entera_con_sus_ofertas_y_solo_en_su_demostracion(
    app_factory, database, tmp_path, trade
):
    user, other = _user(app_factory), _user(app_factory)

    asyncio.run(_use_case(app_factory, LocalFileStorage(tmp_path)).execute(user, trade))

    demo = demo_tenant_id(user.tenant_id)
    assert _loading(database, demo) == [(False,)]
    counts = _counts(database, demo)
    assert (counts["invoices"], counts["purchase_documents"]) == (4, 6)
    assert min(counts.values()) > 0
    offers = "SELECT count(*) FROM purchase_documents WHERE kind = 'offer'"
    assert run_sql(database, APP_ROLE, offers, tenant_id=demo) == [(4,)]
    for account in (user.tenant_id, other.tenant_id):
        assert set(_counts(database, account).values()) == {0}
    assert _loading(database, demo_tenant_id(other.tenant_id)) == []


@pytest.mark.req("RN-F-02")
def test_si_falla_con_facturas_ya_emitidas_no_queda_ni_una_fila_ni_un_fichero(
    app_factory, database, tmp_path, monkeypatch
):
    """Lo emitido está protegido: lo borra la función de la 0038, y se puede repetir."""
    user = _user(app_factory)
    demo = demo_tenant_id(user.tenant_id)
    load = _use_case(app_factory, LocalFileStorage(tmp_path))
    bill = DemoBiller.bill
    issued: list[int] = []

    async def fails_at_the_end(self: DemoBiller, *args) -> None:
        await bill(self, *args)
        issued.append(1)
        raise RuntimeError("sin conexión")

    with monkeypatch.context() as patched:
        patched.setattr(DemoBiller, "bill", fails_at_the_end)
        with pytest.raises(DemoLoadFailedError):
            asyncio.run(load.execute(user, DemoTrade.ELECTRICIAN))

    assert issued == [1]
    assert _loading(database, demo) == []
    assert set(_counts(database, demo).values()) == {0}
    assert _files(tmp_path) == []

    asyncio.run(load.execute(user, DemoTrade.BRICKLAYER))
    assert _loading(database, demo) == [(False,)]


def test_dos_cargas_a_la_vez_dejan_una_entera(app_factory, database, tmp_path):
    user = _user(app_factory)
    # Dos instancias: la guarda es la de la base de datos, no la de la memoria del proceso.
    load, other = (_use_case(app_factory, LocalFileStorage(tmp_path)) for _ in range(2))

    async def both() -> tuple[object, ...]:
        return await asyncio.gather(
            load.execute(user, DemoTrade.ELECTRICIAN),
            other.execute(user, DemoTrade.BRICKLAYER),
            return_exceptions=True,
        )

    results = asyncio.run(both())

    assert results.count(None) == 1
    [error] = [r for r in results if r is not None]
    assert isinstance(error, DemoSpaceBeingLoadedError | DemoSpaceAlreadyExistsError)
    demo = demo_tenant_id(user.tenant_id)
    assert _loading(database, demo) == [(False,)]
    assert _counts(database, demo)["invoices"] == 4


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_la_marca_solo_se_escribe_en_la_demostracion_fijada(app_factory, database, tmp_path):
    user, other = _user(app_factory), _user(app_factory)
    load = _use_case(app_factory, LocalFileStorage(tmp_path))
    asyncio.run(load.execute(user, DemoTrade.ELECTRICIAN))
    demo = demo_tenant_id(user.tenant_id)
    mark = "UPDATE tenants SET demo_loading_since = now() WHERE id = :id"

    # Desde otra cuenta no se ve la fila: no cambia ninguna.
    run_sql(database, APP_ROLE, mark, {"id": demo}, tenant_id=other.tenant_id)
    assert _loading(database, demo) == [(False,)]
    # Una cuenta normal no puede estar a medio cargar.
    rejection = attempt(
        database, APP_ROLE, [(mark, {"id": user.tenant_id})], tenant_id=user.tenant_id
    )
    assert rejection is not None
    assert rejection.sqlstate == CHECK_VIOLATION


def test_dos_que_recogen_a_la_vez_una_abandonada_dejan_una_entera(app_factory, database, tmp_path):
    user = _user(app_factory)
    # Dos instancias: la guarda es la de la base de datos, no la de la memoria del proceso.
    load, other = (_use_case(app_factory, LocalFileStorage(tmp_path)) for _ in range(2))
    asyncio.run(load.execute(user, DemoTrade.ELECTRICIAN))
    demo = demo_tenant_id(user.tenant_id)
    old = "UPDATE tenants SET demo_loading_since = now() - interval '1 hour' WHERE id = :id"
    run_sql(database, OWNER_ROLE, old, {"id": demo})

    async def both() -> tuple[object, ...]:
        return await asyncio.gather(
            load.execute(user, DemoTrade.ELECTRICIAN),
            other.execute(user, DemoTrade.BRICKLAYER),
            return_exceptions=True,
        )

    results = asyncio.run(both())

    assert results.count(None) == 1
    [error] = [r for r in results if r is not None]
    # Nunca «no hay datos de ejemplo»: los está cargando la otra.
    assert isinstance(
        error, DemoSpaceBeingLoadedError | DemoSpaceAlreadyExistsError | DemoSpaceBeingEmptiedError
    )
    assert _loading(database, demo) == [(False,)]
    assert _counts(database, demo)["invoices"] == 4


@pytest.mark.req("RF-CM-04")
@pytest.mark.req("RN-15")
def test_el_precio_de_coste_de_la_demostracion_ensena_lo_ofertado(app_factory, database, tmp_path):
    user = _user(app_factory)
    storage = LocalFileStorage(tmp_path)
    asyncio.run(_use_case(app_factory, storage).execute(user, DemoTrade.ELECTRICIAN))
    demo = demo_tenant_id(user.tenant_id)
    offered = run_sql(
        database,
        APP_ROLE,
        "SELECT l.description, p.id FROM purchase_lines l "
        "JOIN purchase_documents p ON p.id = l.purchase_document_id WHERE p.kind = 'offer'",
        tenant_id=demo,
    )
    assert offered

    result = asyncio.run(GetCostPrice(app_factory).execute(demo, offered[0][0]))

    assert {item.ref.purchase_id for item in result.prices} & {row[1] for row in offered}
