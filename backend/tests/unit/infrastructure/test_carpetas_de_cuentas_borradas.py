"""La carpeta de una cuenta borrada, en el disco y en la tarea del worker (ADR-039, RF-CF-04)."""

import asyncio
import json
import shutil
from types import SimpleNamespace
from uuid import uuid4

import pytest

from kapataz.application.ports.file_storage import FileKey, FileNamespace
from kapataz.application.use_cases.purge_account_files import PurgeAccountFiles, PurgedFolders
from kapataz.domain.accounts.model import TenantId
from kapataz.infrastructure.queue.worker_app import (
    PURGE_FILES_CONTEXT_KEY,
    PURGE_FILES_CRON,
    PURGE_FILES_TASK,
    build_procrastinate_app,
    build_voice_procrastinate_app,
    purge_account_files_task,
)
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage

pytestmark = [pytest.mark.req("RF-CF-04"), pytest.mark.req("RNF-13")]

CONNINFO = "postgresql://kapataz_app:x@localhost/kapataz"


class _Purge(PurgeAccountFiles):
    def __init__(self, result: PurgedFolders) -> None:
        self._result = result

    async def execute(self) -> PurgedFolders:
        return self._result


def _run(purge: PurgeAccountFiles | None) -> None:
    context = SimpleNamespace(
        job=SimpleNamespace(id=7), additional_context={PURGE_FILES_CONTEXT_KEY: purge}
    )
    asyncio.run(purge_account_files_task(context, timestamp=0))  # type: ignore[arg-type]


def test_borra_la_carpeta_entera_de_una_cuenta_y_ninguna_mas(tmp_path):
    storage = LocalFileStorage(tmp_path)
    deleted, kept = TenantId(uuid4()), TenantId(uuid4())
    for tenant_id in (deleted, kept):
        for namespace in FileNamespace:
            asyncio.run(storage.save(FileKey(tenant_id, namespace, uuid4()), b"x"))

    asyncio.run(storage.delete_account(deleted))
    # Repetirlo, o una cuenta que nunca guardó nada, no falla.
    asyncio.run(storage.delete_account(deleted))
    asyncio.run(storage.delete_account(TenantId(uuid4())))

    assert [folder.name for folder in tmp_path.iterdir()] == [str(kept)]
    assert len([path for path in (tmp_path / str(kept)).rglob("*") if path.is_file()]) == len(
        FileNamespace
    )


@pytest.mark.owasp("A01")
@pytest.mark.parametrize("name", ["..", "", ".", "../otra"])
def test_un_id_que_no_es_un_uuid_no_sale_de_la_carpeta(tmp_path, name):
    (tmp_path / "dentro").mkdir()
    storage = LocalFileStorage(tmp_path / "dentro")

    with pytest.raises(ValueError, match="UUID"):
        asyncio.run(storage.delete_account(name))

    assert (tmp_path / "dentro").is_dir()


def test_si_otro_borra_un_fichero_a_la_vez_y_la_carpeta_sigue_se_avisa(tmp_path, monkeypatch):
    storage = LocalFileStorage(tmp_path)
    tenant_id = TenantId(uuid4())
    asyncio.run(storage.save(FileKey(tenant_id, FileNamespace.SOURCE_PHOTOS, uuid4()), b"x"))

    def vanished(folder: object) -> None:
        raise FileNotFoundError(2, "Ya no está (simulado)", str(folder))

    with monkeypatch.context() as patched:
        patched.setattr(shutil, "rmtree", vanished)
        with pytest.raises(FileNotFoundError):
            asyncio.run(storage.delete_account(tenant_id))

    asyncio.run(storage.delete_account(tenant_id))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("result", "event", "level"),
    [
        (PurgedFolders(removed=2, failed=0), "carpetas_borradas", "info"),
        (PurgedFolders(removed=2, failed=1), "carpetas_sin_borrar", "error"),
    ],
)
def test_la_tarea_solo_registra_cuantas(captured_logs, result, event, level):
    _run(_Purge(result))

    [line] = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    assert (line["event"], line["level"], line["borradas"]) == (event, level, 2)


def test_sin_nada_que_borrar_no_dice_nada_y_sin_configurar_avisa(captured_logs):
    _run(_Purge(PurgedFolders(removed=0, failed=0)))
    assert captured_logs.getvalue() == ""

    _run(None)
    [line] = [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]
    assert line["event"] == "carpetas_sin_configurar"


def test_es_periodica_cada_hora_en_el_worker_general():
    app = build_procrastinate_app(CONNINFO)
    task = app.tasks[PURGE_FILES_TASK]

    assert (task.queue, task.queueing_lock) == ("mantenimiento", PURGE_FILES_TASK)
    periodic = {p.periodic_id: p for p in app.periodic_registry.periodic_tasks.values()}
    assert periodic["carpetas-de-cuentas-borradas"].cron == PURGE_FILES_CRON == "53 * * * *"
    # ``kapataz-voz`` no ve los ficheros subidos.
    assert PURGE_FILES_TASK not in build_voice_procrastinate_app(CONNINFO).tasks
