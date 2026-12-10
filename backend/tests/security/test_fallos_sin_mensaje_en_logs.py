"""Los fallos inesperados del chat, del progreso y de la API no escriben el mensaje de la excepción.

S6-05 (ADR-015, RNF-01): ``chat_fallido``, ``progreso_fallido`` y
``peticion_fallida`` registran el tipo de la excepción y su traza sin
mensajes. Un nombre o una dirección no tienen patrón que los enmascare, y un
``ValidationError`` de Pydantic cita ``input_value``: aunque llegaran en el
mensaje, no salen en el log.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import BaseModel, ValidationError

from kapataz.api.middleware import RequestContextMiddleware
from kapataz.api.sse import chat_events, progress_events
from kapataz.infrastructure.logging.exception_summary import (
    exception_summary,
    traceback_without_messages,
)
from tests.support import parse_sse

if TYPE_CHECKING:
    from kapataz.application.agent.events import AgentEvent
    from kapataz.application.use_cases.documents.watch_document_progress import ProgressEvent

pytestmark = [pytest.mark.req("RNF-01"), pytest.mark.owasp("A09")]

# Datos personales sintéticos que ningún patrón del enmascarado reconoce.
NAME = "Iris Rubio Hoz"
ADDRESS = "Calle del Pez 14, Laredo"
SECRET = f"{NAME}, {ADDRESS}"


class _Customer(BaseModel):
    nif: int


async def _raising[T](error: Exception) -> AsyncIterator[T]:
    """Un flujo sin eventos que falla con ``error``."""
    nothing: tuple[T, ...] = ()
    for event in nothing:
        yield event
    raise error


def _validation_error() -> ValidationError:
    try:
        _Customer.model_validate({"nif": SECRET})
    except ValidationError as error:
        return error
    raise AssertionError  # pragma: no cover - siempre falla la validación


def _lines(captured_logs) -> list[dict[str, Any]]:
    return [json.loads(line) for line in captured_logs.getvalue().splitlines() if line.strip()]


def _assert_logged_without_secret(captured_logs, event: str, kind: str) -> None:
    output = captured_logs.getvalue()
    [line] = [line for line in _lines(captured_logs) if line["event"] == event]
    assert line["tipo"] == kind
    assert "Traceback (most recent call last)" in line["traza"]
    assert line["traza"].endswith(kind)
    assert "exception" not in line
    for secret in (NAME, ADDRESS, "input_value"):
        assert secret not in output


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (ValueError(f"no cuadra el total de {SECRET}"), "builtins.ValueError"),
        (_validation_error(), "pydantic_core._pydantic_core.ValidationError"),
    ],
    ids=["valueerror", "validationerror"],
)
def test_chat_fallido_registra_el_tipo_y_la_traza_sin_el_mensaje(captured_logs, error, kind):
    async def drain() -> str:
        events: AsyncIterator[AgentEvent] = _raising(error)
        return "".join([chunk async for chunk in chat_events(events)])

    [(name, _)] = parse_sse(asyncio.run(drain()))

    assert name == "error"
    _assert_logged_without_secret(captured_logs, "chat_fallido", kind)


def test_progreso_fallido_registra_el_tipo_y_la_traza_sin_el_mensaje(captured_logs):
    async def drain() -> list[str]:
        events: AsyncIterator[ProgressEvent] = _raising(RuntimeError(f"documento de {SECRET}"))
        return [chunk async for chunk in progress_events(events)]

    assert asyncio.run(drain()) == []
    _assert_logged_without_secret(captured_logs, "progreso_fallido", "builtins.RuntimeError")


def test_peticion_fallida_registra_el_tipo_y_la_traza_sin_el_mensaje(captured_logs):
    def lookup() -> None:
        raise KeyError(NAME)

    async def app(_scope: Any, _receive: Any, _send: Any) -> None:
        try:
            lookup()
        except KeyError as cause:
            message = f"cliente {ADDRESS}"
            raise ValueError(message) from cause

    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b""}

    scope = {"type": "http", "method": "GET", "path": "/api/algo", "headers": []}
    middleware: Any = RequestContextMiddleware(app)
    asyncio.run(middleware(scope, receive, send))

    assert sent[0]["status"] == 500
    _assert_logged_without_secret(captured_logs, "peticion_fallida", "builtins.ValueError")
    # La causa encadenada sale con su tipo, también sin mensaje.
    [line] = [line for line in _lines(captured_logs) if line["event"] == "peticion_fallida"]
    assert "builtins.KeyError" in line["traza"]


class _DriverError(Exception):
    """Como el de asyncpg: el SQLSTATE y los objetos del esquema, y el DETAIL en el mensaje."""

    sqlstate = "23514"
    constraint_name = "ck_customers_prueba"
    table_name = "customers"


class _WrappedError(Exception):
    """Como el DBAPIError de SQLAlchemy: el del driver en ``orig``."""

    def __init__(self, orig: Exception) -> None:
        super().__init__(f"(driver) {orig}")
        self.orig = orig


def test_de_un_error_de_la_base_de_datos_queda_el_sqlstate_sin_el_detail():
    error = _WrappedError(_DriverError(f"DETAIL: Failing row contains ({SECRET})."))

    summary = exception_summary(error)

    assert summary["tipo"].endswith("_WrappedError")
    assert "sqlstate=23514" in summary["traza"]
    assert "restriccion=ck_customers_prueba" in summary["traza"]
    assert "tabla=customers" in summary["traza"]
    assert NAME not in summary["traza"]
    assert "DETAIL" not in summary["traza"]


def test_las_notas_y_los_grupos_tampoco_llevan_mensajes():
    inner = ValueError(SECRET)
    inner.add_note(f"nota con {NAME}")
    group = ExceptionGroup(f"grupo de {NAME}", [inner, TypeError(ADDRESS)])

    trace = traceback_without_messages(group)

    assert "builtins.ExceptionGroup" in trace
    assert "builtins.ValueError" in trace
    assert "builtins.TypeError" in trace
    for secret in (NAME, ADDRESS):
        assert secret not in trace
