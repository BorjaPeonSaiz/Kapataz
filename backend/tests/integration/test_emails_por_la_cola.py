"""Los emails de la cuenta con PostgreSQL y el worker de verdad (F-03, ADR-025, ADR-026).

El arnés de la API hace de worker en las demás pruebas (``deliver_emails``).
Aquí los envía ``run_worker``, con procrastinate y sus dos workers.
"""

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from kapataz.application.ports.email import AccountEmailKind, EmailDeliveryError
from kapataz.application.use_cases.account_links import AccountLinkBuilder
from kapataz.application.use_cases.ingest_document import IngestDocument
from kapataz.application.use_cases.purge_access_data import PurgeAccessData
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.application.use_cases.send_account_email import SendAccountEmail
from kapataz.infrastructure.llm.pending_interpreter import PendingInterpreter
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from kapataz.infrastructure.persistence.database import SqlDatabaseProbe
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from kapataz.infrastructure.queue.sql_queue import EMAIL_QUEUE, SEND_EMAIL_TASK
from kapataz.infrastructure.queue.worker_app import (
    build_procrastinate_app,
    procrastinate_conninfo,
    run_worker,
)
from tests.access_support import new_email
from tests.fakes.file_storage import MemoryFileStorage
from tests.fakes.recording import RecordingEmail
from tests.integration.conftest import APP_ROLE, OPERATOR_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.support import STRONG_PASSWORD, Harness, harness

pytestmark = [pytest.mark.req("RF-AC-01"), pytest.mark.req("RF-AC-03")]


class _AliveProbe:
    async def ping(self) -> bool:
        return True


@pytest.fixture
def app(database):
    # Las demás pruebas encolan emails que nadie envía: aquí solo cuentan los propios.
    run_sql(
        database,
        OWNER_ROLE,
        "DELETE FROM procrastinate.procrastinate_jobs WHERE queue_name = :q",
        {"q": EMAIL_QUEUE},
    )
    engine = database.engine(APP_ROLE)
    with harness(
        uow_factory=SqlAlchemyUnitOfWorkFactory(engine), database_probe=SqlDatabaseProbe(engine)
    ) as h:
        yield h


def _work(database, h: Harness, email: Any, heartbeat: Path) -> None:
    """El proceso del worker hasta vaciar las dos colas."""
    url = database.urls[APP_ROLE].render_as_string(hide_password=False)
    options = f"-c role={APP_ROLE}" if database.set_role else ""
    storage = MemoryFileStorage()
    asyncio.run(
        run_worker(
            build_procrastinate_app(procrastinate_conninfo(url), connection_options=options),
            IngestDocument(
                h.uow_factory,
                storage,
                ReadDocumentText(FakePdfText(["Factura"]), FakeOcr()),
                PendingInterpreter(),
                photos=FakePhotoConverter(),
            ),
            _AliveProbe(),
            heartbeat_path=heartbeat,
            wait=False,
            install_signal_handlers=False,
            send_email=SendAccountEmail(
                h.uow_factory, email, h.clock, AccountLinkBuilder("https://kapataz.test")
            ),
            purge_access=PurgeAccessData(h.uow_factory, h.clock),
        ),
        # psycopg no funciona con el bucle por defecto de Windows (test_cola.py).
        loop_factory=asyncio.SelectorEventLoop,
    )


def _jobs(database) -> list[tuple[Any, ...]]:
    return [
        tuple(row)
        for row in run_sql(
            database,
            OWNER_ROLE,
            "SELECT task_name, args, status::text, attempts, scheduled_at > now() "
            "FROM procrastinate.procrastinate_jobs WHERE queue_name = :q ORDER BY id",
            {"q": EMAIL_QUEUE},
        )
    ]


def _token(url: str) -> str:
    return parse_qs(urlsplit(url).query)["token"][0]


@pytest.mark.req("RNF-01")
def test_registrarse_verificar_y_recuperar_con_los_emails_del_worker(database, app, tmp_path):
    address, outbox = new_email(), RecordingEmail()
    app.post("/api/auth/register", {"email": address, "password": STRONG_PASSWORD})

    # P-13: en la tarea, que procrastinate registra, ni el email ni el token.
    [(task, args, status, attempts, _)] = _jobs(database)
    assert (task, status, attempts) == (SEND_EMAIL_TASK, "todo", 0)
    assert set(args) == {"kind", "reference"}
    assert address not in json.dumps(args)

    _work(database, app, outbox, tmp_path / "latido")
    assert _jobs(database) == []
    assert app.verify_email(_token(outbox.sent[-1].url)).status_code == 204

    app.post("/api/auth/request-password-reset", {"email": address})
    _work(database, app, outbox, tmp_path / "latido")
    body = {"token": _token(outbox.sent[-1].url), "new_password": "otra-contrasena-bien-larga"}
    assert app.post("/api/auth/reset-password", body).status_code == 204
    _work(database, app, outbox, tmp_path / "latido")

    assert [(sent.kind.value, str(sent.to)) for sent in outbox.sent] == [
        ("email_verification", address),
        ("password_reset", address),
        ("password_changed", address),
    ]


