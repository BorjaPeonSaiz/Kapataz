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
from kapataz.application.use_cases.admin.create_courtesy_account import CreateCourtesyAccount
from kapataz.application.use_cases.admin.reindex_account import ReindexAccount
from kapataz.application.use_cases.admin.remove_second_factor import RemoveSecondFactor
from kapataz.application.use_cases.admin.verify_billing_chain import VerifyBillingChain
from kapataz.application.use_cases.search.index_document import IndexHistoricalDocument
from kapataz.bootstrap import AdminContainer
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.embeddings.fake_embeddings import FakeEmbeddings
from tests.billing_support import DirectIssue, add_customer, create_account, issuable_drafts
from tests.documents_support import add_approved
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
        use_case = CreateCourtesyAccount(factory, fast_hasher(), FrozenClock(START))
        index = IndexHistoricalDocument(factory, FakeEmbeddings())
        return AdminContainer(
            create_courtesy_account=use_case,
            reindex_account=ReindexAccount(factory, index),
            verify_billing_chain=VerifyBillingChain(factory, FrozenClock(START)),
            remove_second_factor=RemoveSecondFactor(factory),
            engine=cast("AsyncEngine", _NoEngine()),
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
    async def fails(_settings, _tenant_id):
        raise _database_error()

    monkeypatch.setattr(admin_cli, "_verify", fails)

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


@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("A09")
def test_un_error_de_la_base_de_datos_sale_sin_su_detalle(memory, monkeypatch, capsys):
    # S5-08: antes solo se capturaban DomainError y ValueError, y un error de
    # asyncpg salía entero, con el DETAIL de PostgreSQL.
    async def fails(_settings, _tenant_id):
        raise _database_error()

    monkeypatch.setattr(admin_cli, "_reindex", fails)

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
    async def fails(_settings, _email, _password):
        raise _database_error()

    monkeypatch.setattr(admin_cli, "_create_user", fails)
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
    assert [action for action, _ in memory.state.platform_audit.values()] == [
        "second_factor_removed"
    ]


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
    assert memory.state.platform_audit == {}
