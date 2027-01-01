"""El servidor de las pruebas de navegador (Playwright, ADR-013 y ADR-027).

    uv run python -m tests.browser.server

La app de verdad, con PostgreSQL, el worker y el build de Vue, y tres cambios: la
IA responde con guion (``ScriptedLlm``), los emails se quedan en un buzón en
memoria y el reloj empieza siempre el mismo día. Con el del sistema, los números y
los vencimientos cambiarían con el año.

En otro puerto, y nunca en la app, lo que las pruebas necesitan y no se puede
hacer desde la interfaz: leer el buzón, crear una cuenta con la demostración
cargada (la única en la que se emiten facturas, RN-13) y dar de alta un
superadministrador, que solo se crea en el servidor (ADR-031).

Una versión nueva de la PWA la pide cada prueba para su navegador, con una cookie
(``NewVersion``): si fuera para todos, le saldría el aviso a la que corre a la vez.

Usa su propio PostgreSQL desechable (skill kapataz-verificar, §4). Lo arranca
``frontend/playwright.config.ts``; en el CI, el job «imagen», dentro de la imagen
construida.
"""

import asyncio
import os
import secrets
import sys
import tempfile
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final
from unittest.mock import patch

import pyotp
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import text
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

BACKEND: Final = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND / "tools"))

from kapataz import bootstrap  # noqa: E402
from kapataz.application.use_cases.admin.platform_admins import SetUpPlatformAdmin  # noqa: E402
from kapataz.application.use_cases.platform.administer import AdministerPlatform  # noqa: E402
from kapataz.domain.accounts.email_address import EmailAddress  # noqa: E402
from kapataz.domain.platform.admin import ServerAuthor  # noqa: E402
from kapataz.domain.platform.settings import PlatformSetting  # noqa: E402
from kapataz.infrastructure.email.smtp_email import SmtpEmail  # noqa: E402
from kapataz.infrastructure.llm.fake_llm import FakeReply, FakeToolCall  # noqa: E402
from kapataz.infrastructure.persistence.database import create_engine  # noqa: E402
from kapataz.infrastructure.persistence.platform_changes import (  # noqa: E402
    SqlPlatformOperator,
)
from kapataz.infrastructure.persistence.unit_of_work import (  # noqa: E402
    SqlAlchemyUnitOfWorkFactory,
)
from kapataz.infrastructure.security.argon2_hasher import Argon2PasswordHasher  # noqa: E402
from kapataz.infrastructure.settings import Settings  # noqa: E402
from seed_demo import seed_demo  # noqa: E402
from synthetic.model import Trade  # noqa: E402
from tests.browser.scripted_llm import ScriptedLlm  # noqa: E402

# El PostgreSQL desechable de estas pruebas: el mismo en local y en el CI.
DATABASE_URL: Final = "postgresql+asyncpg://kapataz_app:app-ci@127.0.0.1:55442/kapataz_e2e"
MIGRATION_URL: Final = "postgresql+asyncpg://kapataz_owner:owner-ci@127.0.0.1:55442/kapataz_e2e"
OPERATOR_URL: Final = (
    "postgresql+asyncpg://kapataz_operator:operator-ci@127.0.0.1:55442/kapataz_e2e"
)
APP_PORT: Final = 8010
IMAGE_DEMO_FILES: Final = Path("/opt/kapataz/demo")
REPO_DEMO_FILES: Final = BACKEND.parent / "samples"
SUPPORT_PORT: Final = 8011
# Después de la facturación de ejemplo de la demostración (julio de 2026).
START: Final = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)
# Un particular de los datos de ejemplo del electricista, con un nombre que no se repite.
CUSTOMER: Final = "Tiburcio Garrido Alfaro"

SCRIPTS: Final[Mapping[str, tuple[FakeReply, ...]]] = {
    "me deben": (
        FakeReply(tool_calls=(FakeToolCall("pendientes_de_cobro", {}),)),
        FakeReply(text="Estas son las facturas que tienes pendientes de cobro."),
    ),
    "puntos de luz": (
        FakeReply(tool_calls=(FakeToolCall("buscar_clientes", {"texto": CUSTOMER}),)),
        FakeReply(
            tool_calls=(
                FakeToolCall(
                    "proponer_presupuesto",
                    {
                        "cliente_id": "c1",
                        "lineas": [
                            {"concepto": "Punto de luz sencillo", "cantidad": "3", "unidad": "ud"}
                        ],
                    },
                ),
            )
        ),
        FakeReply(text="Te dejo la propuesta para que la revises."),
    ),
}


class RunningClock:
    """Empieza en ``START`` y corre a su ritmo: las sesiones y los plazos avanzan."""

    def __init__(self) -> None:
        self._started = time.monotonic()

    def now(self) -> datetime:
        return START + timedelta(seconds=time.monotonic() - self._started)


class Mailbox(SmtpEmail):
    """Los emails que mandaría la app, con sus textos, sin salir de este proceso."""

    def __init__(self) -> None:
        super().__init__("buzon", 0, "buzon@example.com")
        self.sent: list[dict[str, str]] = []

    async def _deliver(self, to: EmailAddress, subject: str, body: str) -> None:
        self.sent.append({"to": to.value, "subject": subject, "body": body})


