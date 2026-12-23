"""Las tareas de la voz en procrastinate, el almacén del tmpfs y el vocabulario (ADR-011, ADR-026).

Sin PostgreSQL: la tarea de transcripción con datos malos, sus logs sin texto,
la cola de cada tarea, el almacén de audio en una carpeta temporal y el
fichero del vocabulario de oficio.
"""

import asyncio
import errno
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from kapataz.application.ports.speech import AudioStorageFullError, StoredAudioNotFoundError
from kapataz.application.use_cases.speech.purge_transcriptions import PurgeTranscriptions
from kapataz.application.use_cases.speech.run_transcription import RunTranscription
from kapataz.application.use_cases.speech.start_transcription import StartTranscription
from kapataz.domain.accounts.model import AuthenticatedUser, SessionId, TenantId, UserId
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.quota import VoiceDailyQuota
from kapataz.domain.speech.wav import wav_bytes
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.queue.sql_queue import (
    TRANSCRIBE_TASK,
    TRANSCRIPTION_QUEUE,
    transcription_args,
)
from kapataz.infrastructure.queue.worker_app import (
    PURGE_TRANSCRIPTIONS_CONTEXT_KEY,
    PURGE_TRANSCRIPTIONS_TASK,
    SWEEP_AUDIO_TASK,
    TRANSCRIBE_CONTEXT_KEY,
    InvalidJobError,
    build_procrastinate_app,
    purge_transcriptions_task,
    transcribe_task,
)
from kapataz.infrastructure.speech.audio_store import TmpfsAudioStore
from kapataz.infrastructure.speech.fake_transcription import FakeTranscription
from kapataz.infrastructure.speech.vocabulary import (
    MAX_VOCABULARY_CHARACTERS,
    load_trade_vocabulary,
)
from tests.fakes.audio_store import MemoryAudioStore
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
TENANT = TenantId(UUID(int=10))
SECRET_TEXT = "Rozas en casa de Pilar Ortega, calle Mayor 3."


@dataclass
class FakeJob:
    id: int = 7
    attempts: int = 0


@dataclass
class FakeContext:
    job: FakeJob
    additional_context: dict[str, Any] = field(default_factory=dict)


def _lines(captured_logs) -> list[dict[str, Any]]:
    return [json.loads(raw) for raw in captured_logs.getvalue().splitlines()]


# ---------------------------------------------------------------- tareas


@pytest.mark.infra("la voz tiene su cola y su worker (docs/09, D4)")
def test_cada_tarea_va_en_su_cola():
    app = build_procrastinate_app("postgresql://kapataz_app:x@localhost/kapataz")

    assert app.tasks[TRANSCRIBE_TASK].queue == TRANSCRIPTION_QUEUE == "transcripcion"
    # Sin reintentos: el audio se borra en el finally (V8).
    assert app.tasks[TRANSCRIBE_TASK].retry_strategy is None
    # El barrido corre en kapataz-voz, el único que ve el tmpfs.
    assert app.tasks[SWEEP_AUDIO_TASK].queue == "transcripcion"
    assert app.tasks[PURGE_TRANSCRIPTIONS_TASK].queue == "mantenimiento"


@pytest.mark.req("RF-VO-03")
def test_la_tarea_solo_lleva_identificadores():
    transcription = TranscriptionId(uuid4())

    assert transcription_args(TENANT, transcription) == {
        "tenant_id": str(TENANT),
        "transcription_id": str(transcription),
    }


@pytest.mark.req("RN-10")
def test_una_tarea_sin_cuenta_valida_se_rechaza_sin_tocar_datos(captured_logs):
    context = FakeContext(FakeJob(), {TRANSCRIBE_CONTEXT_KEY: None})

    with pytest.raises(InvalidJobError):
        asyncio.run(
            transcribe_task(context, tenant_id="no-es-uuid", transcription_id=str(uuid4()))  # type: ignore[arg-type]
        )

    assert _lines(captured_logs)[0]["event"] == "tarea_rechazada"


