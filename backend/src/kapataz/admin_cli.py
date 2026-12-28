"""CLI de administración ``kapataz-admin``.

``kapataz-admin create-user --email ana@example.com`` crea una cuenta de
cortesía ya verificada (RN-13) y pide la contraseña por la entrada estándar.
Sirve para probar en producción sin SMTP.

``kapataz-admin reindex --account-id <uuid>`` reindexa la búsqueda de una
cuenta (ADR-007) con el modelo de ``EMBEDDINGS_MODEL`` y muestra el tiempo
total: es la medida de reindexado de ``docs/04-evaluacion-ia.md`` §4.3. Solo
por id (decisión 9 de la fase 1 del Bloque 5), para no dejar un email en el
historial de la consola. Solo muestra ids y conteos.

``kapataz-admin verify-billing-chain --account-id <uuid>`` verifica la cadena
de registros de facturación de una cuenta (RN-F-07, ADR-012) y escribe cada
anomalía con su clase, el id del registro y el de la factura, sin datos de
nadie. Sale con 0 si la cadena está íntegra, con 2 si tiene anomalías y con 1
si no se ha podido verificar, para que quien la programe distinga los casos.

``kapataz-admin remove-second-factor`` quita el segundo factor a quien se ha
quedado sin móvil y sin códigos (RF-AC-04, K6), **después de comprobar quién
es**. Pide el email por la entrada estándar, para que no quede en el historial,
avisa a su dueño y lo apunta en ``platform_audit_events``.

Un error inesperado (de la base de datos, por ejemplo) se escribe como en los
logs (S5-08, S6-R-04): la traza sin el mensaje de ninguna excepción (el
``DETAIL`` de PostgreSQL puede citar una fila con datos de un cliente), con
el SQLSTATE si es de la base de datos y con los datos personales enmascarados.
"""

import argparse
import asyncio
import getpass
import sys
import time
from collections.abc import Sequence
from typing import TextIO
from uuid import UUID

from kapataz.application.use_cases.admin.reindex_account import ReindexReport
from kapataz.application.use_cases.admin.verify_billing_chain import ChainReport
from kapataz.bootstrap import build_admin_container
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.errors import DomainError
from kapataz.infrastructure.logging.safe_traceback import format_exception_safely
from kapataz.infrastructure.logging.setup import configure_logging, mask_text
from kapataz.infrastructure.settings import Settings

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CHAIN_BROKEN = 2


def _write_unexpected(action: str, error: Exception) -> None:
    """Un error que no es de las reglas: su traza segura, sin el mensaje de ninguna excepción."""
    trace = format_exception_safely((type(error), error, error.__traceback__))
    sys.stderr.write(f"{action}: error inesperado.\n{mask_text(trace)}\n")


def _read_password(stdin: TextIO) -> str:
    if stdin.isatty():
        first = getpass.getpass("Contraseña: ")
        second = getpass.getpass("Repite la contraseña: ")
        if first != second:
            msg = "Las contraseñas no coinciden."
            raise ValueError(msg)
        return first
    # Sin terminal (por ejemplo, con una tubería): una línea, sin el salto final.
    return stdin.readline().rstrip("\r\n")


async def _create_user(settings: Settings, email: str, password: str) -> str:
    container = build_admin_container(settings)
    try:
        user_id = await container.create_courtesy_account.execute(email, password)
    finally:
        await container.aclose()
    return str(user_id)


async def _reindex(settings: Settings, tenant_id: TenantId) -> ReindexReport:
    container = build_admin_container(settings)
    try:
        return await container.reindex_account.execute(tenant_id)
    finally:
        await container.aclose()


def _run_reindex(tenant_id: TenantId) -> int:
    started = time.perf_counter()
    try:
        settings = Settings()
        report = asyncio.run(_reindex(settings, tenant_id))
    except (DomainError, ValueError) as error:
        sys.stderr.write(f"No se ha reindexado la cuenta: {error}\n")
        return EXIT_ERROR
    except Exception as error:  # noqa: BLE001 - se escribe sin datos y sale con error
        _write_unexpected("No se ha reindexado la cuenta", error)
        return EXIT_ERROR
    seconds = time.perf_counter() - started
    sys.stdout.write(
        f"Cuenta reindexada. tenant_id={tenant_id} modelo={settings.embeddings_model or '-'} "
        f"documentos={report.documents} indexados={report.indexed} "
        f"fragmentos={report.chunks} sin_vectores={report.without_vectors} "
        f"tiempo_s={seconds:.1f}\n"
    )
    return EXIT_OK


