"""CLI kapataz-admin create-user: cuenta de cortesía ya verificada (RN-13, RF-SA-04)."""

import io
from typing import TYPE_CHECKING, cast

import pytest

from kapataz import admin_cli
from kapataz.application.use_cases.admin.create_courtesy_account import CreateCourtesyAccount
from kapataz.bootstrap import AdminContainer
from kapataz.infrastructure.clock import FrozenClock
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import START, STRONG_PASSWORD, fast_hasher, harness, make_settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


class _NoEngine:
    async def dispose(self) -> None:
        return None


@pytest.fixture
def memory(monkeypatch):
    factory = MemoryUnitOfWorkFactory()

    def fake_container(_settings):
        use_case = CreateCourtesyAccount(factory, fast_hasher(), FrozenClock(START))
        return AdminContainer(
            create_courtesy_account=use_case, engine=cast("AsyncEngine", _NoEngine())
        )

    monkeypatch.setattr(admin_cli, "build_admin_container", fake_container)
    monkeypatch.setattr(admin_cli, "Settings", lambda: make_settings(registration_open=False))
    monkeypatch.setattr(admin_cli, "configure_logging", lambda: None)
    return factory


@pytest.mark.req("RN-13")
@pytest.mark.req("RF-SA-04")
def test_crea_cuenta_verificada_que_puede_iniciar_sesion(memory, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(STRONG_PASSWORD + "\n"))

    code = admin_cli.main(["create-user", "--email", "Cortesia@Example.com"])

    assert code == 0
    assert "user_id=" in capsys.readouterr().out
    # Con el registro cerrado, la cuenta creada por la CLI entra sin verificar email.
    with harness(make_settings(registration_open=False), uow_factory=memory) as h:
        assert h.log_in("cortesia@example.com").status_code == 204


@pytest.mark.req("RF-SA-04")
def test_rechaza_email_repetido_y_contrasena_corta(memory, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(STRONG_PASSWORD + "\n"))
    assert admin_cli.main(["create-user", "--email", "ana@example.com"]) == 0

    monkeypatch.setattr("sys.stdin", io.StringIO(STRONG_PASSWORD + "\n"))
    assert admin_cli.main(["create-user", "--email", "ana@example.com"]) == 1

    monkeypatch.setattr("sys.stdin", io.StringIO("corta\n"))
    assert admin_cli.main(["create-user", "--email", "luis@example.com"]) == 1
    assert "No se ha creado la cuenta" in capsys.readouterr().err
