"""CLI de administración ``kapataz-admin``.

Tiene dos grupos de órdenes, cada uno con su servicio de Compose y su rol de
PostgreSQL.

**En ``kapataz-tools``, con el rol de la app:**

- ``reindex --account-id <uuid>`` reindexa la búsqueda de una cuenta (ADR-007)
  con el modelo de ``EMBEDDINGS_MODEL`` y muestra el tiempo total: es la medida
  de ``docs/04-evaluacion-ia.md`` §4.3. Solo muestra ids y conteos.
- ``verify-billing-chain --account-id <uuid>`` verifica la cadena de registros de
  facturación de una cuenta (RN-F-07, ADR-012) y escribe cada anomalía con su
  clase y sus ids. Sale con 0 si está íntegra, con 2 si tiene anomalías y con 1
  si no se ha podido verificar, para que quien la programe distinga los casos.
- ``forget-former-data --account-id <uuid>`` quita un dato anterior de un cliente, de
  un proveedor o del profesional si alguien pide suprimirlo (S10-54). Lo pide por la
  entrada estándar.
- ``show-settings`` enseña los ajustes de la plataforma y los emails habilitados.

**En ``kapataz-operator``, con el rol ``kapataz_operator``** (K28, ADR-031). Todo
queda en ``platform_audit_events`` con autor «servidor»:

- ``create-platform-admin`` y ``renew-platform-admin``: el superadministrador y
  su segundo factor. No se guarda nada hasta comprobar un código de la app.
- ``set <ajuste> [valor]``, ``activate-model``, ``revert-model`` y
  ``set-account-limit``: el modelo, el ``effort``, los límites, los plazos, el
  registro y el soporte (RF-SA-02, 03, 07 y 08).
- ``allow-email`` y ``disallow-email``: quién se registra con el registro cerrado.
- ``create-user``: una cuenta de cortesía ya verificada (RN-13, RF-SA-04).
- ``remove-second-factor`` quita el segundo factor a un cliente sin móvil ni
  códigos (RF-AC-04, K6), **después de comprobar quién es**, y avisa a su dueño.

Las cuentas van por id, y los emails y demás datos personales se piden por la
entrada estándar, para que no queden en el historial de la consola (salvo en
``create-user``).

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
from collections.abc import Awaitable, Callable, Sequence
from typing import Final, TextIO
from uuid import UUID

from pydantic import ValidationError

from kapataz.application.use_cases.admin.forget_former_data import ForgottenData
from kapataz.application.use_cases.admin.platform_admins import AdminSetup
from kapataz.application.use_cases.admin.reindex_account import ReindexReport
from kapataz.application.use_cases.admin.verify_billing_chain import ChainReport
from kapataz.bootstrap import (
    AdminContainer,
    OperatorContainer,
    build_admin_container,
    build_operator_container,
)
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.ai_usage.model import ModelPrices, MonthlyTokenLimit
from kapataz.domain.errors import DomainError
from kapataz.domain.platform.admin import ServerAuthor
from kapataz.domain.platform.errors import WrongPlatformCodeError
from kapataz.domain.platform.settings import PlatformSetting, PlatformSettings
from kapataz.infrastructure.logging.safe_traceback import format_exception_safely
from kapataz.infrastructure.logging.setup import configure_logging, mask_text
from kapataz.infrastructure.settings import OperatorSettings, Settings

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CHAIN_BROKEN = 2

_SERVER: Final = ServerAuthor()
# Los intentos de escribir el código de la app antes de dejarlo.
_CODE_ATTEMPTS: Final = 3


def _write_unexpected(action: str, error: Exception) -> None:
    """Un error que no es de las reglas: su traza segura, sin el mensaje de ninguna excepción."""
    trace = format_exception_safely((type(error), error, error.__traceback__))
    sys.stderr.write(f"{action}: error inesperado.\n{mask_text(trace)}\n")


def _guarded(failure: str, run: Callable[[], int]) -> int:
    """Ejecuta la orden. Un error de las reglas, con su motivo; otro, con su traza segura."""
    try:
        return run()
    except ValidationError as error:
        # Lo normal es que sea el servicio que no es: cada uno recibe solo lo suyo.
        names = ", ".join(str(item["loc"][0]).upper() for item in error.errors() if item["loc"])
        sys.stderr.write(
            f"{failure}: falta o no vale {names or 'la configuración'}. Con --help se ve en qué "
            "servicio va cada orden (kapataz-tools o kapataz-operator).\n"
        )
    except (DomainError, ValueError) as error:
        sys.stderr.write(f"{failure}: {error}\n")
    except Exception as error:  # noqa: BLE001 - se escribe sin datos y sale con error
        _write_unexpected(failure, error)
    return EXIT_ERROR


# ------------------------------------------------------------------ entrada estándar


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


def _read_line(stdin: TextIO, label: str) -> str:
    if stdin.isatty():
        sys.stderr.write(f"{label}: ")
        sys.stderr.flush()
    return stdin.readline().strip()


def _read_email(stdin: TextIO) -> str:
    return _read_line(stdin, "Email")


# ------------------------------------------------------------------ con el rol de la app


async def _with_admin[T](settings: Settings, action: Callable[[AdminContainer], Awaitable[T]]) -> T:
    container = build_admin_container(settings)
    try:
        return await action(container)
    finally:
        await container.aclose()


def _reindex(tenant_id: TenantId) -> int:
    started = time.perf_counter()
    settings = Settings()

    async def reindex(container: AdminContainer) -> ReindexReport:
        return await container.reindex_account.execute(tenant_id)

    report = asyncio.run(_with_admin(settings, reindex))
    seconds = time.perf_counter() - started
    sys.stdout.write(
        f"Cuenta reindexada. tenant_id={tenant_id} modelo={settings.embeddings_model or '-'} "
        f"documentos={report.documents} indexados={report.indexed} "
        f"fragmentos={report.chunks} sin_vectores={report.without_vectors} "
        f"tiempo_s={seconds:.1f}\n"
    )
    return EXIT_OK


def _verify_billing_chain(tenant_id: TenantId) -> int:
    async def verify(container: AdminContainer) -> ChainReport:
        return await container.verify_billing_chain.execute(tenant_id)

    report = asyncio.run(_with_admin(Settings(), verify))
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


def _forget_former_data(tenant_id: TenantId) -> int:
    written = _read_line(sys.stdin, "Nombre, NIF, dirección, teléfono, email o IBAN que se quita")

    async def forget(container: AdminContainer) -> ForgottenData:
        return await container.forget_former_data.execute(tenant_id, written)

    forgotten = asyncio.run(_with_admin(Settings(), forget))
    # Con error: quien atiende la petición no puede darla por hecha.
    if forgotten.still_registered:
        msg = (
            "sigue en la ficha de un cliente o de un proveedor, o en «Mis datos». Se corrige "
            "allí y después se repite esta orden."
        )
        raise ValueError(msg)
    if not forgotten.rows:
        msg = "no hay ningún dato anterior igual en esa cuenta."
        raise ValueError(msg)
    sys.stdout.write(f"Dato anterior quitado. tenant_id={tenant_id} filas={forgotten.rows}\n")
    if forgotten.left:
        sys.stdout.write(
            f"Quien lo tenía conserva {forgotten.left} datos anteriores más, que pueden ser otras "
            "formas de escribirlo. Pregunta a quien lo pide por sus otros nombres, NIF, "
            "direcciones, datos de contacto y cuentas, y repite la orden con cada uno.\n"
        )
    return EXIT_OK


def _show_settings() -> int:
    async def show(container: AdminContainer) -> None:
        settings = await container.view_platform.settings()
        sys.stdout.write(_described(settings))
        for allowed in await container.view_platform.allowed_emails():
            sys.stdout.write(f"email_habilitado {allowed.id} {allowed.email}\n")

    asyncio.run(_with_admin(Settings(), show))
    return EXIT_OK


def _described(settings: PlatformSettings) -> str:
    values = {
        PlatformSetting.CLAUDE_MODEL: settings.claude_model,
        PlatformSetting.EFFORT_CHAT: settings.effort_chat,
        PlatformSetting.EFFORT_CLASSIFICATION: settings.effort_classification,
        PlatformSetting.EFFORT_EXTRACTION: settings.effort_extraction,
        PlatformSetting.ACCOUNT_TOKEN_LIMIT: settings.account_token_limit,
        PlatformSetting.GLOBAL_TOKEN_LIMIT: settings.global_token_limit,
        PlatformSetting.GRACE_DAYS: settings.grace_days,
        PlatformSetting.READ_ONLY_DAYS: settings.read_only_days,
        PlatformSetting.REGISTRATION_OPEN: str(settings.registration_open).lower(),
        PlatformSetting.SUPPORT_EMAIL: settings.support_email,
    }
    lines = [
        f"{setting.value}={'-' if value is None else value}" for setting, value in values.items()
    ]
    lines += [f"modelo_permitido {model.name}" for model in settings.models if model.is_allowed]
    if settings.previous_claude_model is not None:
        lines.append(f"modelo_anterior {settings.previous_claude_model}")
    if settings.opus_to_review is not None:
        lines.append(f"opus_por_revisar {settings.opus_to_review}")
    return "".join(f"{line}\n" for line in lines)


# ------------------------------------------------------------------ como servidor


def _as_server(action: Callable[[OperatorContainer], Awaitable[str]]) -> int:
    """Ejecuta un cambio con el rol ``kapataz_operator`` y escribe lo que ha pasado."""

    async def run() -> str:
        container = build_operator_container(OperatorSettings())
        try:
            return await action(container)
        finally:
            await container.aclose()

    sys.stdout.write(f"{asyncio.run(run())}\n")
    return EXIT_OK


def _create_user(email: str) -> int:
    password = _read_password(sys.stdin)

    async def create(container: OperatorContainer) -> str:
        user_id = await container.administer.create_courtesy_account(_SERVER, email, password)
        return f"Cuenta creada. user_id={user_id}"

    return _as_server(create)


def _remove_second_factor() -> int:
    email = EmailAddress.parse(_read_email(sys.stdin))

    async def remove(container: OperatorContainer) -> str:
        user_id = await container.operator.remove_second_factor(email)
        return f"Segundo factor quitado y apuntado. user_id={user_id}"

    return _as_server(remove)


def _set(setting: PlatformSetting, value: str, *, legal_closed: bool) -> int:
    async def change(container: OperatorContainer) -> str:
        changed = await container.administer.change_setting(
            _SERVER, setting, value, legal_closed=legal_closed
        )
        return f"{setting.value}: {'cambiado y apuntado' if changed else 'ya valía eso'}."

    return _as_server(change)


def _activate_model(name: str, prices: ModelPrices, *, reviewed: bool) -> int:
    async def activate(container: OperatorContainer) -> str:
        await container.administer.activate_model(_SERVER, name, prices, reviewed=reviewed)
        return "Modelo activado y apuntado. Repite la evaluación antes de usarlo (ADR-031)."

    return _as_server(activate)


def _revert_model() -> int:
    async def revert(container: OperatorContainer) -> str:
        await container.administer.revert_model(_SERVER)
        return "Modelo anterior en uso, y apuntado."

    return _as_server(revert)


def _set_account_limit(tenant_id: TenantId, tokens: int | None) -> int:
    limit = None if tokens is None else MonthlyTokenLimit(tokens)

    async def change(container: OperatorContainer) -> str:
        changed = await container.administer.change_account_limit(_SERVER, tenant_id, limit)
        return f"Límite de la cuenta {'cambiado y apuntado' if changed else 'sin cambios'}."

    return _as_server(change)


def _allow_email() -> int:
    email = _read_email(sys.stdin)

    async def allow(container: OperatorContainer) -> str:
        return f"Email habilitado. id={await container.administer.allow_email(_SERVER, email)}"

    return _as_server(allow)


def _disallow_email(email_id: UUID) -> int:
    async def disallow(container: OperatorContainer) -> str:
        await container.administer.disallow_email(_SERVER, email_id)
        return "Email quitado de los habilitados."

    return _as_server(disallow)


def _set_up_platform_admin(*, is_new: bool, asks_password: bool) -> int:
    email = _read_email(sys.stdin)
    password = _read_password(sys.stdin) if asks_password else None

    async def set_up(container: OperatorContainer) -> str:
        use_case = container.set_up_admin
        if is_new and password is not None:
            setup = await use_case.prepare_new(email, password)
        else:
            setup = await use_case.prepare_renewal(email, password)
        await _check_code(container, setup)
        done = "creado" if is_new else "con otro segundo factor, y sus sesiones cerradas"
        return f"Superadministrador {done}. id={setup.admin_id}"

    return _as_server(set_up)


async def _check_code(container: OperatorContainer, setup: AdminSetup) -> None:
    """Enseña el secreto y no guarda nada hasta que un código de la app coincide."""
    sys.stderr.write(
        "Añade esta cuenta a tu app de códigos. No se vuelve a enseñar.\n"
        f"  Clave: {setup.secret}\n  Enlace: {setup.app_uri}\n"
    )
    for left in reversed(range(_CODE_ATTEMPTS)):
        code = await asyncio.to_thread(_read_line, sys.stdin, "Código de la app")
        try:
            await container.set_up_admin.finish(setup, code)
        except WrongPlatformCodeError as error:
            if not left:
                raise
            sys.stderr.write(f"{error}\n")
        else:
            return


# ------------------------------------------------------------------ órdenes


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kapataz-admin", description="Administración de Kapataz")
    commands = parser.add_subparsers(dest="command", required=True)
    tools, operator = "[kapataz-tools]", "[kapataz-operator]"

    reindex = commands.add_parser(
        "reindex", help=f"{tools} Reindexa la búsqueda de una cuenta (ADR-007)."
    )
    reindex.add_argument("--account-id", required=True, type=UUID)
    verify = commands.add_parser(
        "verify-billing-chain", help=f"{tools} Verifica la cadena de registros (RN-F-07)."
    )
    verify.add_argument("--account-id", required=True, type=UUID)
    forget = commands.add_parser(
        "forget-former-data",
        help=f"{tools} Quita un dato que ya no está en una ficha ni en «Mis datos».",
    )
    forget.add_argument("--account-id", required=True, type=UUID)
    commands.add_parser("show-settings", help=f"{tools} Enseña los ajustes de la plataforma.")

    create = commands.add_parser(
        "create-user", help=f"{operator} Crea una cuenta de cortesía ya verificada (RN-13)."
    )
    create.add_argument("--email", required=True)
    commands.add_parser(
        "remove-second-factor",
        help=f"{operator} Quita el segundo factor de una cuenta. Comprueba antes quién lo pide.",
    )
    commands.add_parser(
        "create-platform-admin", help=f"{operator} Crea un superadministrador (RF-SA-01)."
    )
    renew = commands.add_parser(
        "renew-platform-admin", help=f"{operator} Le da otro segundo factor a uno que ya existe."
    )
    renew.add_argument("--new-password", action="store_true", help="Pide además otra contraseña.")
    change = commands.add_parser("set", help=f"{operator} Cambia un ajuste de la plataforma.")
    change.add_argument("setting", type=PlatformSetting, choices=list(PlatformSetting))
    change.add_argument("value", nargs="?", default="", help="Vacío solo vale para support_email.")
    change.add_argument(
        "--legal-closed",
        action="store_true",
        help="Al abrir el registro: no queda ningún pendiente legal (RN-13).",
    )
    activate = commands.add_parser(
        "activate-model",
        help=f"{operator} Permite un modelo y lo usa. Precios, en dólares por millón de tokens.",
    )
    activate.add_argument("--model", required=True)
    for price in ("input", "output", "cache-write", "cache-read"):
        activate.add_argument(f"--{price}-price", required=True)
    activate.add_argument(
        "--reviewed", action="store_true", help="Se han mirado su retención y sus cambios."
    )
    commands.add_parser("revert-model", help=f"{operator} Vuelve al modelo anterior.")
    limit = commands.add_parser(
        "set-account-limit", help=f"{operator} Límite mensual de IA de una cuenta (RF-SA-03)."
    )
    limit.add_argument("--account-id", required=True, type=UUID)
    amount = limit.add_mutually_exclusive_group(required=True)
    amount.add_argument("--tokens", type=int)
    amount.add_argument("--default", action="store_true", help="Vuelve al de la plataforma.")
    commands.add_parser(
        "allow-email", help=f"{operator} Deja registrarse a un email con el registro cerrado."
    )
    disallow = commands.add_parser(
        "disallow-email", help=f"{operator} Lo quita. El id lo da show-settings."
    )
    disallow.add_argument("--id", required=True, type=UUID)
    return parser


def _prices(args: argparse.Namespace) -> ModelPrices:
    return ModelPrices.parse(
        input=args.input_price,
        output=args.output_price,
        cache_creation=args.cache_write_price,
        cache_read=args.cache_read_price,
    )


# Qué se dice si falla y qué se ejecuta, por orden.
_COMMANDS: Final[dict[str, tuple[str, Callable[[argparse.Namespace], int]]]] = {
    "reindex": (
        "No se ha reindexado la cuenta",
        lambda args: _reindex(TenantId(args.account_id)),
    ),
    "verify-billing-chain": (
        "No se ha verificado la cadena",
        lambda args: _verify_billing_chain(TenantId(args.account_id)),
    ),
    "forget-former-data": (
        "No se ha quitado el dato",
        lambda args: _forget_former_data(TenantId(args.account_id)),
    ),
    "show-settings": ("No se han leído los ajustes", lambda _: _show_settings()),
    "create-user": ("No se ha creado la cuenta", lambda args: _create_user(args.email)),
    "remove-second-factor": (
        "No se ha quitado el segundo factor",
        lambda _: _remove_second_factor(),
    ),
    "create-platform-admin": (
        "No se ha creado el superadministrador",
        lambda _: _set_up_platform_admin(is_new=True, asks_password=True),
    ),
    "renew-platform-admin": (
        "No se ha renovado el superadministrador",
        lambda args: _set_up_platform_admin(is_new=False, asks_password=args.new_password),
    ),
    "set": (
        "No se ha cambiado el ajuste",
        lambda args: _set(args.setting, args.value, legal_closed=args.legal_closed),
    ),
    "activate-model": (
        "No se ha activado el modelo",
        lambda args: _activate_model(args.model, _prices(args), reviewed=args.reviewed),
    ),
    "revert-model": ("No se ha cambiado el modelo", lambda _: _revert_model()),
    "set-account-limit": (
        "No se ha cambiado el límite",
        lambda args: _set_account_limit(TenantId(args.account_id), args.tokens),
    ),
    "allow-email": ("No se ha habilitado el email", lambda _: _allow_email()),
    "disallow-email": ("No se ha quitado el email", lambda args: _disallow_email(args.id)),
}


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    configure_logging()
    failure, run = _COMMANDS[args.command]
    return _guarded(failure, lambda: run(args))


if __name__ == "__main__":
    raise SystemExit(main())