class NewVersion:
    """Con la cookie ``version-nueva``, un ``sw.js`` distinto: hay un despliegue nuevo."""

    COOKIE: Final = "version-nueva"
    CHANGE: Final = b"\n// version-nueva\n"

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["path"] != "/sw.js"
            or self.COOKIE not in Request(scope).cookies
        ):
            await self.app(scope, receive, send)
            return

        async def send_changed(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["content-length"] = str(int(headers["content-length"]) + len(self.CHANGE))
            elif not message.get("more_body", False):
                message["body"] = message.get("body", b"") + self.CHANGE
            await send(message)

        await self.app(scope, receive, send_changed)


def _migrate() -> None:
    os.environ["DATABASE_MIGRATION_URL"] = MIGRATION_URL
    config = Config(str(BACKEND / "alembic.ini"))
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")


def _settings(files: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="local",
        database_url=DATABASE_URL,
        secret_key=SecretStr(secrets.token_hex(32)),
        pending_action_secret=SecretStr(secrets.token_hex(32)),
        public_base_url=f"http://127.0.0.1:{APP_PORT}",
        cookie_secure=False,
        llm_backend="fake",
        email_backend="fake",
        embeddings_model=None,
        # Aunque esté en el entorno: con ella, la ingesta del worker llamaría a Claude.
        anthropic_api_key=None,
        uploads_dir=files,
        voice_audio_dir=files,
        # En el CI, los que lleva la imagen; en local, los del repositorio.
        demo_files_dir=IMAGE_DEMO_FILES if IMAGE_DEMO_FILES.is_dir() else REPO_DEMO_FILES,
    )


def build_support(settings: Settings, mailbox: Mailbox, clock: RunningClock) -> FastAPI:
    app = FastAPI()
    uow_factory = SqlAlchemyUnitOfWorkFactory(create_engine(DATABASE_URL))
    operator = SqlPlatformOperator(create_engine(OPERATOR_URL))
    accounts = AdministerPlatform(operator, Argon2PasswordHasher())
    admins = SetUpPlatformAdmin(
        operator, Argon2PasswordHasher(), bootstrap.build_second_factor_codes(settings), clock
    )

    def code_at(secret: str, offset: int) -> str:
        return pyotp.TOTP(secret).at(clock.now(), counter_offset=offset)

    @app.get("/emails/{address}")
    def emails(address: str) -> list[dict[str, str]]:
        return [email for email in mailbox.sent if email["to"] == address]

    @app.get("/now")
    def now() -> str:
        return clock.now().isoformat()

    @app.get("/codes/{secret}")
    def second_factor_code(secret: str, *, current: bool = False) -> str:
        """El código siguiente al de ahora: la app lo admite, y el de ahora puede estar usado."""
        return code_at(secret, 0 if current else 1)

    @app.post("/admins")
    async def admin() -> dict[str, str]:
        """Un superadministrador nuevo. Gasta el código anterior al de ahora."""
        email = f"admin-{secrets.token_hex(6)}@example.com"
        password = secrets.token_urlsafe(16)
        setup = await admins.prepare_new(email, password)
        await admins.finish(setup, code_at(setup.secret, -1))
        return {"email": email, "password": password, "secret": setup.secret}

    @app.post("/accounts")
    async def account(*, demo: bool = True) -> dict[str, str]:
        """Una cuenta verificada; con ``demo``, con los datos de ejemplo del electricista."""
        email = f"demo-{secrets.token_hex(6)}@example.com"
        password = secrets.token_urlsafe(16)
        await accounts.create_courtesy_account(ServerAuthor(), email, password)
        # Sin el histórico importado: estas pruebas no lo miran y cargarlo tarda más.
        if demo:
            await seed_demo(uow_factory, clock, account=email, trade=Trade.ELECTRICIAN)
        return {"email": email, "password": password, "customer": CUSTOMER}

    return app


async def _reset_attempts() -> None:
    # Una IP para todo y un reloj que vuelve a empezar: contarían las pasadas anteriores.
    engine = create_engine(DATABASE_URL)
    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM public.auth_throttles"))
    await engine.dispose()


async def _open_registration() -> None:
    """Nace cerrado (RN-13), y estas pruebas se registran."""
    operator = SqlPlatformOperator(create_engine(OPERATOR_URL))
    await AdministerPlatform(operator, Argon2PasswordHasher()).change_setting(
        ServerAuthor(), PlatformSetting.REGISTRATION_OPEN, "true", legal_closed=True
    )


async def serve(settings: Settings, mailbox: Mailbox, clock: RunningClock, files: Path) -> None:
    await _reset_attempts()
    await _open_registration()
    servers = [
        uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        for app, port in (
            (NewVersion(bootstrap.build_app(settings)), APP_PORT),
            (build_support(settings, mailbox, clock), SUPPORT_PORT),
        )
    ]
    async with asyncio.TaskGroup() as group:
        group.create_task(bootstrap.run_worker_process(settings, heartbeat_path=files / "latido"))
        for server in servers:
            group.create_task(server.serve())


def main() -> None:
    _migrate()
    mailbox, clock = Mailbox(), RunningClock()
    llm = ScriptedLlm(SCRIPTS, delay_seconds=0.02)
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory,
        patch.multiple(
            bootstrap,
            SystemClock=lambda: clock,
            build_email=lambda _settings: mailbox,
            build_llm=lambda _settings, _ai_settings: llm,
        ),
    ):
        files = Path(directory)
        # psycopg, el de la cola, no funciona con el bucle por defecto de Windows.
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        asyncio.run(serve(_settings(files), mailbox, clock, files), loop_factory=factory)


if __name__ == "__main__":
    main()