async def _verify(settings: Settings, tenant_id: TenantId) -> ChainReport:
    container = build_admin_container(settings)
    try:
        return await container.verify_billing_chain.execute(tenant_id)
    finally:
        await container.aclose()


def _run_verify(tenant_id: TenantId) -> int:
    try:
        report = asyncio.run(_verify(Settings(), tenant_id))
    except (DomainError, ValueError) as error:
        sys.stderr.write(f"No se ha verificado la cadena: {error}\n")
        return EXIT_ERROR
    except Exception as error:  # noqa: BLE001 - se escribe sin datos y sale con error
        _write_unexpected("No se ha verificado la cadena", error)
        return EXIT_ERROR
    counts = f"tenant_id={tenant_id} registros={report.records} emitidas={report.issued_invoices}"
    if report.is_intact:
        sys.stdout.write(f"Cadena íntegra. {counts}\n")
        return EXIT_OK
    sys.stdout.write(f"Cadena con anomalías. {counts} anomalias={len(report.anomalies)}\n")
    for anomaly in report.anomalies:
        sys.stdout.write(
            f"anomalia={anomaly.kind.value} registro={anomaly.record_id or '-'} "
            f"factura={anomaly.invoice_id or '-'} {anomaly.kind.description}\n"
        )
    return EXIT_CHAIN_BROKEN


async def _remove_second_factor(settings: Settings, email: str) -> UserId:
    container = build_admin_container(settings)
    try:
        return await container.remove_second_factor.execute(email)
    finally:
        await container.aclose()


def _read_email(stdin: TextIO) -> str:
    if stdin.isatty():
        sys.stderr.write("Email de la cuenta: ")
        sys.stderr.flush()
    return stdin.readline().strip()


def _run_remove_second_factor() -> int:
    try:
        email = _read_email(sys.stdin)
        user_id = asyncio.run(_remove_second_factor(Settings(), email))
    except (DomainError, ValueError) as error:
        sys.stderr.write(f"No se ha quitado el segundo factor: {error}\n")
        return EXIT_ERROR
    except Exception as error:  # noqa: BLE001 - se escribe sin datos y sale con error
        _write_unexpected("No se ha quitado el segundo factor", error)
        return EXIT_ERROR
    sys.stdout.write(f"Segundo factor quitado y apuntado. user_id={user_id}\n")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kapataz-admin", description="Administración de Kapataz")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser(
        "create-user", help="Crea una cuenta de cortesía ya verificada (RN-13)."
    )
    create.add_argument("--email", required=True)
    reindex = commands.add_parser(
        "reindex", help="Reindexa la búsqueda de una cuenta con el modelo en uso (ADR-007)."
    )
    reindex.add_argument("--account-id", required=True, type=UUID)
    verify = commands.add_parser(
        "verify-billing-chain",
        help="Verifica la cadena de registros de facturación de una cuenta (RN-F-07).",
    )
    verify.add_argument("--account-id", required=True, type=UUID)
    commands.add_parser(
        "remove-second-factor",
        help="Quita el segundo factor de una cuenta (RF-AC-04). Comprueba antes quién lo pide.",
    )
    args = parser.parse_args(argv)

    configure_logging()
    if args.command == "reindex":
        return _run_reindex(TenantId(args.account_id))
    if args.command == "verify-billing-chain":
        return _run_verify(TenantId(args.account_id))
    if args.command == "remove-second-factor":
        return _run_remove_second_factor()
    try:
        password = _read_password(sys.stdin)
        settings = Settings()
        user_id = asyncio.run(_create_user(settings, args.email, password))
    except (DomainError, ValueError) as error:
        sys.stderr.write(f"No se ha creado la cuenta: {error}\n")
        return EXIT_ERROR
    except Exception as error:  # noqa: BLE001 - se escribe sin datos y sale con error
        _write_unexpected("No se ha creado la cuenta", error)
        return EXIT_ERROR
    sys.stdout.write(f"Cuenta creada. user_id={user_id}\n")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
