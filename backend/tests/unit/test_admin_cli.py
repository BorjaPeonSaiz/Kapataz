"""CLI kapataz-admin: create-user (RN-13, RF-SA-04), reindex (ADR-007) y verify-billing-chain."""

import asyncio
import dataclasses
import io
from typing import TYPE_CHECKING, cast
from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy.exc import IntegrityError

from kapataz import admin_cli
from kapataz.application.use_cases.admin.forget_former_data import ForgetFormerData
from kapataz.application.use_cases.admin.platform_admins import SetUpPlatformAdmin
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.admin.verify_billing_chain import VerifyBillingChain
from kapataz.application.use_cases.platform.administer import AdministerPlatform
from kapataz.application.use_cases.platform.overview import ViewPlatform
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.bootstrap import AdminContainer, OperatorContainer
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.former_data import FormerDataKind, FormerDatum
from kapataz.domain.purchases.ids import SupplierId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from tests.access_support import CODES, totp_code
from tests.billing_support import DirectIssue, add_customer, create_account, issuable_drafts
from tests.documents_support import add_approved
from tests.fakes.memory_platform import MemoryPlatformOperator
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.second_factor_support import activate, password_step
from tests.support import START, STRONG_PASSWORD, fast_hasher, harness, make_settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

# Datos inventados que no deben salir en la consola.
LEAKED_NAME = "Ana Ficticia Pruebas"
LEAKED_TAX_ID = "12345678Z"


class _NoEngine:
    async def dispose(self) -> None:
        return None


@pytest.fixture
def memory(monkeypatch):
    factory = MemoryUnitOfWorkFactory()

    def fake_container(_settings):
        index = IndexHistoricalDocument(factory, FakeEmbeddings())
        return AdminContainer(
            reindex_account=ReindexAccount(factory, index),
            verify_billing_chain=VerifyBillingChain(factory, FrozenClock(START)),
            view_platform=ViewPlatform(factory, FrozenClock(START)),
            forget_former_data=ForgetFormerData(factory),
            engine=cast("AsyncEngine", _NoEngine()),
        )

    def fake_operator(_settings):
        operator = MemoryPlatformOperator(factory)
        return OperatorContainer(
            administer=AdministerPlatform(operator, fast_hasher()),
            operator=operator,
            set_up_admin=SetUpPlatformAdmin(operator, fast_hasher(), CODES, FrozenClock(START)),
            engine=cast("AsyncEngine", _NoEngine()),
        )

    monkeypatch.setattr(admin_cli, "build_admin_container", fake_container)
    monkeypatch.setattr(admin_cli, "build_operator_container", fake_operator)
    monkeypatch.setattr(admin_cli, "Settings", make_settings)
    monkeypatch.setattr(admin_cli, "OperatorSettings", lambda: None)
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
    memory.set_platform(registration_open=False)
    with harness(uow_factory=memory) as h:
        assert h.log_in("cortesia@example.com").status_code == 204
    assert _actions(memory) == [("courtesy_account_created", None)]


@pytest.mark.req("RF-SA-04")
def test_rechaza_email_repetido_y_contrasena_corta(memory, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(STRONG_PASSWORD + "\n"))
    assert admin_cli.main(["create-user", "--email", "ana@example.com"]) == 0

    monkeypatch.setattr("sys.stdin", io.StringIO(STRONG_PASSWORD + "\n"))
    assert admin_cli.main(["create-user", "--email", "ana@example.com"]) == 1

    monkeypatch.setattr("sys.stdin", io.StringIO("corta\n"))
    assert admin_cli.main(["create-user", "--email", "luis@example.com"]) == 1
    assert "No se ha creado la cuenta" in capsys.readouterr().err


# ------------------------------------------------------------ reindex (ADR-007)


@pytest.mark.req("RF-CO-04")
def test_reindexa_los_aprobados_de_la_cuenta_y_muestra_conteos_y_tiempo(memory, capsys):
    tenant_id = asyncio.run(create_account(memory))
    customer_id = asyncio.run(add_customer(memory, tenant_id))
    _, invoice = asyncio.run(add_approved(memory, tenant_id, customer_id))
    _, quote = asyncio.run(add_approved(memory, tenant_id, customer_id, DocumentKind.QUOTE))
    # Otra cuenta, que no se toca.
    other = asyncio.run(create_account(memory))
    _, foreign = asyncio.run(add_approved(memory, other, asyncio.run(add_customer(memory, other))))

    code = admin_cli.main(["reindex", "--account-id", str(tenant_id)])

    assert code == 0
    out = capsys.readouterr().out
    indexed = memory.state.search_index
    assert set(indexed) == {invoice.id, quote.id}
    chunks = sum(len(document.chunks) for document in indexed.values())
    assert f"tenant_id={tenant_id}" in out
    assert f"documentos=2 indexados=2 fragmentos={chunks} sin_vectores=0 tiempo_s=" in out
    assert all(document.vectors is not None for document in indexed.values())
    assert foreign.id not in indexed