@pytest.mark.req("RF-VO-03")
def test_los_logs_de_la_transcripcion_no_llevan_el_texto(captured_logs):
    factory = MemoryUnitOfWorkFactory()
    clock = FrozenClock(NOW)
    audio = MemoryAudioStore()
    user = AuthenticatedUser(
        user_id=UserId(UUID(int=11)),
        tenant_id=TENANT,
        email="voz@example.com",
        session_id=SessionId(uuid4()),
    )
    start = StartTranscription(factory, clock, audio, FakeSubscriptions(), VoiceDailyQuota(60))
    transcription = asyncio.run(start.execute(user, wav_bytes(b"\x01\x00" * 16_000)))
    run = RunTranscription(factory, clock, audio, FakeTranscription(text=SECRET_TEXT), "oficio")
    context = FakeContext(FakeJob(), {TRANSCRIBE_CONTEXT_KEY: run})

    asyncio.run(
        transcribe_task(
            context,  # type: ignore[arg-type]
            tenant_id=str(TENANT),
            transcription_id=str(transcription.id),
        )
    )

    [line] = [line for line in _lines(captured_logs) if line["event"] == "transcripcion_terminada"]
    assert (line["estado"], line["audio_ms"], line["tenant_id"]) == ("done", 1000, str(TENANT))
    assert "Pilar" not in captured_logs.getvalue()
    assert "Rozas" not in captured_logs.getvalue()


@pytest.mark.req("RF-VO-03")
def test_la_limpieza_recorre_las_cuentas_y_el_fallo_de_una_no_para_a_las_demas(captured_logs):
    class _Failing(PurgeTranscriptions):
        async def accounts(self) -> tuple[TenantId, ...]:
            return (TenantId(UUID(int=1)), TENANT)

        async def execute(self, tenant_id: TenantId):
            if tenant_id == TenantId(UUID(int=1)):
                msg = "fallo con datos"
                raise RuntimeError(msg)
            return await super().execute(tenant_id)

    purge = _Failing(MemoryUnitOfWorkFactory(), FrozenClock(NOW))
    context = FakeContext(FakeJob(), {PURGE_TRANSCRIPTIONS_CONTEXT_KEY: purge})

    asyncio.run(purge_transcriptions_task(context, timestamp=0))  # type: ignore[arg-type]

    lines = _lines(captured_logs)
    error = next(line for line in lines if line["event"] == "limpieza_transcripciones_error")
    assert error["error_type"] == "RuntimeError"
    assert "fallo con datos" not in captured_logs.getvalue()
    assert lines[-1]["fallidas"] == 1


# ---------------------------------------------------------------- almacén del tmpfs


@pytest.mark.req("RF-VO-03")
def test_el_almacen_guarda_lee_y_borra_por_el_id(tmp_path):
    store = TmpfsAudioStore(tmp_path / "audio")
    transcription = TranscriptionId(uuid4())

    asyncio.run(store.save(transcription, b"RIFF..."))
    assert asyncio.run(store.read(transcription)) == b"RIFF..."
    assert [path.name for path in (tmp_path / "audio").iterdir()] == [f"{transcription}.wav"]

    asyncio.run(store.delete(transcription))
    asyncio.run(store.delete(transcription))  # borrar dos veces no falla
    with pytest.raises(StoredAudioNotFoundError):
        asyncio.run(store.read(transcription))


@pytest.mark.req("RF-VO-03")
@pytest.mark.skipif(os.name == "nt", reason="Los permisos POSIX solo se ven en Linux")
def test_el_audio_solo_lo_lee_el_usuario_de_la_app(tmp_path):
    store = TmpfsAudioStore(tmp_path)
    transcription = TranscriptionId(uuid4())
    asyncio.run(store.save(transcription, b"x"))

    assert (tmp_path / f"{transcription}.wav").stat().st_mode & 0o777 == 0o600


