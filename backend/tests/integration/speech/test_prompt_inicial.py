"""La cola «transcripcion» con un worker real y el vocabulario de oficio (RF-VO-04, ADR-026).

Con PostgreSQL y procrastinate: la subida encola la tarea en su transacción,
``run_voice_worker`` (el proceso de ``kapataz-voz``, con su app de
procrastinate y su rol, ``kapataz_voice``) la recoge de la cola
«transcripcion» y el prompt de vocabulario del fichero versionado llega al
adaptador. El worker general no atiende esa cola.

psycopg no funciona con el bucle por defecto de Windows: ``SelectorEventLoop``.
"""

import asyncio
import json
from collections.abc import Coroutine
from typing import Any

import procrastinate
import pytest

from kapataz.application.use_cases.speech.purge_transcriptions import SweepOrphanAudio
from kapataz.domain.speech.transcription import TranscriptionStatus
from kapataz.infrastructure.queue.worker_app import (
    WORKER_QUEUES,
    build_voice_procrastinate_app,
    procrastinate_conninfo,
    run_voice_worker,
)
from kapataz.infrastructure.speech.vocabulary import load_trade_vocabulary
from tests.integration.conftest import OWNER_ROLE, VOICE_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.speech.conftest import wav

pytestmark = pytest.mark.req("RF-VO-04")


def _run[T](coroutine: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)


class _AliveProbe:
    async def ping(self) -> bool:
        return True


def _app(database) -> procrastinate.App:
    url = database.urls[VOICE_ROLE].render_as_string(hide_password=False)
    options = f"-c role={VOICE_ROLE}" if database.set_role else ""
    return build_voice_procrastinate_app(procrastinate_conninfo(url), connection_options=options)


def test_el_worker_de_la_voz_transcribe_con_el_vocabulario_de_oficio(database, voice, tmp_path):
    user = voice.user()
    transcription = asyncio.run(voice.start().execute(user, wav(3)))
    [job] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT queue_name, task_name, lock, args FROM procrastinate.procrastinate_jobs "
        "WHERE args->>'transcription_id' = :id",
        {"id": str(transcription.id)},
    )
    assert (job.queue_name, job.task_name, job.lock) == (
        "transcripcion",
        "kapataz.transcribe",
        None,
    )
    assert job.args == {"tenant_id": str(user.tenant_id), "transcription_id": str(transcription.id)}

    _run(
        run_voice_worker(
            _app(database),
            voice.run(),
            SweepOrphanAudio(voice.audio, voice.clock),
            _AliveProbe(),
            heartbeat_path=tmp_path / "latido",
            wait=False,
            install_signal_handlers=False,
        )
    )

    [received] = voice.transcriber.received
    assert received.prompt == load_trade_vocabulary()
    assert received.duration_ms == 3000
    assert voice.audio_files() == []
    [(status,)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT status FROM transcriptions WHERE id = :id",
        {"id": transcription.id},
    )
    assert status == TranscriptionStatus.DONE.value
    assert json.dumps(job.args).count("Presupuesto") == 0


def test_el_worker_general_no_atiende_la_cola_de_la_voz():
    assert "transcripcion" not in WORKER_QUEUES
