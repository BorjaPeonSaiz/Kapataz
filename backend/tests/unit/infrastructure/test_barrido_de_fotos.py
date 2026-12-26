"""Barrido de las fotos que quedaron en disco sin convertir (RF-IN-10, ADR-010)."""

import asyncio
import json
import os
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from kapataz.application.ports.file_storage import FileKey, FileNamespace
from kapataz.application.use_cases.documents.sweep_orphan_photos import (
    PHOTO_LIFETIME,
    SweepOrphanPhotos,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.queue.worker_app import (
    SWEEP_PHOTOS_CONTEXT_KEY,
    SWEEP_PHOTOS_CRON,
    SWEEP_PHOTOS_TASK,
    build_procrastinate_app,
    build_voice_procrastinate_app,
    sweep_photos_task,
)
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage
from tests.billing_support import SEED_AT

pytestmark = pytest.mark.req("RF-IN-10")

CONNINFO = "postgresql://kapataz_app:x@localhost/kapataz"


def _run(sweep: SweepOrphanPhotos | None) -> None:
    context = SimpleNamespace(
        job=SimpleNamespace(id=7), additional_context={SWEEP_PHOTOS_CONTEXT_KEY: sweep}
    )
    asyncio.run(sweep_photos_task(context, timestamp=0))  # type: ignore[arg-type]


def _photo(storage: LocalFileStorage, base, age: timedelta) -> FileKey:
    key = FileKey(TenantId(uuid4()), FileNamespace.SOURCE_PHOTOS, uuid4())
    asyncio.run(storage.save(key, b"x"))
    saved_at = (SEED_AT - age).timestamp()
    os.utime(base / str(key.tenant_id) / "fotos" / str(key.file_id), (saved_at, saved_at))
    return key


def test_borra_las_de_mas_de_un_dia_y_solo_registra_cuantas(tmp_path, captured_logs):
    storage = LocalFileStorage(tmp_path)
    expired = _photo(storage, tmp_path, PHOTO_LIFETIME + timedelta(minutes=1))
    waiting = _photo(storage, tmp_path, PHOTO_LIFETIME - timedelta(minutes=1))
    sweep = SweepOrphanPhotos(storage, FrozenClock(SEED_AT))

    _run(sweep)
    _run(sweep)

    assert not asyncio.run(storage.exists(expired))
    assert asyncio.run(storage.exists(waiting))
    # La segunda vuelta no encuentra nada y no dice nada.
    [line] = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    assert (line["event"], line["ficheros"]) == ("barrido_fotos", 1)
    assert str(expired.tenant_id) not in captured_logs.getvalue()


def test_una_que_no_se_deja_borrar_no_detiene_a_las_demas(tmp_path, captured_logs, monkeypatch):
    # S9b-09: las que van detrás son de otras cuentas.
    storage = LocalFileStorage(tmp_path)
    expired = [_photo(storage, tmp_path, PHOTO_LIFETIME * 2) for _ in range(3)]
    unlink = Path.unlink
    refused: list[Path] = []

    def refuse_the_first(path: Path, missing_ok: bool = False) -> None:
        if not refused:
            refused.append(path)
            raise PermissionError(13, "Permiso denegado (simulado)", str(path))
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", refuse_the_first)
    _run(SweepOrphanPhotos(storage, FrozenClock(SEED_AT)))

    left = [key for key in expired if asyncio.run(storage.exists(key))]
    assert [str(key.file_id) for key in left] == [path.name for path in refused]
    [line] = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    assert (line["event"], line["ficheros"], line["sin_borrar"]) == (
        "barrido_fotos_incompleto",
        2,
        1,
    )
    assert refused[0].name not in captured_logs.getvalue()


def test_sin_configurar_no_hace_nada(captured_logs):
    _run(None)

    [line] = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    assert line["event"] == "barrido_fotos_sin_configurar"


def test_es_periodica_cada_hora_en_el_worker_general():
    app = build_procrastinate_app(CONNINFO)
    task = app.tasks[SWEEP_PHOTOS_TASK]

    assert task.queue == "mantenimiento"
    assert task.queueing_lock == SWEEP_PHOTOS_TASK
    periodic = {p.periodic_id: p for p in app.periodic_registry.periodic_tasks.values()}
    assert periodic["barrido-fotos"].cron == SWEEP_PHOTOS_CRON == "41 * * * *"
    # ``kapataz-voz`` no ve los ficheros subidos.
    assert SWEEP_PHOTOS_TASK not in build_voice_procrastinate_app(CONNINFO).tasks
