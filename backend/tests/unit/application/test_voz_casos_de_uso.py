"""Casos de uso de la voz con la unidad de trabajo en memoria (ADR-011, ``docs/09`` §2).

Subir, consultar una sola vez, cancelar, transcribir en el worker y limpiar.
Las mismas piezas contra PostgreSQL, en ``tests/integration/speech/``.
"""

import asyncio
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from kapataz.application.ai_usage.chat_admission import ChatAdmission
from kapataz.application.ports.speech import AudioStorageFullError
from kapataz.application.ports.structured_llm import (
    GlobalLimitReachedError,
    LlmLimitReachedError,
    LlmUnavailableError,
)
from kapataz.application.use_cases.speech.cancel_transcription import CancelTranscription
from kapataz.application.use_cases.speech.get_transcription import GetTranscription
from kapataz.application.use_cases.speech.hallucinations import is_not_understood
from kapataz.application.use_cases.speech.purge_transcriptions import (
    PurgeTranscriptions,
    SweepOrphanAudio,
)
from kapataz.application.use_cases.speech.run_transcription import RunTranscription
from kapataz.application.use_cases.speech.start_transcription import (
    AssistantUnavailableError,
    StartTranscription,
)
from kapataz.application.use_cases.speech.transcript import classify_transcript
from kapataz.domain.accounts.model import (
    AuthenticatedUser,
    SessionId,
    TenantId,
    UserId,
    demo_tenant_id,
)
from kapataz.domain.speech.errors import (
    AudioNotSupportedError,
    TranscriptionInProgressError,
    TranscriptionNotFoundError,
    VoiceDailyLimitReachedError,
)
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.quota import VoiceDailyQuota
from kapataz.domain.speech.transcription import (
    MAX_TEXT_LENGTH,
    TEXT_LIFETIME,
    Transcription,
    TranscriptionFailure,
    TranscriptionStatus,
)
from kapataz.domain.speech.wav import wav_bytes
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.speech.fake_transcription import DEFAULT_FAKE_TEXT, FakeTranscription
from tests.fakes.audio_store import MemoryAudioStore
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
TENANT = TenantId(UUID(int=10))
OTHER_TENANT = TenantId(UUID(int=20))
PROMPT = "diferencial, magnetotérmico, rozas"


def _user(tenant: TenantId = TENANT, user: int = 11) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=UserId(UUID(int=user)),
        tenant_id=tenant,
        email="voz@example.com",
        session_id=SessionId(uuid4()),
    )


def _in_demo(account: TenantId = TENANT, user: int = 11) -> AuthenticatedUser:
    """El usuario de ``account`` trabajando en su espacio de demostración."""
    return replace(_user(demo_tenant_id(account), user), demo_of=account)


USER = _user()


def wav(seconds: float = 3) -> bytes:
    return wav_bytes(b"\x01\x00" * round(seconds * 16_000))


class _Admission:
    def __init__(self, error: LlmUnavailableError | None = None) -> None:
        self.error = error

    async def admit(self, tenant_id: TenantId) -> None:
        del tenant_id
        if self.error is not None:
            raise self.error


@dataclass
class Voice:
    factory: MemoryUnitOfWorkFactory
    clock: FrozenClock
    audio: MemoryAudioStore
    transcriber: FakeTranscription
    subscriptions: FakeSubscriptions
    start: StartTranscription
    get: GetTranscription
    cancel: CancelTranscription
    run: RunTranscription

    def upload(self, content: bytes | None = None, user: AuthenticatedUser = USER) -> Transcription:
        return asyncio.run(self.start.execute(user, wav() if content is None else content))

    def poll(self, transcription: Transcription, user: AuthenticatedUser = USER) -> Transcription:
        return asyncio.run(self.get.execute(user, transcription.id))

    def work(self, transcription: Transcription, tenant: TenantId = TENANT):
        return asyncio.run(self.run.execute(tenant, transcription.id))

    def stored(self) -> dict[TranscriptionId, Transcription]:
        return self.factory.state.transcriptions


def voice(
    *, admission: ChatAdmission | None = None, daily_seconds: int = 1800, timeout: float = 5
) -> Voice:
    factory = MemoryUnitOfWorkFactory()
    clock = FrozenClock(NOW)
    audio = MemoryAudioStore(now=NOW)
    transcriber = FakeTranscription()
    subscriptions = FakeSubscriptions()
    return Voice(
        factory=factory,
        clock=clock,
        audio=audio,
        transcriber=transcriber,
        subscriptions=subscriptions,
        start=StartTranscription(
            factory,
            clock,
            audio,
            subscriptions,
            VoiceDailyQuota(daily_seconds),
            admission=admission,
        ),
        get=GetTranscription(factory, clock),
        cancel=CancelTranscription(factory, clock, audio),
        run=RunTranscription(factory, clock, audio, transcriber, PROMPT, timeout_seconds=timeout),
    )