@pytest.mark.req("RF-CO-04")
def test_reindex_de_una_cuenta_que_no_existe(memory, capsys):
    code = admin_cli.main(["reindex", "--account-id", str(uuid4())])

    assert code == 1
    assert "No se ha reindexado la cuenta" in capsys.readouterr().err


@pytest.mark.req("RF-CO-04")
@pytest.mark.parametrize("argv", [["reindex"], ["reindex", "--account-id", "ana@example.com"]])
def test_reindex_solo_admite_el_id_de_la_cuenta(memory, capsys, argv):
    with pytest.raises(SystemExit) as raised:
        admin_cli.main(argv)

    assert raised.value.code == 2


def _issued_account(memory, count: int):
    tenant_id, drafts = asyncio.run(issuable_drafts(memory, count))
    issue = DirectIssue(memory, FrozenClock(START))
    return tenant_id, [asyncio.run(issue.execute(tenant_id, draft)) for draft in drafts]


@pytest.mark.req("RN-F-07")
def test_verifica_una_cadena_integra(memory, capsys):
    tenant_id, _ = _issued_account(memory, 2)

    code = admin_cli.main(["verify-billing-chain", "--account-id", str(tenant_id)])

    assert code == 0
    assert capsys.readouterr().out == (
        f"Cadena íntegra. tenant_id={tenant_id} registros=2 emitidas=2\n"
    )


@pytest.mark.req("RN-F-07")
@pytest.mark.owasp("A08")
@pytest.mark.owasp("A09")
def test_una_cadena_alterada_sale_con_sus_anomalias_y_sin_datos(memory, capsys):
    tenant_id, issued = _issued_account(memory, 2)
    first, second = issued
    # Alguien cambia el número guardado aparte del primer registro.
    records = memory.state.billing_records
    records[first.record.id] = dataclasses.replace(
        records[first.record.id], series_number="F-2026-0099"
    )

    code = admin_cli.main(["verify-billing-chain", "--account-id", str(tenant_id)])

    assert code == admin_cli.EXIT_CHAIN_BROKEN == 2
    out = capsys.readouterr().out
    assert out.splitlines() == [
        f"Cadena con anomalías. tenant_id={tenant_id} registros=2 emitidas=2 anomalias=2",
        (
            f"anomalia=content_mismatch registro={first.record.id} factura={first.invoice.id} "
            "El contenido no cuadra con lo guardado o con su factura."
        ),
        (
            f"anomalia=previous_hash_mismatch registro={second.record.id} "
            f"factura={second.invoice.id} El enlace no coincide con el registro anterior."
        ),
    ]
    parties = [first.invoice.issuer, first.invoice.recipient]
    for party in parties:
        assert party is not None
        assert party.name not in out
        assert str(party.tax_id) not in out


@pytest.mark.req("RN-F-07")
def test_verificar_una_cuenta_que_no_existe(memory, capsys):
    code = admin_cli.main(["verify-billing-chain", "--account-id", str(uuid4())])

    assert code == 1
    assert "No se ha verificado la cadena: La cuenta no existe." in capsys.readouterr().err


@pytest.mark.req("RN-F-07")
@pytest.mark.owasp("A09")
def test_verificar_con_un_error_de_la_base_de_datos_sale_sin_su_detalle(
    memory, monkeypatch, capsys
):
    monkeypatch.setattr(admin_cli, "build_admin_container", _fails)

    code = admin_cli.main(["verify-billing-chain", "--account-id", str(uuid4())])

    assert code == 1
    err = capsys.readouterr().err
    assert "No se ha verificado la cadena: error inesperado." in err
    assert LEAKED_NAME not in err
    assert LEAKED_TAX_ID not in err


def _database_error() -> Exception:
    """Un error de asyncpg envuelto por SQLAlchemy, con una fila de un cliente en ``DETAIL``."""
    orig = asyncpg.exceptions.UniqueViolationError(
        'duplicate key value violates unique constraint "uq_customers_tenant_id_tax_id"'
    )
    orig.detail = f"Key (tenant_id, tax_id)=({uuid4()}, {LEAKED_TAX_ID}) {LEAKED_NAME}"
    return IntegrityError("INSERT INTO customers ...", {}, orig)


