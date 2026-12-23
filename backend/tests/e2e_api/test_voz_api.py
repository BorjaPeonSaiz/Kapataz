"""/api/transcriptions con la unidad de trabajo en memoria (RF-VO-01 a RF-VO-03, ``docs/09`` §2).

Subir el WAV, consultar hasta tener el texto (una sola vez), cancelar, los
errores con sus tipos y el acceso desde otra cuenta. El worker de la voz se
simula con ``RunTranscription`` y ``FakeTranscription`` sobre el mismo estado.
"""

import asyncio
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest

from kapataz.api.csrf import CSRF_HEADER
from kapataz.api.errors import VOICE_BUSY_RETRY_AFTER_SECONDS
from kapataz.api.middleware import BodySizeLimitMiddleware, UploadSlotsMiddleware
from kapataz.api.routers.transcriptions import (
    AUDIO_UPLOAD_SLOT_WAIT_SECONDS,
    MAX_CONCURRENT_AUDIO_UPLOADS,
    MAX_CONCURRENT_AUDIO_UPLOADS_PER_ACCOUNT,
    MAX_TRANSCRIPTIONS_PER_MINUTE,
)
from kapataz.application.ports.structured_llm import LlmLimitReachedError
from kapataz.application.use_cases.speech.run_transcription import RunTranscription
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.transcription import TEXT_LIFETIME
from kapataz.domain.speech.wav import MAX_AUDIO_BYTES, wav_bytes
from kapataz.infrastructure.speech.fake_transcription import DEFAULT_FAKE_TEXT, FakeTranscription
from tests.documents_api_support import log_in, switch_to
from tests.fakes.audio_store import MemoryAudioStore
from tests.support import Harness, harness, make_settings

EMAIL = "voz@example.com"
OTHER_EMAIL = "otra-voz@example.com"
PATH = "/api/transcriptions"


def wav(seconds: float = 2) -> bytes:
    return wav_bytes(b"\x01\x00" * round(seconds * 16_000))


def upload(h: Harness, content: bytes | None = None, **headers: str):
    return h.client.post(
        PATH,
        content=wav() if content is None else content,
        headers={**h.write_headers(), "content-type": "audio/wav", **headers},
    )


def started(h: Harness) -> str:
    response = upload(h)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body == {"id": body["id"], "status": "queued", "text": None, "code": None}
    return str(body["id"])


def work(h: Harness, transcription_id: str, transcriber: FakeTranscription | None = None):
    tenant = TenantId(UUID(h.client.get("/api/auth/me").json()["tenant_id"]))
    run = RunTranscription(
        h.uow_factory, h.clock, h.audio_store, transcriber or FakeTranscription(), "oficio"
    )
    return asyncio.run(run.execute(tenant, TranscriptionId(UUID(transcription_id))))


def problem(response) -> str:
    assert response.headers["content-type"] == "application/problem+json", response.text
    return str(response.json()["type"])


class _Admission:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def admit(self, tenant_id):
        raise self.error


# ---------------------------------------------------------------- camino feliz


@pytest.mark.req("RF-VO-02")
@pytest.mark.req("RF-VO-03")
def test_dictar_consultar_y_recibir_el_texto_una_sola_vez():
    with harness() as h:
        log_in(h, EMAIL)
        transcription_id = started(h)
        waiting = h.client.get(f"{PATH}/{transcription_id}")
        work(h, transcription_id)
        done = h.client.get(f"{PATH}/{transcription_id}")
        again = h.client.get(f"{PATH}/{transcription_id}")

    assert waiting.json()["status"] == "queued"
    assert done.json() == {
        "id": transcription_id,
        "status": "done",
        "text": DEFAULT_FAKE_TEXT,
        "code": None,
    }
    assert again.status_code == 404
    assert problem(again) == "/problemas/transcripcion-no-encontrada"


@pytest.mark.req("RF-VO-02")
def test_la_transcripcion_no_envia_nada_al_chat():
    with harness() as h:
        log_in(h, EMAIL)
        transcription_id = started(h)
        work(h, transcription_id)
        delivered = h.client.get(f"{PATH}/{transcription_id}")

    assert delivered.json()["status"] == "done"
    # Ni un turno del chat: el texto vuelve a la caja y lo envía el usuario.
    assert h.llm.received == []  # type: ignore[attr-defined]


@pytest.mark.req("RF-VO-03")
def test_el_audio_no_queda_en_el_almacen_tras_transcribir():
    with harness() as h:
        log_in(h, EMAIL)
        transcription_id = started(h)
        assert h.audio_store.audio  # type: ignore[attr-defined]
        work(h, transcription_id)

        assert h.audio_store.audio == {}  # type: ignore[attr-defined]