@pytest.mark.req("RF-VO-03")
def test_el_barrido_borra_solo_el_audio_viejo_y_lo_suyo(tmp_path):
    store = TmpfsAudioStore(tmp_path)
    old, recent = TranscriptionId(uuid4()), TranscriptionId(uuid4())
    asyncio.run(store.save(old, b"viejo"))
    asyncio.run(store.save(recent, b"nuevo"))
    other = tmp_path / "otra-cosa.txt"
    other.write_text("no es del almacén")
    # El barrido compara con la hora real del fichero: la prueba la fija a mano.
    now = time.time()
    an_hour_ago = now - 3600
    for path in (tmp_path / f"{old}.wav", other):
        os.utime(path, (an_hour_ago, an_hour_ago))

    removed = asyncio.run(store.sweep(datetime.fromtimestamp(now - 900, tz=UTC)))

    assert removed == 1
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        [f"{recent}.wav", "otra-cosa.txt"]
    )


_STORE_MODULE = "kapataz.infrastructure.speech.audio_store"


def _free_space(monkeypatch, free: int) -> None:
    usage = shutil.disk_usage(Path.cwd())
    monkeypatch.setattr(
        f"{_STORE_MODULE}.shutil.disk_usage", lambda _path: usage._replace(free=free)
    )


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_sin_sitio_para_el_audio_y_su_reserva_no_se_escribe_nada(tmp_path, monkeypatch):
    # S9-02: el tmpfs es común; lleno, la subida da 503 y lo que hay en cola sigue.
    store = TmpfsAudioStore(tmp_path, reserve_bytes=100)
    _free_space(monkeypatch, 149)

    with pytest.raises(AudioStorageFullError):
        asyncio.run(store.save(TranscriptionId(uuid4()), b"x" * 50))

    assert list(tmp_path.iterdir()) == []
    _free_space(monkeypatch, 150)
    asyncio.run(store.save(TranscriptionId(uuid4()), b"x" * 50))


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_enospc_al_escribir_es_sin_sitio_y_no_deja_temporales(tmp_path, monkeypatch):
    store = TmpfsAudioStore(tmp_path)
    real_fdopen = os.fdopen

    class _Full:
        def __init__(self, descriptor: int) -> None:
            self._handle = real_fdopen(descriptor, "wb")

        def __enter__(self):
            return self

        def __exit__(self, *exc: object) -> None:
            self._handle.close()

        def write(self, content: bytes) -> int:
            raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(f"{_STORE_MODULE}.os.fdopen", lambda descriptor, _mode: _Full(descriptor))

    with pytest.raises(AudioStorageFullError):
        asyncio.run(store.save(TranscriptionId(uuid4()), b"audio"))

    assert list(tmp_path.iterdir()) == []


@pytest.mark.infra("errores del almacén temporal del audio (S9-02)")
def test_otro_fallo_del_sistema_de_ficheros_sigue_tal_cual(tmp_path, monkeypatch):
    store = TmpfsAudioStore(tmp_path)

    def denied(*_args: object, **_kwargs: object):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(f"{_STORE_MODULE}.tempfile.mkstemp", denied)

    with pytest.raises(PermissionError):
        asyncio.run(store.save(TranscriptionId(uuid4()), b"audio"))


@pytest.mark.req("RF-VO-03")
def test_el_barrido_sin_carpeta_no_falla(tmp_path):
    assert asyncio.run(TmpfsAudioStore(tmp_path / "no-existe").sweep(NOW)) == 0


@pytest.mark.infra("configuración del almacén temporal del audio (docs/09, D3)")
def test_la_ruta_del_almacen_es_absoluta():
    with pytest.raises(ValueError, match="absoluta"):
        TmpfsAudioStore(Path("relativa"))
    with pytest.raises(ValueError, match="negativa"):
        TmpfsAudioStore(Path("/run/kapataz-audio"), reserve_bytes=-1)


# ---------------------------------------------------------------- vocabulario


@pytest.mark.req("RF-VO-04")
def test_el_vocabulario_de_oficio_lleva_los_terminos_y_cabe():
    vocabulary = load_trade_vocabulary()

    for term in ("diferencial", "magnetotérmico", "rozas", "alicatado", "solera"):
        assert term in vocabulary
    assert "#" not in vocabulary
    assert "\n" not in vocabulary
    assert len(vocabulary) <= MAX_VOCABULARY_CHARACTERS