def _fails(_settings):
    raise _database_error()


def _is_open(memory) -> bool:
    return bool(memory.state.platform_settings[1].registration_open)


def _actions(memory) -> list[tuple[str, str | None]]:
    """Lo registrado: qué y quién. ``None`` es el servidor."""
    return [(c.action, c.admin_email) for c in memory.state.platform_changes.values()]


@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("A09")
def test_un_error_de_la_base_de_datos_sale_sin_su_detalle(memory, monkeypatch, capsys):
    # S5-08: antes solo se capturaban DomainError y ValueError, y un error de
    # asyncpg salía entero, con el DETAIL de PostgreSQL.
    monkeypatch.setattr(admin_cli, "build_admin_container", _fails)

    code = admin_cli.main(["reindex", "--account-id", str(uuid4())])

    assert code == 1
    err = capsys.readouterr().err
    assert "No se ha reindexado la cuenta: error inesperado." in err
    assert "sqlstate=23505" in err
    assert LEAKED_NAME not in err
    assert LEAKED_TAX_ID not in err


@pytest.mark.req("RF-SA-04")
@pytest.mark.owasp("A09")
def test_crear_cuenta_con_un_error_de_la_base_de_datos_sale_sin_su_detalle(
    memory, monkeypatch, capsys
):
    monkeypatch.setattr(admin_cli, "build_operator_container", _fails)
    monkeypatch.setattr("sys.stdin", io.StringIO(STRONG_PASSWORD + "\n"))

    code = admin_cli.main(["create-user", "--email", "ana@example.com"])

    assert code == 1
    err = capsys.readouterr().err
    assert "No se ha creado la cuenta: error inesperado." in err
    assert LEAKED_NAME not in err
    assert LEAKED_TAX_ID not in err


# ------------------------------------------------------------ remove-second-factor (RF-AC-04, K6)


@pytest.mark.req("RF-AC-04")
@pytest.mark.owasp("A09")
def test_quita_el_segundo_factor_sin_escribir_el_email(memory, monkeypatch, capsys):
    email = "ana@example.com"
    with harness(uow_factory=memory) as h:
        h.register_and_verify(email)
        h.log_in(email)
        activate(h)
        assert password_step(h, email).status_code == 202

        monkeypatch.setattr("sys.stdin", io.StringIO("Ana@Example.com \n"))
        assert admin_cli.main(["remove-second-factor"]) == 0

        output = capsys.readouterr()
        assert "user_id=" in output.out
        assert "example.com" not in (output.out + output.err).lower()
        assert password_step(h, email).status_code == 204
    assert _actions(memory) == [("second_factor_removed", None)]


@pytest.mark.req("RF-AC-04")
@pytest.mark.parametrize("email", ["nadie@example.com", "ana@example.com", "no-es-un-email", ""])
def test_sin_segundo_factor_que_quitar_sale_con_error_y_no_apunta_nada(
    memory, monkeypatch, capsys, email
):
    with harness(uow_factory=memory) as h:
        h.register_and_verify("ana@example.com")
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{email}\n"))

    assert admin_cli.main(["remove-second-factor"]) == 1

    error = capsys.readouterr().err
    assert "No se ha quitado el segundo factor" in error
    assert "example.com" not in error
    assert _actions(memory) == []


# ------------------------------------------------------------ la plataforma desde el servidor (K28)

ADMIN_EMAIL = "admin@example.com"


class _CodeApp(io.StringIO):
    """La entrada estándar de quien copia el secreto que enseña la orden en su app."""

    def __init__(self, text: str, capsys, *codes: str | None) -> None:
        super().__init__(text)
        self._capsys = capsys
        self._codes = list(codes)

    def readline(self, size: int | None = -1, /) -> str:  # type: ignore[override]
        line = super().readline(-1 if size is None else size)
        if line or not self._codes:
            return line
        code = self._codes.pop(0)
        if code is None:
            shown = self._capsys.readouterr().err
            secret = shown.split("Clave: ")[1].split()[0]
            code = totp_code(secret, START)
        return f"{code}\n"


def _set_up(command, monkeypatch, capsys, *codes, password=STRONG_PASSWORD) -> int:
    lines = f"{ADMIN_EMAIL}\n" + (f"{password}\n" if password else "")
    monkeypatch.setattr("sys.stdin", _CodeApp(lines, capsys, *codes))
    return admin_cli.main(command)


