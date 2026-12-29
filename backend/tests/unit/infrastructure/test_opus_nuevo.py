"""La comprobación diaria de un Opus nuevo: avisa y nunca lo activa (RF-SA-02, ADR-005)."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest
from anthropic.types import ModelInfo
from pydantic import SecretStr

from kapataz.application.ports.platform import PublishedModel
from kapataz.application.use_cases.platform.check_newest_opus import CheckNewestOpus
from kapataz.bootstrap import build_check_newest_opus
from kapataz.infrastructure.llm.model_catalog import ClaudeModelCatalog
from kapataz.infrastructure.queue.worker_app import (
    CHECK_OPUS_CONTEXT_KEY,
    CHECK_OPUS_TASK,
    build_procrastinate_app,
    check_newest_opus_task,
)
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.support import START, make_settings
from tests.unit.infrastructure.test_tareas_de_acceso import FakeContext

if TYPE_CHECKING:
    import anthropic

pytestmark = pytest.mark.req("RF-SA-02")


class _Catalog:
    def __init__(self, result: PublishedModel | Exception | None) -> None:
        self._result = result

    async def newest_opus(self) -> PublishedModel | None:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


class _Models:
    def __init__(self, *models: ModelInfo) -> None:
        self._models = models
        self.asked: dict[str, Any] = {}

    def list(self, **asked: Any) -> "_Models":
        self.asked = asked
        return self

    async def __aiter__(self):
        for model in self._models:
            yield model


def _model(name: str, line: str, days: int) -> ModelInfo:
    # Sin validar: solo importan los tres campos que se leen.
    values: dict[str, Any] = {"id": name, "line": line, "created_at": START + timedelta(days=days)}
    return ModelInfo.model_construct(**values)


def _run(check: CheckNewestOpus | None) -> None:
    context = FakeContext(additional_context={CHECK_OPUS_CONTEXT_KEY: check})
    asyncio.run(check_newest_opus_task(context, timestamp=0))  # type: ignore[arg-type]


def _newest(*models: ModelInfo) -> tuple[PublishedModel | None, _Models]:
    listed = _Models(*models)
    client = cast("anthropic.AsyncAnthropic", type("Client", (), {"models": listed})())
    catalog = ClaudeModelCatalog(SecretStr("clave-inventada"), client=client)
    assert "clave" not in repr(catalog)
    return asyncio.run(catalog.newest_opus()), listed


def test_elige_el_opus_activo_mas_reciente_por_su_fecha_y_no_por_su_nombre():
    newest, listed = _newest(
        _model("opus-9", "opus", 1),
        _model("opus-10", "opus", 2),
        _model("otra-linea-con-opus-en-el-nombre", "sonnet", 3),
    )
    assert newest == PublishedModel("opus-10", START + timedelta(days=2))
    assert listed.asked == {"lifecycle": ["active"]}


def test_un_opus_sin_fecha_queda_en_el_log(captured_logs):
    undated = _model("opus-11", "opus", 0)
    undated.created_at = datetime.fromtimestamp(0, UTC)
    newest, _ = _newest(undated, _model("opus-10", "opus", 1))
    assert newest is not None
    assert newest.name == "opus-10"
    logs = captured_logs.getvalue()
    assert "opus_sin_fecha_de_publicacion" in logs
    assert "opus-11" in logs
    assert "opus-10" not in logs


def test_sin_ningun_opus_no_dice_nada():
    assert _newest(_model("otro", "haiku", 1))[0] is None


def test_apunta_el_nuevo_sin_cambiar_el_modelo_ni_la_lista(captured_logs):
    factory = MemoryUnitOfWorkFactory()
    factory.set_platform(claude_model="opus-1")
    check = CheckNewestOpus(factory, _Catalog(PublishedModel("opus-2", START)))

    _run(check)

    settings = factory.state.platform_settings[1]
    assert (settings.claude_model, settings.models) == ("opus-1", ())
    assert settings.opus_to_review == "opus-2"
    assert factory.state.platform_changes == {}
    assert '"por_revisar": true' in captured_logs.getvalue()


def test_un_fallo_de_la_api_no_tumba_la_tarea_ni_escribe_su_mensaje(captured_logs):
    check = CheckNewestOpus(MemoryUnitOfWorkFactory(), _Catalog(RuntimeError("clave-secreta")))
    _run(check)
    output = captured_logs.getvalue()
    assert "opus_nuevo_sin_comprobar" in output
    assert "clave-secreta" not in output


def test_sin_clave_de_la_api_no_se_pregunta_nada(captured_logs):
    without_key = make_settings(anthropic_api_key=None)
    assert build_check_newest_opus(without_key, MemoryUnitOfWorkFactory()) is None
    _run(None)
    assert "opus_nuevo_sin_clave" in captured_logs.getvalue()


def test_se_comprueba_una_vez_al_dia():
    app = build_procrastinate_app("postgresql://kapataz_app:x@localhost/kapataz")
    task = app.tasks[CHECK_OPUS_TASK]
    assert (task.queue, task.queueing_lock) == ("mantenimiento", CHECK_OPUS_TASK)
    periodic = {p.periodic_id: p for p in app.periodic_registry.periodic_tasks.values()}
    minute, hour, *rest = periodic["opus-nuevo"].cron.split()
    assert (minute.isdigit(), hour.isdigit(), rest) == (True, True, ["*"] * 3)