# ---------------------------------------------------------------- subir


@pytest.mark.req("RF-VO-02")
def test_subir_guarda_el_audio_y_encola_solo_identificadores():
    v = voice()
    transcription = v.upload()

    assert transcription.status is TranscriptionStatus.QUEUED
    assert transcription.duration_ms == 3000
    assert v.audio.audio[transcription.id] == wav()
    assert list(v.factory.state.queued_transcriptions.values()) == [(TENANT, transcription.id)]


@pytest.mark.req("RF-VO-02")
@pytest.mark.owasp("LLM10")
def test_un_audio_no_admitido_no_crea_fichero_ni_fila():
    v = voice()
    with pytest.raises(AudioNotSupportedError):
        v.upload(b"RIFF" + b"\x00" * 100)

    assert v.audio.audio == {}
    assert v.stored() == {}


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_una_en_curso_por_usuario_pero_otro_usuario_si_puede():
    v = voice()
    v.upload()

    with pytest.raises(TranscriptionInProgressError):
        v.upload()
    v.upload(user=_user(user=12))

    assert len(v.stored()) == 2
    assert len(v.audio.audio) == 2


@pytest.mark.req("RF-VO-01")
def test_una_en_curso_de_hace_mas_de_15_minutos_se_da_por_fallida_y_deja_subir():
    v = voice()
    stuck = v.upload()
    v.clock.advance(TEXT_LIFETIME)

    v.upload()

    assert v.stored()[stuck.id].status is TranscriptionStatus.FAILED
    assert v.stored()[stuck.id].failure is TranscriptionFailure.FAILED


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_el_tope_diario_cuenta_todo_el_audio_de_la_cuenta_y_no_crea_nada_al_pasarlo():
    v = voice(daily_seconds=10)
    first = v.upload(wav(6))
    asyncio.run(v.cancel.execute(USER, first.id))

    with pytest.raises(VoiceDailyLimitReachedError) as raised:
        v.upload(wav(5), user=_user(user=12))

    assert raised.value.resets_at == datetime(2026, 12, 22, 23, 0, tzinfo=UTC)
    assert len(v.stored()) == 1
    # Ni fichero de la que no cabe: el de la cancelada ya se borró al cancelar.
    assert v.audio.audio == {}
    # Otra cuenta tiene su propio tope.
    v.upload(wav(5), user=_user(OTHER_TENANT))


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_el_tope_diario_suma_la_cuenta_y_su_demostracion():
    # S9-03: la demostración no dobla el tope; gasta el de la cuenta que paga.
    v = voice(daily_seconds=10)
    v.upload(wav(6), user=_in_demo())

    with pytest.raises(VoiceDailyLimitReachedError):
        v.upload(wav(5))
    with pytest.raises(VoiceDailyLimitReachedError):
        v.upload(wav(5), user=_user(user=12))
    v.upload(wav(4))

    assert sorted(t.tenant_id for t in v.stored().values()) == sorted(
        [TENANT, demo_tenant_id(TENANT)]
    )
    # Otra cuenta y su demostración, con su propio tope.
    v.upload(wav(10), user=_in_demo(OTHER_TENANT))


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_el_tope_diario_se_suma_con_la_cuenta_que_paga_bloqueada():
    # S9-03: las subidas de la cuenta y de su demostración se esperan entre sí.
    v = voice()
    v.upload(user=_in_demo())
    v.upload(user=_user(user=12))

    assert [key for key in v.factory.lock_log if key.startswith("voice_quota:")] == [
        f"voice_quota:{TENANT}",
        f"voice_quota:{TENANT}",
    ]
    # La fila queda en el espacio de la sesión, no en el último que se sumó.
    assert {t.tenant_id for t in v.stored().values()} == {TENANT, demo_tenant_id(TENANT)}


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_sin_sitio_para_el_audio_no_crea_fila_ni_tarea():
    # S9-02: el tmpfs lleno no deja nada a medias; la API responde 503.
    v = voice()
    v.audio.full = True

    with pytest.raises(AudioStorageFullError):
        v.upload()

    assert v.stored() == {}
    assert v.factory.state.queued_transcriptions == {}
    v.audio.full = False
    v.upload()


