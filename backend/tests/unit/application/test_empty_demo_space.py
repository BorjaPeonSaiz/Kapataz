"""Vaciar la demostración y borrar su carpeta, con la unidad de trabajo en memoria (ADR-039).

Lo que borra la función de la base de datos se prueba contra PostgreSQL en
``tests/integration/persistence/test_borrado_sql.py``. Aquí, el orden (primero
las filas, después la carpeta) y qué pasa si el disco falla.
"""

import asyncio
from uuid import uuid4

import pytest

from kapataz.application.errors import AccountInUseError
from kapataz.application.ports.file_storage import FileKey, FileNamespace
from kapataz.application.use_cases.empty_demo_space import EmptyDemoSpace
from kapataz.application.use_cases.purge_account_files import PurgeAccountFiles, PurgedFolders
from kapataz.domain.accounts.errors import DemoSpaceUnavailableError
from kapataz.domain.accounts.model import (
    AuthenticatedUser,
    SessionId,
    TenantId,
    UserId,
    demo_tenant_id,
)
from tests.billing_support import create_account
from tests.demo_support import add_demo_space
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.memory_uow import MemoryAccounts, MemoryUnitOfWorkFactory

pytestmark = pytest.mark.req("RF-CF-04")


def _file(tenant_id: TenantId) -> FileKey:
    return FileKey(tenant_id, FileNamespace.SOURCE_DOCUMENTS, uuid4())


class Scenario:
    def __init__(self) -> None:
        self.factory = MemoryUnitOfWorkFactory()
        self.storage = MemoryFileStorage()
        self.purge = PurgeAccountFiles(self.factory, self.storage)
        self.empty = EmptyDemoSpace(self.factory, self.purge)

    def account(self) -> tuple[TenantId, TenantId]:
        """Una cuenta con su demostración, y un fichero en cada una."""
        account = asyncio.run(create_account(self.factory))
        demo = asyncio.run(add_demo_space(self.factory, account))
        for tenant_id in (account, demo):
            self.storage.files[_file(tenant_id)] = b"%PDF"
        return account, demo

    def with_files(self) -> set[TenantId]:
        return {key.tenant_id for key in self.storage.files}


def _user(account: TenantId, *, inside: bool) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=UserId(uuid4()),
        tenant_id=demo_tenant_id(account) if inside else account,
        email="ana@example.com",
        session_id=SessionId(uuid4()),
        demo_of=account if inside else None,
    )


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize("inside", [True, False])
def test_borra_la_demostracion_de_la_cuenta_de_la_sesion_y_nada_mas(inside):
    s = Scenario()
    account, demo = s.account()
    other, other_demo = s.account()

    asyncio.run(s.empty.execute(_user(account, inside=inside)))

    assert set(s.factory.state.tenants) == {account, other, other_demo}
    assert s.with_files() == {account, other, other_demo}
    assert asyncio.run(s.purge.purge(demo)) is False


def test_sin_demostracion_no_hay_nada_que_vaciar():
    s = Scenario()
    account = asyncio.run(create_account(s.factory))
    before = s.factory.state.copy()

    with pytest.raises(DemoSpaceUnavailableError):
        asyncio.run(s.empty.execute(_user(account, inside=False)))

    assert s.factory.state == before


@pytest.mark.parametrize(("clashes", "emptied"), [(2, True), (3, False)])
def test_si_se_cruza_con_otra_escritura_lo_repite_hasta_tres_veces(monkeypatch, clashes, emptied):
    s = Scenario()
    account, demo = s.account()
    delete = MemoryAccounts.delete_account_data
    calls: list[TenantId] = []

    async def clash_first(self: MemoryAccounts, tenant_id: TenantId) -> None:
        calls.append(tenant_id)
        if len(calls) <= clashes:
            raise AccountInUseError
        await delete(self, tenant_id)

    monkeypatch.setattr(MemoryAccounts, "delete_account_data", clash_first)
    if emptied:
        asyncio.run(s.empty.execute(_user(account, inside=True)))
    else:
        with pytest.raises(AccountInUseError):
            asyncio.run(s.empty.execute(_user(account, inside=True)))

    assert calls == [demo] * 3
    assert (demo in s.factory.state.tenants) is not emptied
    assert (demo in s.with_files()) is not emptied


@pytest.mark.req("RNF-13")
def test_si_el_disco_falla_los_datos_ya_no_estan_y_el_worker_borra_la_carpeta(caplog):
    s = Scenario()
    account, demo = s.account()
    s.storage.fail_on_delete = True

    asyncio.run(s.empty.execute(_user(account, inside=True)))
    failed = asyncio.run(s.purge.execute())

    assert demo not in s.factory.state.tenants
    assert demo in s.with_files()
    assert failed == PurgedFolders(removed=0, failed=1)
    assert "carpeta_sin_borrar" in caplog.text
    assert str(demo) not in caplog.text

    s.storage.fail_on_delete = False
    assert asyncio.run(s.purge.execute()) == PurgedFolders(removed=1, failed=0)
    assert s.with_files() == {account}
    assert asyncio.run(s.purge.execute()) == PurgedFolders(removed=0, failed=0)


def test_una_carpeta_que_no_se_deja_borrar_no_detiene_a_las_demas(monkeypatch):
    s = Scenario()
    accounts = [s.account() for _ in range(3)]
    s.storage.fail_on_delete = True
    for account, _ in accounts:
        asyncio.run(s.empty.execute(_user(account, inside=True)))
    s.storage.fail_on_delete = False
    stubborn = accounts[0][1]
    delete_account = s.storage.delete_account

    async def refuse_one(tenant_id: TenantId) -> None:
        if tenant_id == stubborn:
            raise PermissionError(13, "Permiso denegado (simulado)")
        await delete_account(tenant_id)

    monkeypatch.setattr(s.storage, "delete_account", refuse_one)

    assert asyncio.run(s.purge.execute()) == PurgedFolders(removed=2, failed=1)
    assert s.with_files() == {account for account, _ in accounts} | {stubborn}