@pytest.mark.req("RF-AC-04")
def test_quitar_el_segundo_factor_desde_el_servidor_avisa_a_su_dueno(database, app, tmp_path):
    """La función de la 0036 encola por su cuenta: el worker tiene que entender su tarea."""
    address, outbox = new_email(), RecordingEmail()
    app.post("/api/auth/register", {"email": address, "password": STRONG_PASSWORD})
    _work(database, app, outbox, tmp_path / "latido")
    app.verify_email(_token(outbox.sent[-1].url))
    run_sql(
        database,
        OWNER_ROLE,
        "UPDATE users SET second_factor_secret = '\\x00', second_factor_last_step = 0, "
        "second_factor_activated_at = now() WHERE email = :e",
        {"e": address},
    )

    run_sql(database, OPERATOR_ROLE, "SELECT operator_remove_second_factor(:e)", {"e": address})
    _work(database, app, outbox, tmp_path / "latido")

    assert (outbox.sent[-1].kind, str(outbox.sent[-1].to)) == (
        AccountEmailKind.SECOND_FACTOR_REMOVED,
        address,
    )
    assert _jobs(database) == []


@pytest.mark.req("RF-SA-01")
@pytest.mark.owasp("A09")
def test_el_aviso_de_codigos_fallados_llega_al_superadministrador(database, app, tmp_path):
    """S10-39: lo encola y lo envía el rol de la app, que solo puede leer a los suyos."""
    address, outbox, admin = new_email(), RecordingEmail(), uuid4()
    run_sql(
        database,
        OPERATOR_ROLE,
        "SELECT operator_create_admin(:a, :e, 'x', '\\x00', 0)",
        {"a": admin, "e": address},
    )

    async def enqueue() -> None:
        async with app.uow_factory() as uow:
            await uow.account_emails.enqueue(AccountEmailKind.PLATFORM_CODE_FAILED, admin)
            await uow.commit()

    asyncio.run(enqueue())
    _work(database, app, outbox, tmp_path / "latido")

    assert [(sent.kind, str(sent.to)) for sent in outbox.sent] == [
        (AccountEmailKind.PLATFORM_CODE_FAILED, address)
    ]


@pytest.mark.req("RNF-01")
@pytest.mark.req("RNF-08")
@pytest.mark.owasp("A09")
def test_si_el_smtp_falla_se_reintenta_mas_tarde_y_no_queda_el_destinatario(
    database, app, tmp_path, captured_logs
):
    address = new_email()

    class Failing(RecordingEmail):
        async def send_email_verification(self, to, verification_url, support=None):
            msg = f"550 {to} {verification_url}"
            raise EmailDeliveryError(msg)

    app.post("/api/auth/register", {"email": address, "password": STRONG_PASSWORD})
    _work(database, app, Failing(), tmp_path / "latido")

    [(_, _, status, attempts, later)] = _jobs(database)
    assert (status, attempts, later) == ("todo", 1, True)
    logs = captured_logs.getvalue()
    assert "email_no_enviado" in logs
    assert address not in logs
    assert "token=" not in logs


def test_una_peticion_sin_nada_que_enviar_se_procesa_sin_mas(database, app, tmp_path):
    outbox = RecordingEmail()
    app.post("/api/auth/request-password-reset", {"email": new_email()})
    assert len(_jobs(database)) == 1

    _work(database, app, outbox, tmp_path / "latido")

    assert (_jobs(database), outbox.sent) == ([], [])


@pytest.mark.owasp("A08")
def test_una_tarea_mal_formada_falla_sin_reintentos_y_no_para_las_demas(database, app, tmp_path):
    address, outbox = new_email(), RecordingEmail()
    run_sql(
        database,
        OWNER_ROLE,
        "SELECT procrastinate.procrastinate_defer_jobs_v2(ARRAY[ROW(:q, :task, 0, NULL, NULL, "
        "CAST(:args AS jsonb), NULL, 'mutex')::procrastinate.procrastinate_job_to_defer_v2])",
        {
            "q": EMAIL_QUEUE,
            "task": SEND_EMAIL_TASK,
            "args": json.dumps({"kind": "otro", "reference": str(uuid4())}),
        },
    )
    app.post("/api/auth/register", {"email": address, "password": STRONG_PASSWORD})

    _work(database, app, outbox, tmp_path / "latido")

    assert [job[2:4] for job in _jobs(database)] == [("failed", 1)]
    assert [str(sent.to) for sent in outbox.sent] == [address]