@pytest.mark.req("RF-VO-01")
def test_el_tope_diario_se_renueva_a_medianoche_de_espana():
    v = voice(daily_seconds=10)
    v.upload(wav(10))
    v.clock.advance(timedelta(hours=12, minutes=59))  # 23:59 en Madrid
    with pytest.raises(VoiceDailyLimitReachedError):
        v.upload(wav(10))
    v.clock.advance(timedelta(minutes=1))  # las 00:00 del 23 en Madrid

    v.upload(wav(10))


@pytest.mark.req("RF-VO-01")
@pytest.mark.parametrize(
    ("error", "reason", "period_end"),
    [
        (LlmLimitReachedError("x", period_end=NOW), "limit_reached", NOW),
        (GlobalLimitReachedError("x", period_end=NOW), "unavailable", None),
        (LlmUnavailableError("x"), "unavailable", None),
    ],
    ids=["limite-de-la-cuenta", "tope-global", "modelo-caido"],
)
def test_sin_chat_disponible_no_se_transcribe(error, reason, period_end):
    v = voice(admission=_Admission(error))

    with pytest.raises(AssistantUnavailableError) as raised:
        v.upload()

    assert (raised.value.reason, raised.value.period_end) == (reason, period_end)
    assert v.stored() == {}
    assert v.audio.audio == {}


@pytest.mark.req("RN-12")
def test_sin_suscripcion_no_se_transcribe():
    v = voice()
    v.subscriptions.deactivate(TENANT)

    with pytest.raises(AssistantUnavailableError) as raised:
        v.upload()

    assert raised.value.reason == "subscription_inactive"


# ---------------------------------------------------------------- transcribir y entregar


@pytest.mark.req("RF-VO-04")
def test_el_vocabulario_de_oficio_llega_al_adaptador():
    v = voice()
    transcription = v.upload()
    v.work(transcription)

    [received] = v.transcriber.received
    assert received.prompt == PROMPT
    assert received.duration_ms == 3000


@pytest.mark.req("RF-VO-02")
@pytest.mark.req("RF-VO-03")
def test_el_texto_se_entrega_una_sola_vez_y_se_borra():
    v = voice()
    transcription = v.upload()
    assert v.poll(transcription).status is TranscriptionStatus.QUEUED

    result = v.work(transcription)
    delivered = v.poll(transcription)

    assert result.status is TranscriptionStatus.DONE
    assert delivered.text == DEFAULT_FAKE_TEXT
    assert v.stored()[transcription.id].text is None
    assert v.stored()[transcription.id].delivered_at == NOW
    with pytest.raises(TranscriptionNotFoundError):
        v.poll(transcription)


@pytest.mark.req("RF-VO-03")
def test_el_audio_se_borra_al_terminar():
    v = voice()
    transcription = v.upload()
    v.work(transcription)

    assert transcription.id not in v.audio.audio
    assert v.audio.deleted == [transcription.id]


@pytest.mark.req("RF-VO-03")
def test_el_audio_se_borra_tambien_si_whisper_falla():
    v = voice()
    v.transcriber.fail = True
    transcription = v.upload()

    result = v.work(transcription)

    assert result.status is TranscriptionStatus.FAILED
    assert result.failure is TranscriptionFailure.FAILED
    assert transcription.id not in v.audio.audio
    assert v.poll(transcription).failure is TranscriptionFailure.FAILED


@pytest.mark.req("RF-VO-03")
def test_el_audio_se_borra_tambien_con_un_fallo_inesperado():
    class _Broken:
        async def transcribe(self, audio, *, prompt):
            raise MemoryError

    v = voice()
    v.run._transcriber = _Broken()
    transcription = v.upload()

    result = v.work(transcription)

    assert (result.failure, result.error_type) == (TranscriptionFailure.FAILED, "MemoryError")
    assert transcription.id not in v.audio.audio


@pytest.mark.req("RF-VO-03")
def test_el_tiempo_agotado_deja_la_transcripcion_fallida_y_borra_el_audio():
    class _Slow:
        async def transcribe(self, audio, *, prompt):
            await asyncio.sleep(10)
            return "tarde"

    v = voice(timeout=0.01)
    v.run._transcriber = _Slow()
    transcription = v.upload()

    result = v.work(transcription)

    assert (result.failure, result.error_type) == (TranscriptionFailure.FAILED, "TimeoutError")
    assert transcription.id not in v.audio.audio