@pytest.mark.req("RF-SA-01")
@pytest.mark.owasp("A07")
def test_crea_un_superadministrador_solo_tras_comprobar_su_codigo(memory, monkeypatch, capsys):
    assert _set_up(["create-platform-admin"], monkeypatch, capsys, "000000", "1", "x") == 1
    assert memory.state.platform_admins == {}
    capsys.readouterr()

    assert _set_up(["create-platform-admin"], monkeypatch, capsys, None) == 0

    [admin] = memory.state.platform_admins.values()
    output = capsys.readouterr()
    assert f"id={admin.id}" in output.out
    assert ADMIN_EMAIL not in output.out
    assert (admin.email, admin.password_hash == STRONG_PASSWORD) == (ADMIN_EMAIL, False)
    assert _actions(memory) == [("admin_created", None)]


@pytest.mark.req("RF-SA-01")
@pytest.mark.parametrize("changes_password", [True, False])
def test_renueva_el_segundo_factor_y_si_se_pide_la_contrasena(
    memory, monkeypatch, capsys, changes_password
):
    assert _set_up(["create-platform-admin"], monkeypatch, capsys, None) == 0
    [before] = memory.state.platform_admins.values()
    capsys.readouterr()

    command = ["renew-platform-admin", *(["--new-password"] if changes_password else [])]
    password = "otra-contrasena-bien-larga" if changes_password else ""
    assert _set_up(command, monkeypatch, capsys, None, password=password) == 0

    [after] = memory.state.platform_admins.values()
    assert after.encrypted_secret != before.encrypted_secret
    assert (after.password_hash != before.password_hash) is changes_password
    assert _actions(memory)[-1] == ("admin_second_factor_renewed", None)


@pytest.mark.req("RF-SA-02", "RF-SA-06")
@pytest.mark.owasp("LLM03")
def test_activa_un_modelo_con_sus_precios_y_vuelve_al_anterior(memory, capsys):
    prices = ["--input-price", "4", "--output-price", "20"]
    prices += ["--cache-write-price", "5", "--cache-read-price", "0.2"]
    activate_model = ["activate-model", "--model", "modelo-nuevo-1", *prices]
    memory.set_platform(claude_model="modelo-viejo-1")

    # Uno que nadie ha activado no se puede poner, ni activar sin haberlo revisado.
    assert admin_cli.main(["set", "claude_model", "modelo-nuevo-1"]) == 1
    assert admin_cli.main(activate_model) == 1
    assert _actions(memory) == []

    assert admin_cli.main([*activate_model, "--reviewed"]) == 0
    assert memory.state.platform_settings[1].claude_model == "modelo-nuevo-1"
    capsys.readouterr()
    assert admin_cli.main(["show-settings"]) == 0
    shown = capsys.readouterr().out.splitlines()
    assert "modelo_permitido modelo-nuevo-1" in shown
    assert "modelo_anterior modelo-viejo-1" in shown

    assert admin_cli.main(["revert-model"]) == 0
    assert memory.state.platform_settings[1].claude_model == "modelo-viejo-1"
    assert admin_cli.main(["revert-model"]) == 1
    assert _actions(memory) == [("model_activated", None), ("model_reverted", None)]


@pytest.mark.req("RN-13", "RF-SA-07")
def test_abrir_el_registro_pide_confirmar_los_pendientes_legales(memory, capsys):
    memory.set_platform(registration_open=False)

    assert admin_cli.main(["set", "registration_open", "true"]) == 1
    assert "pendientes legales" in capsys.readouterr().err
    assert _is_open(memory) is False

    assert admin_cli.main(["set", "registration_open", "true", "--legal-closed"]) == 0
    assert _is_open(memory) is True
    # Repetirlo no cambia ni registra nada.
    assert admin_cli.main(["set", "registration_open", "true", "--legal-closed"]) == 0
    assert _actions(memory) == [("setting_changed", None)]


@pytest.mark.req("RF-SA-03", "RF-SA-08")
@pytest.mark.parametrize(
    ("setting", "good", "bad"),
    [
        ("ai_account_token_limit", "3000000", "0"),
        ("ai_global_token_limit", "9000000", "1.5"),
        ("grace_days", "30", "6"),
        ("read_only_days", "7", "366"),
        ("effort_chat", "high", "mucho"),
        ("support_email", "soporte@example.com", "no-es-un-email"),
        ("support_email", "", "a@"),
    ],
)
def test_cada_ajuste_valida_su_valor(memory, setting, good, bad):
    memory.set_platform(support_email="antes@example.com")
    assert admin_cli.main(["set", setting, bad]) == 1
    assert _actions(memory) == []
    assert admin_cli.main(["set", setting, good]) == 0
    assert _actions(memory) == [("setting_changed", None)]


