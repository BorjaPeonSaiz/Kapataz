"""Las tareas de los emails y de la limpieza del acceso, sin PostgreSQL (ADR-025, ADR-026)."""

import asyncio
import json
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from kapataz import bootstrap
from kapataz.application.ports.email import AccountEmailKind, EmailDeliveryError
from kapataz.application.use_cases.purge_access_data import PurgeAccessData
from kapataz.application.use_cases.send_account_email import SendAccountEmail
from kapataz.infrastructure.queue.sql_queue import EMAIL_QUEUE, SEND_EMAIL_TASK
from kapataz.infrastructure.queue.worker_app import (
    EMAIL_RETRY,
    EMAIL_WORKER_QUEUES,
    MAX_RETRIES,
    PURGE_ACCESS_CONTEXT_KEY,
    PURGE_ACCESS_CRON,
    PURGE_ACCESS_TASK,
    SEND_EMAIL_CONTEXT_KEY,
    WORKER_QUEUES,
    InvalidJobError,
    RetryEmailError,
    _run_together,
    build_procrastinate_app,
    purge_access_data_task,
    send_account_email_task,
)
from tests.access_support import Access, new_ip
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import STRONG_PASSWORD, make_settings

pytestmark = [pytest.mark.req("RF-AC-01"), pytest.mark.req("RF-AC-03")]

EMAIL = "marta.ejemplo@example.com"


@dataclass
class FakeJob:
    id: int = 7
    attempts: int = 0


@dataclass
class FakeContext:
    job: FakeJob = field(default_factory=FakeJob)
    additional_context: dict[str, Any] = field(default_factory=dict)


def _send(use_case: object | None, **args: Any) -> None:
    context = FakeContext(additional_context={SEND_EMAIL_CONTEXT_KEY: use_case})
    asyncio.run(send_account_email_task(context, **args))  # type: ignore[arg-type]


def _lines(captured_logs) -> list[dict[str, Any]]:
    return [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]


@pytest.mark.req("RNF-01")
@pytest.mark.owasp("A09")
def test_envia_y_solo_apunta_el_tipo_y_la_peticion(captured_logs):
    access = Access(MemoryUnitOfWorkFactory())

    async def queued():
        await access.register.execute(EMAIL, STRONG_PASSWORD, ip=new_ip())
        return await access.jobs.take()

    [(kind, reference)] = asyncio.run(queued())
    _send(access.send, kind=kind.value, reference=str(reference))

    [sent] = access.email.sent
    last = _lines(captured_logs)[-1]
    assert (last["event"], last["enviado"]) == ("email_terminado", True)
    assert (last["kind"], last["reference"]) == ("email_verification", str(reference))
    logs = captured_logs.getvalue()
    assert EMAIL not in logs
    assert sent.url.split("token=")[1] not in logs


@pytest.mark.req("RNF-01")
@pytest.mark.owasp("A09")
def test_un_fallo_del_smtp_se_reintenta_sin_dejar_el_destinatario(captured_logs):
    class Failing:
        async def execute(self, kind, reference):
            msg = f"550 rechazado: {EMAIL}"
            raise EmailDeliveryError(msg)

    with pytest.raises(RetryEmailError) as raised:
        _send(Failing(), kind="password_reset", reference=str(uuid4()))

    # procrastinate registra la excepción de la tarea: tampoco puede llevar la de origen.
    assert str(raised.value) == "EmailDeliveryError"
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__
    [line] = _lines(captured_logs)
    assert (line["event"], line["error_type"]) == ("email_no_enviado", "EmailDeliveryError")
    assert EMAIL not in captured_logs.getvalue()


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"kind": "password_reset"},
        {"kind": "otro", "reference": str(uuid4())},
        {"kind": "password_reset", "reference": EMAIL},
    ],
)
def test_una_tarea_mal_formada_se_rechaza_sin_reintentos_ni_argumentos_en_el_log(
    args, captured_logs
):
    with pytest.raises(InvalidJobError):
        _send(object(), **args)

    [line] = _lines(captured_logs)
    assert line["event"] == "tarea_rechazada"
    assert EMAIL not in captured_logs.getvalue()


def test_sin_configurar_el_envio_la_tarea_falla():
    with pytest.raises(InvalidJobError):
        _send(None, kind=AccountEmailKind.PASSWORD_CHANGED.value, reference=str(uuid4()))