@pytest.mark.req("RF-VO-02")
@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "...",
        "Subtítulos realizados por la comunidad de Amara.org",
        "¡Gracias por ver el vídeo!",
    ],
)
def test_vacio_o_alucinacion_es_no_se_ha_entendido(text):
    v = voice()
    v.transcriber.text = text
    transcription = v.upload()

    result = v.work(transcription)

    assert result.failure is TranscriptionFailure.NOT_UNDERSTOOD
    assert v.poll(transcription).text is None


@pytest.mark.req("RF-VO-02")
def test_una_alucinacion_dentro_de_un_dictado_no_se_toca():
    assert not is_not_understood("Gracias por ver el vídeo del baño, te mando el presupuesto")


@pytest.mark.req("RF-VO-02")
def test_un_texto_mas_largo_que_un_mensaje_del_chat_queda_fallido():
    v = voice()
    v.transcriber.text = "palabra " * 600
    transcription = v.upload()

    result = v.work(transcription)

    assert (result.failure, result.error_type) == (TranscriptionFailure.FAILED, "TextTooLong")
    assert v.poll(transcription).text is None


@pytest.mark.req("RF-VO-02")
def test_el_texto_se_juzga_sin_los_espacios_de_alrededor():
    assert classify_transcript(f"  {'x' * MAX_TEXT_LENGTH}\n").failure is None
    assert classify_transcript("x" * (MAX_TEXT_LENGTH + 1)).failure is TranscriptionFailure.FAILED
    assert classify_transcript(" Una roza. ").text == "Una roza."


@pytest.mark.req("RF-VO-03")
def test_sin_audio_en_el_tmpfs_queda_fallida():
    v = voice()
    transcription = v.upload()
    v.audio.audio.clear()

    result = v.work(transcription)

    assert (result.failure, result.error_type) == (
        TranscriptionFailure.FAILED,
        "StoredAudioNotFoundError",
    )


@pytest.mark.req("RF-VO-02")
@pytest.mark.owasp("LLM10")
def test_el_worker_vuelve_a_comprobar_el_wav_antes_de_whisper():
    # S9-06, observación 2: lo que hay en el tmpfs no llega a Whisper sin pasar parse_wav.
    v = voice()
    transcription = v.upload()
    v.audio.audio[transcription.id] = b"RIFF y nada mas"

    result = v.work(transcription)

    assert (result.failure, result.error_type) == (
        TranscriptionFailure.FAILED,
        "AudioNotSupportedError",
    )
    assert v.transcriber.received == []
    assert transcription.id not in v.audio.audio


@pytest.mark.req("RF-VO-03")
def test_una_tarea_vuelta_a_encolar_tras_morir_el_worker_queda_fallida():
    v = voice()
    transcription = v.upload()
    running = v.stored()[transcription.id].start()
    v.factory.state.transcriptions[transcription.id] = running

    result = v.work(transcription)

    assert result.status is None
    assert v.stored()[transcription.id].status is TranscriptionStatus.FAILED
    assert v.transcriber.received == []
    assert transcription.id not in v.audio.audio


@pytest.mark.req("RN-10")
def test_la_tarea_de_otra_cuenta_no_encuentra_la_transcripcion():
    v = voice()
    transcription = v.upload()

    result = v.work(transcription, tenant=OTHER_TENANT)

    assert result.status is None
    assert v.stored()[transcription.id].status is TranscriptionStatus.QUEUED
    assert v.transcriber.received == []


# ---------------------------------------------------------------- consultar y cancelar


@pytest.mark.req("RN-10")
def test_otra_cuenta_y_otro_usuario_no_la_encuentran():
    v = voice()
    transcription = v.upload()

    for other in (_user(OTHER_TENANT), _user(user=12)):
        with pytest.raises(TranscriptionNotFoundError):
            v.poll(transcription, other)
        with pytest.raises(TranscriptionNotFoundError):
            asyncio.run(v.cancel.execute(other, transcription.id))
    assert v.stored()[transcription.id].status is TranscriptionStatus.QUEUED


@pytest.mark.req("RF-VO-03")
def test_a_los_15_minutos_no_se_entrega():
    v = voice()
    transcription = v.upload()
    v.work(transcription)
    v.clock.advance(TEXT_LIFETIME)

    with pytest.raises(TranscriptionNotFoundError):
        v.poll(transcription)