@pytest.mark.req("RF-VO-02")
def test_un_fallo_llega_como_failed_con_su_codigo():
    with harness() as h:
        log_in(h, EMAIL)
        transcription_id = started(h)
        work(
            h, transcription_id, FakeTranscription(text="Subtítulos por la comunidad de Amara.org")
        )
        failed = h.client.get(f"{PATH}/{transcription_id}")

    assert failed.json()["status"] == "failed"
    assert failed.json()["code"] == "no-se-ha-entendido"
    assert failed.json()["text"] is None


@pytest.mark.req("RF-VO-03")
def test_a_los_15_minutos_el_texto_ya_no_se_entrega():
    with harness() as h:
        log_in(h, EMAIL)
        transcription_id = started(h)
        work(h, transcription_id)
        h.clock.advance(TEXT_LIFETIME)
        late = h.client.get(f"{PATH}/{transcription_id}")

    assert late.status_code == 404


# ---------------------------------------------------------------- cancelar


@pytest.mark.req("RF-VO-01")
def test_cancelar_libera_el_hueco_y_ya_no_se_encuentra():
    with harness() as h:
        log_in(h, EMAIL)
        transcription_id = started(h)
        busy = upload(h)
        cancelled = h.client.delete(f"{PATH}/{transcription_id}", headers=h.write_headers())
        gone = h.client.get(f"{PATH}/{transcription_id}")
        result = work(h, transcription_id)
        started(h)

    assert busy.status_code == 409
    assert problem(busy) == "/problemas/transcripcion-en-curso"
    assert cancelled.status_code == 204
    assert gone.status_code == 404
    assert result.status is None


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("A01")
def test_cancelar_exige_csrf():
    with harness() as h:
        log_in(h, EMAIL)
        transcription_id = started(h)
        response = h.client.delete(f"{PATH}/{transcription_id}")

    assert response.status_code == 403
    assert problem(response) == "/problemas/csrf-no-valido"


# ---------------------------------------------------------------- otra cuenta


@pytest.mark.req("RN-10")
def test_desde_otra_cuenta_no_se_consulta_ni_se_cancela():
    with harness() as h:
        log_in(h, EMAIL)
        transcription_id = started(h)
        work(h, transcription_id)
        switch_to(h, OTHER_EMAIL)
        read = h.client.get(f"{PATH}/{transcription_id}")
        cancel = h.client.delete(f"{PATH}/{transcription_id}", headers=h.write_headers())
        h.post("/api/auth/logout")
        assert h.log_in(EMAIL).status_code == 204
        mine = h.client.get(f"{PATH}/{transcription_id}")

    assert (read.status_code, cancel.status_code) == (404, 404)
    assert problem(read) == problem(cancel) == "/problemas/transcripcion-no-encontrada"
    assert mine.json()["text"] == DEFAULT_FAKE_TEXT


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("A01")
def test_sin_sesion_no_se_sube_ni_se_consulta():
    with harness() as h:
        token = h.csrf_token()
        posted = h.client.post(
            PATH, content=wav(), headers={CSRF_HEADER: token, "content-type": "audio/wav"}
        )
        read = h.client.get(f"{PATH}/00000000-0000-0000-0000-000000000001")

    assert posted.status_code == 401
    assert read.status_code == 401


# ---------------------------------------------------------------- errores del audio


@pytest.mark.req("RF-VO-02")
@pytest.mark.owasp("LLM10")
@pytest.mark.parametrize(
    ("content", "status", "slug"),
    [
        (wav(61), 422, "audio-demasiado-largo"),
        (wav(0.4), 422, "audio-demasiado-corto"),
        (wav_bytes(b"\x00\x00" * 16_000)[:-2], 415, "audio-no-admitido"),
        (b"\x1aE\xdf\xa3" + b"\x00" * 5000, 415, "audio-no-admitido"),
        (b"ID3\x04" + b"\x00" * 5000, 415, "audio-no-admitido"),
        (b"\x00" * (MAX_AUDIO_BYTES + 1), 413, "audio-demasiado-grande"),
    ],
    ids=["largo", "corto", "cabecera-que-no-cuadra", "webm", "mp3", "mas-de-2-mib"],
)
def test_llm10_audio_excesivo_rechazado(content, status, slug):
    with harness() as h:
        log_in(h, EMAIL)
        response = upload(h, content)
        stored = h.memory_uow.state.transcriptions

    assert response.status_code == status
    assert problem(response) == f"/problemas/{slug}"
    assert stored == {}
    assert h.audio_store.audio == {}  # type: ignore[attr-defined]
    assert h.memory_uow.state.queued_transcriptions == {}