def test_los_emails_van_por_su_cola_y_se_reintentan():
    app = build_procrastinate_app("postgresql://kapataz_app:x@localhost/kapataz")
    task = app.tasks[SEND_EMAIL_TASK]

    assert task.queue == EMAIL_QUEUE
    assert task.retry_strategy is EMAIL_RETRY
    assert EMAIL_RETRY.max_attempts == MAX_RETRIES
    assert EMAIL_RETRY.retry_exceptions == {RetryEmailError}
    # Con su propio worker: un PDF con OCR no puede retrasar un enlace.
    assert EMAIL_WORKER_QUEUES == (EMAIL_QUEUE,)
    assert EMAIL_QUEUE not in WORKER_QUEUES


def _purge(use_case: PurgeAccessData | None) -> None:
    context = FakeContext(additional_context={PURGE_ACCESS_CONTEXT_KEY: use_case})
    asyncio.run(purge_access_data_task(context, timestamp=0))  # type: ignore[arg-type]


@pytest.mark.req("RNF-01")
def test_la_limpieza_borra_a_las_24_horas_de_caducar_o_de_usarse(captured_logs):
    factory = MemoryUnitOfWorkFactory()
    access = Access(factory)
    purge = PurgeAccessData(factory, access.clock)

    async def fill() -> None:
        # Una usada, otra sin usar (caduca a las 24 horas) y sus contadores.
        await access.sign_up(EMAIL)
        await access.register.execute("luis@example.com", STRONG_PASSWORD, ip=new_ip())

    asyncio.run(fill())
    access.clock.advance(timedelta(hours=24))
    _purge(purge)
    assert (len(factory.state.verifications), len(factory.state.auth_throttles)) == (2, 4)

    access.clock.advance(timedelta(seconds=1))
    _purge(purge)
    # Queda la que no se usó, ya caducada: le faltan sus 24 horas.
    [(pending, _)] = factory.state.verifications.values()
    assert (pending.email, factory.state.auth_throttles) == ("luis@example.com", {})

    access.clock.advance(timedelta(hours=24))
    _purge(purge)
    assert factory.state.verifications == {}
    done = [line for line in _lines(captured_logs) if line["event"] == "limpieza_acceso"]
    assert [(line["peticiones"], line["contadores"]) for line in done] == [(1, 4), (1, 0)]


def test_la_limpieza_sin_configurar_no_hace_nada(captured_logs):
    _purge(None)

    [line] = _lines(captured_logs)
    assert line["event"] == "limpieza_acceso_sin_configurar"


def test_la_limpieza_es_periodica_cada_hora():
    app = build_procrastinate_app("postgresql://kapataz_app:x@localhost/kapataz")
    task = app.tasks[PURGE_ACCESS_TASK]

    assert (task.queue, task.queueing_lock) == ("mantenimiento", PURGE_ACCESS_TASK)
    periodic = {p.periodic_id: p for p in app.periodic_registry.periodic_tasks.values()}
    assert periodic["limpieza-acceso"].cron == PURGE_ACCESS_CRON == "23 * * * *"


def test_el_proceso_del_worker_lleva_el_envio_de_emails_y_la_limpieza(monkeypatch):
    """Sin ellos, la cola «correo» no la atiende nadie y el latido sigue bien."""
    received: dict[str, object] = {}

    async def fake_run_worker(*_: object, **kwargs: object) -> None:
        received.update(kwargs)

    monkeypatch.setattr(bootstrap, "run_worker", fake_run_worker)
    asyncio.run(bootstrap.run_worker_process(make_settings()))

    assert isinstance(received["send_email"], SendAccountEmail)
    assert isinstance(received["purge_access"], PurgeAccessData)


@pytest.mark.parametrize("fails", [True, False], ids=["con un error", "sin error"])
def test_si_un_worker_se_para_se_para_el_otro(fails):
    stopped: list[str] = []

    async def ends() -> None:
        if fails:
            raise ConnectionError

    async def never_ends() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append("general")

    async def run() -> None:
        await asyncio.wait_for(_run_together(never_ends(), ends(), wait=True), timeout=5)

    with pytest.raises(ConnectionError) if fails else nullcontext():
        asyncio.run(run())
    assert stopped == ["general"]