@pytest.mark.req("RF-SA-03")
def test_el_limite_de_una_cuenta_se_pone_y_se_quita(memory):
    tenant_id = asyncio.run(create_account(memory))
    change = ["set-account-limit", "--account-id", str(tenant_id)]

    assert admin_cli.main([*change, "--tokens", "0"]) == 1
    assert admin_cli.main([*change, "--tokens", "5000"]) == 0
    assert memory.state.token_limits == {tenant_id: 5000}
    assert admin_cli.main([*change, "--default"]) == 0
    assert memory.state.token_limits == {}
    assert admin_cli.main(["set-account-limit", "--account-id", str(uuid4()), "--default"]) == 1


@pytest.mark.req("RF-SA-07")
def test_habilita_y_quita_un_email_sin_escribirlo(memory, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("Ana@Example.com\n"))
    assert admin_cli.main(["allow-email"]) == 0
    [allowed] = memory.state.allowed_emails.values()
    assert allowed.email == "ana@example.com"
    assert capsys.readouterr().out == f"Email habilitado. id={allowed.id}\n"

    assert admin_cli.main(["disallow-email", "--id", str(allowed.id)]) == 0
    assert memory.state.allowed_emails == {}
    assert admin_cli.main(["disallow-email", "--id", str(allowed.id)]) == 1


@pytest.mark.infra("una orden lanzada en el servicio que no es dice qué le falta")
def test_en_el_servicio_equivocado_dice_que_falta(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)  # Sin el .env de desarrollo.
    monkeypatch.setenv("DATABASE_URL", "postgresql://kapataz_app:no-se-escribe@db/kapataz")
    monkeypatch.delenv("SECOND_FACTOR_KEY", raising=False)

    assert admin_cli.main(["set", "grace_days", "20"]) == admin_cli.EXIT_ERROR

    written = capsys.readouterr().err
    assert "falta o no vale SECOND_FACTOR_KEY" in written
    assert "kapataz-operator" in written
    assert "no-se-escribe" not in written


# ------------------------------------------------------------ datos anteriores (S10-54)


def _forget(monkeypatch, tenant_id, written):
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{written}\n"))
    return admin_cli.main(["forget-former-data", "--account-id", str(tenant_id)])


def _remember(memory, tenant_id, *data):
    async def remember():
        async with memory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.customers.former.remember(CustomerId(uuid4()), data)
            await uow.suppliers.former.remember(SupplierId(uuid4()), data)
            await uow.commit()

    asyncio.run(remember())


@pytest.mark.req("RNF-01")
@pytest.mark.req("RN-10")
def test_quita_un_dato_anterior_solo_en_esa_cuenta_y_sin_escribirlo(memory, monkeypatch, capsys):
    mine, other = (asyncio.run(create_account(memory)) for _ in range(2))
    name = FormerDatum(FormerDataKind.NAME, LEAKED_NAME)
    tax_id = FormerDatum(FormerDataKind.TAX_ID, LEAKED_TAX_ID)
    for account in (mine, other):
        _remember(memory, account, name, tax_id)

    assert _forget(monkeypatch, mine, f"  {LEAKED_NAME.upper()} ") == 0

    left = [(account, datum) for account, _, _, datum in memory.state.former_data]
    assert sorted(left, key=str) == sorted(
        [(mine, tax_id)] * 2 + [(other, name)] * 2 + [(other, tax_id)] * 2, key=str
    )
    out = capsys.readouterr()
    assert "filas=2" in out.out
    assert "conserva 2 datos anteriores más" in out.out
    assert LEAKED_NAME.casefold() not in (out.out + out.err).casefold()


@pytest.mark.req("RNF-01")
def test_si_no_hay_nada_que_quitar_falla_sin_repetir_el_dato(memory, monkeypatch, capsys):
    tenant_id = asyncio.run(create_account(memory))
    customer_id = asyncio.run(add_customer(memory, tenant_id))
    registered = memory.state.customers[customer_id].name

    assert _forget(monkeypatch, tenant_id, registered) == 1
    assert _forget(monkeypatch, tenant_id, LEAKED_NAME) == 1
    assert _forget(monkeypatch, uuid4(), LEAKED_NAME) == 1

    err = capsys.readouterr().err
    assert "sigue en la ficha de un cliente" in err
    assert "no hay ningún dato anterior igual" in err
    assert "La cuenta no existe" in err
    assert LEAKED_NAME not in err
    assert registered not in err