@pytest.mark.req("RF-VO-01")
def test_cancelar_en_cola_no_transcribe_y_libera_el_hueco():
    v = voice()
    transcription = v.upload()
    asyncio.run(v.cancel.execute(USER, transcription.id))

    result = v.work(transcription)
    v.upload()

    assert result.status is None
    assert v.transcriber.received == []
    assert transcription.id not in v.audio.audio
    with pytest.raises(TranscriptionNotFoundError):
        v.poll(transcription)


@pytest.mark.req("RF-VO-01")
@pytest.mark.req("RF-VO-03")
def test_cancelar_borra_el_audio_en_el_momento():
    # S9-02: sin esperar al worker ni al barrido, que con el worker caído no corre.
    v = voice()
    transcription = v.upload()

    asyncio.run(v.cancel.execute(USER, transcription.id))

    assert transcription.id not in v.audio.audio
    assert v.audio.deleted == [transcription.id]


@pytest.mark.req("RF-VO-01")
def test_cancelar_en_curso_antes_de_leer_el_audio_lo_da_por_descartado():
    # Borrar el audio de una en curso es seguro: el worker no lo encuentra y
    # el resultado se descarta porque ya está cancelada.
    v = voice()
    transcription = v.upload()
    read = v.audio.read

    async def cancelled_before_reading(transcription_id):
        await v.cancel.execute(USER, transcription.id)
        return await read(transcription_id)

    v.audio.read = cancelled_before_reading  # type: ignore[method-assign]

    result = v.work(transcription)

    assert result.discarded
    assert result.error_type == "StoredAudioNotFoundError"
    assert v.stored()[transcription.id].status is TranscriptionStatus.CANCELLED
    assert v.transcriber.received == []


@pytest.mark.req("RF-VO-01")
def test_cancelar_en_curso_descarta_el_resultado():
    v = voice()
    transcription = v.upload()

    class _CancelledMeanwhile:
        async def transcribe(self, audio, *, prompt):
            await v.cancel.execute(USER, transcription.id)
            return "Texto que ya nadie quiere."

    v.run._transcriber = _CancelledMeanwhile()

    result = v.work(transcription)

    assert result.discarded
    assert v.stored()[transcription.id].status is TranscriptionStatus.CANCELLED
    assert v.stored()[transcription.id].text is None


@pytest.mark.req("RF-VO-03")
def test_cancelar_una_terminada_borra_su_texto():
    v = voice()
    transcription = v.upload()
    v.work(transcription)

    asyncio.run(v.cancel.execute(USER, transcription.id))

    assert v.stored()[transcription.id].text is None
    with pytest.raises(TranscriptionNotFoundError):
        v.poll(transcription)


# ---------------------------------------------------------------- limpieza


@pytest.mark.req("RF-VO-03")
def test_la_limpieza_borra_el_texto_no_recogido_falla_las_atascadas_y_las_filas_viejas():
    v = voice()
    old = v.upload()
    v.clock.advance(timedelta(minutes=1))
    v.work(old)
    stuck = v.upload(user=_user(user=12))
    v.clock.advance(TEXT_LIFETIME)
    purge = PurgeTranscriptions(v.factory, v.clock)

    first = asyncio.run(purge.execute(TENANT))
    v.clock.advance(timedelta(days=2))
    second = asyncio.run(purge.execute(TENANT))

    assert (first.failed, first.cleared, first.deleted) == (1, 1, 0)
    assert (second.failed, second.cleared, second.deleted) == (0, 0, 2)
    assert stuck.id not in v.stored()
    assert old.id not in v.stored()


@pytest.mark.req("RN-10")
def test_la_limpieza_de_una_cuenta_no_toca_otra():
    v = voice()
    mine = v.upload()
    v.work(mine)
    v.clock.advance(TEXT_LIFETIME)

    purged = asyncio.run(PurgeTranscriptions(v.factory, v.clock).execute(OTHER_TENANT))

    assert not purged.any
    assert v.stored()[mine.id].text == DEFAULT_FAKE_TEXT


@pytest.mark.req("RF-VO-03")
def test_el_barrido_borra_el_audio_huerfano_de_mas_de_15_minutos():
    v = voice()
    orphan = TranscriptionId(uuid4())
    asyncio.run(v.audio.save(orphan, wav()))
    v.audio.now = NOW + TEXT_LIFETIME
    recent = TranscriptionId(uuid4())
    asyncio.run(v.audio.save(recent, wav()))
    v.clock.advance(TEXT_LIFETIME + timedelta(seconds=1))

    removed = asyncio.run(SweepOrphanAudio(v.audio, v.clock).execute())

    assert removed == 1
    assert list(v.audio.audio) == [recent]
