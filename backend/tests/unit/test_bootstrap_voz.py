"""Composición de la voz (ADR-011): ajustes del motor y carga del modelo al arrancar kapataz-voz.

``VOICE_BACKEND`` es ``fake`` (``FakeTranscription``) o ``whisper``, que pide
un ``VOICE_MODEL`` de ``speech/pinned_models.toml``; ``VOICE_MODEL_DIR``, una
ruta absoluta. Con ``whisper``, el modelo se carga al construir el worker y el
vocabulario de oficio tiene que caber en su prompt inicial.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from kapataz import bootstrap
from kapataz.infrastructure.settings import VoiceWorkerSettings
from kapataz.infrastructure.speech.fake_transcription import FakeTranscription
from kapataz.infrastructure.speech.pinning import SpeechModelUnavailableError
from kapataz.infrastructure.speech.whisper_transcription import MAX_PROMPT_TOKENS, FasterWhisper
from tests.support import make_settings

pytestmark = pytest.mark.req("RF-VO-02")


class _Engine:
    def transcribe(self, audio, **options):
        del audio, options
        return iter(()), None


def test_por_defecto_whisper_falso():
    settings = make_settings()

    assert settings.voice_backend == "fake"
    assert settings.voice_model is None
    assert settings.voice_model_dir == Path("/opt/kapataz/models/speech")
    assert settings.voice_cpu_threads == 1
    assert isinstance(bootstrap.build_transcriber(settings, "rozas"), FakeTranscription)


def test_whisper_necesita_modelo():
    with pytest.raises(ValidationError, match="VOICE_MODEL"):
        make_settings(voice_backend="whisper")


def test_kapataz_voz_se_configura_sin_los_secretos_de_la_app():
    # D1: kapataz-voz solo transcribe. Compose no le pasa el .env y su
    # configuración no pide la clave de sesión, la firma de las propuestas ni
    # las claves de Claude o del SMTP, ni siquiera en producción.
    settings = VoiceWorkerSettings(
        _env_file=None,
        app_env="production",
        database_url="postgresql://kapataz_app:x@kapataz-db:5432/kapataz",
        voice_backend="whisper",
        voice_model="base",
    )

    assert settings.voice_model == "base"
    assert not {
        "secret_key",
        "pending_action_secret",
        "anthropic_api_key",
        "smtp_password",
        "database_migration_url",
    } & set(VoiceWorkerSettings.model_fields)


@pytest.mark.owasp("A05")
def test_en_produccion_kapataz_voz_no_arranca_con_whisper_falso():
    # S9-06: con «fake», todo lo dictado daría el mismo texto. La api y el worker
    # general, que no transcriben, sí arrancan en producción sin VOICE_BACKEND.
    settings = VoiceWorkerSettings(
        _env_file=None,
        app_env="production",
        database_url="postgresql://kapataz_voice:x@kapataz-db:5432/kapataz",
    )

    with pytest.raises(ValueError, match="VOICE_BACKEND=whisper"):
        bootstrap.build_transcriber(settings, "rozas")


def test_kapataz_voz_con_whisper_necesita_modelo():
    with pytest.raises(ValidationError, match="VOICE_MODEL"):
        VoiceWorkerSettings(
            _env_file=None,
            app_env="local",
            database_url="postgresql://kapataz_app:x@localhost:5432/kapataz",
            voice_backend="whisper",
        )


@pytest.mark.owasp("LLM03")
def test_un_modelo_que_no_esta_fijado_no_arranca():
    with pytest.raises(ValidationError, match="pinned_models"):
        make_settings(voice_backend="whisper", voice_model="medium")


def test_la_carpeta_de_modelos_es_absoluta():
    with pytest.raises(ValidationError, match="VOICE_MODEL_DIR"):
        make_settings(voice_model_dir="modelos")


def test_al_menos_un_hilo():
    with pytest.raises(ValidationError, match="voice_cpu_threads"):
        make_settings(voice_cpu_threads=0)


@pytest.mark.owasp("LLM03")
def test_sin_el_modelo_en_su_carpeta_el_worker_no_arranca(tmp_path):
    settings = make_settings(
        voice_backend="whisper", voice_model="base", voice_model_dir=str(tmp_path)
    )

    with pytest.raises(SpeechModelUnavailableError, match="Falta"):
        bootstrap.build_transcriber(settings, "rozas")


def test_con_whisper_carga_el_modelo_fijado_con_sus_hilos(tmp_path, monkeypatch):
    loaded: list[tuple[str, Path, int]] = []

    def from_pinned(name: str, models_dir: Path, *, cpu_threads: int) -> FasterWhisper:
        loaded.append((name, models_dir, cpu_threads))
        return FasterWhisper(_Engine(), lambda _text: 10)

    monkeypatch.setattr(FasterWhisper, "from_pinned", from_pinned)
    settings = make_settings(
        voice_backend="whisper",
        voice_model="small",
        voice_model_dir=str(tmp_path),
        voice_cpu_threads=2,
    )

    assert isinstance(bootstrap.build_transcriber(settings, "rozas"), FasterWhisper)
    assert loaded == [("small", tmp_path, 2)]


@pytest.mark.req("RF-VO-04")
def test_un_vocabulario_que_no_cabe_en_el_prompt_no_arranca(tmp_path, monkeypatch):
    monkeypatch.setattr(
        FasterWhisper,
        "from_pinned",
        lambda *_args, **_kwargs: FasterWhisper(_Engine(), lambda _text: MAX_PROMPT_TOKENS + 1),
    )
    settings = make_settings(
        voice_backend="whisper", voice_model="base", voice_model_dir=str(tmp_path)
    )

    with pytest.raises(ValueError, match="vocabulario de oficio"):
        bootstrap.build_transcriber(settings, "rozas")