@pytest.mark.req("RF-VO-02")
@pytest.mark.owasp("LLM10")
def test_un_cuerpo_sin_content_length_de_mas_de_2_mib_se_corta_con_su_tipo():
    def chunks():
        for _ in range(40):
            yield b"\x00" * 65536

    with harness() as h:
        log_in(h, EMAIL)
        response = h.client.post(
            PATH, content=chunks(), headers={**h.write_headers(), "content-type": "audio/wav"}
        )

    assert response.status_code == 413
    assert problem(response) == "/problemas/audio-demasiado-grande"


# ---------------------------------------------------------------- límites


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_el_ritmo_por_minuto_responde_429_con_retry_after():
    with harness() as h:
        log_in(h, EMAIL)
        statuses = []
        for _ in range(MAX_TRANSCRIPTIONS_PER_MINUTE):
            response = upload(h, wav(0.4))  # rechazado, pero gasta ritmo
            statuses.append(response.status_code)
        limited = upload(h)

    assert set(statuses) == {422}
    assert limited.status_code == 429
    assert problem(limited) == "/problemas/demasiadas-peticiones"
    assert int(limited.headers["retry-after"]) >= 1


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_sin_sitio_para_el_audio_503_voz_ocupada_con_retry_after():
    # S9-02: el tmpfs común lleno ya no da un 500 a todas las cuentas.
    with harness(audio_store=MemoryAudioStore(full=True)) as h:
        log_in(h, EMAIL)
        response = upload(h)

    assert response.status_code == 503
    assert problem(response) == "/problemas/voz-ocupada"
    assert response.headers["retry-after"] == str(VOICE_BUSY_RETRY_AFTER_SECONDS)
    assert h.memory_uow.state.transcriptions == {}


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_cancelar_borra_el_audio_sin_esperar_al_worker():
    # S9-02: con el worker caído nadie barre; el audio cancelado no ocupa el tmpfs.
    with harness() as h:
        log_in(h, EMAIL)
        transcription_id = started(h)
        stored = dict(h.audio_store.audio)  # type: ignore[attr-defined]
        h.client.delete(f"{PATH}/{transcription_id}", headers=h.write_headers())
        left = dict(h.audio_store.audio)  # type: ignore[attr-defined]

    assert list(stored) == [UUID(transcription_id)]
    assert left == {}


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_la_subida_de_audio_tiene_sus_huecos_en_total_y_por_cuenta():
    # S9-07: como la de documentos, pero con los suyos; el cuerpo se lee a memoria.
    with harness() as h:
        middleware: list[Any] = list(h.app.user_middleware)
        stack = [m.cls for m in middleware]
        [limit] = [m for m in middleware if m.cls is BodySizeLimitMiddleware]
        [slots] = [
            m for m in middleware if m.cls is UploadSlotsMiddleware and m.kwargs["path"] == PATH
        ]

    assert slots.kwargs["total"] == MAX_CONCURRENT_AUDIO_UPLOADS
    assert slots.kwargs["per_account"] == MAX_CONCURRENT_AUDIO_UPLOADS_PER_ACCOUNT
    assert slots.kwargs["wait_seconds"] == AUDIO_UPLOAD_SLOT_WAIT_SECONDS
    assert 1 <= MAX_CONCURRENT_AUDIO_UPLOADS_PER_ACCOUNT < MAX_CONCURRENT_AUDIO_UPLOADS
    # El 413 por Content-Length va antes de autenticar y de esperar hueco.
    assert PATH in limit.kwargs["limits"]
    assert stack.index(BodySizeLimitMiddleware) < stack.index(UploadSlotsMiddleware)


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_el_tope_diario_dice_cuando_se_renueva():
    with harness(make_settings(voice_daily_audio_seconds=5)) as h:
        log_in(h, EMAIL)
        for _ in range(2):
            transcription_id = started(h)
            work(h, transcription_id)
            h.clock.advance(timedelta(seconds=1))
        response = upload(h)

    assert response.status_code == 429
    assert problem(response) == "/problemas/limite-de-voz-alcanzado"
    assert response.json()["resets_at"] == "2026-11-12T23:00:00+00:00"


@pytest.mark.req("RF-VO-01")
def test_sin_chat_disponible_no_se_transcribe_y_dice_por_que():
    limit = LlmLimitReachedError("sin cupo")
    with harness(chat_admission=_Admission(limit)) as h:
        log_in(h, EMAIL)
        response = upload(h)

    assert response.status_code == 409
    assert problem(response) == "/problemas/asistente-no-disponible"
    assert response.json()["reason"] == "limit_reached"
    assert h.memory_uow.state.transcriptions == {}


@pytest.mark.req("RN-12")
def test_sin_suscripcion_no_se_transcribe():
    with harness() as h:
        tenant_id = log_in(h, EMAIL)
        h.subscriptions.deactivate(tenant_id)
        response = upload(h)

    assert response.status_code == 409
    assert response.json()["reason"] == "subscription_inactive"
