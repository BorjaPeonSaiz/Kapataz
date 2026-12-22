"""Los modelos de Whisper son los fijados, con su huella, y no se descargan (LLM03, ADR-011).

- ``speech/pinned_models.toml`` fija los tres candidatos del Bloque 9 (D10)
  con revisión, ficheros, tamaño y SHA-256; un fijado incompleto o ambiguo no
  se acepta.
- ``FasterWhisper`` comprueba la huella **antes** de cargar: si falta un
  fichero o no coincide, no llega a abrir faster-whisper.
- Con el modelo en local (``models/speech/``, ignorado por git, o
  ``KAPATAZ_SPEECH_DIR``), se carga de verdad sin red, el vocabulario de oficio
  cabe en su prompt inicial y el silencio no da texto. Sin él, se salta: CI no
  tiene los modelos ni red para bajarlos.
"""

import asyncio
import hashlib
import os
import re
import socket
import sys
from pathlib import Path

import pytest

from kapataz.domain.speech.wav import parse_wav, wav_bytes
from kapataz.infrastructure.pinned_files import PinnedFile
from kapataz.infrastructure.speech.pinning import (
    PinnedWhisperModel,
    SpeechModelUnavailableError,
    load_pinned_whisper_models,
    verify_whisper_files,
)
from kapataz.infrastructure.speech.vocabulary import load_trade_vocabulary
from kapataz.infrastructure.speech.whisper_transcription import MAX_PROMPT_TOKENS, FasterWhisper
from tests.pdf_support import REPO_ROOT

pytestmark = [pytest.mark.owasp("LLM03"), pytest.mark.req("RF-VO-02")]

CANDIDATES = ("base", "small", "large-v3-turbo")
MODELS_DIR = Path(os.environ.get("KAPATAZ_SPEECH_DIR") or REPO_ROOT / "models" / "speech")

_VALID = """
schema_version = 1

[[models]]
name = "modelo"
license = "MIT"
repository = "org/modelo-ct2"
revision = "0123456789abcdef0123456789abcdef01234567"
directory = "modelo"

[[models.files]]
path = "model.bin"
size = 10
sha256 = "{sha}"
""".replace("{sha}", "a" * 64)


# ------------------------------------------------------------ fichero de fijado


def test_el_fichero_de_fijado_tiene_los_tres_candidatos_con_huella() -> None:
    models = load_pinned_whisper_models()

    assert tuple(models) == CANDIDATES
    for model in models.values():
        assert re.fullmatch(r"[0-9a-f]{40}", model.revision), "La revisión es un commit."
        assert model.license == "MIT"
        assert model.id == f"{model.name}@{model.revision}"
        paths = {file.path for file in model.files}
        assert {"model.bin", "config.json", "tokenizer.json"} <= paths
        for file in model.files:
            assert re.fullmatch(r"[0-9a-f]{64}", file.sha256)
            assert file.size > 0
            assert model.url(file) == (
                f"https://huggingface.co/{model.repository}/resolve/{model.revision}/{file.path}"
            )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda text: text.replace("schema_version = 1", "schema_version = 2"), "schema"),
        (
            lambda text: text.replace('"0123456789abcdef0123456789abcdef01234567"', '"main"'),
            "revision",
        ),
        (lambda text: text.replace('"model.bin"', '"../model.bin"'), "ruta"),
        (lambda text: text.replace('name = "modelo"', 'name = "../modelo"'), "name"),
        (lambda text: text.replace("a" * 64, "a" * 63), "sha256"),
        (lambda text: text.replace("size = 10", "size = 0"), "tamaño"),
        (lambda text: text + text.split("schema_version = 1", 1)[1], "repetido"),
        (lambda text: text.split("[[models.files]]", 1)[0], "ningún fichero"),
        (lambda text: text.split("[[models]]", 1)[0], "ningún modelo"),
    ],
)
def test_un_fijado_incompleto_o_ambiguo_se_rechaza(change, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_pinned_whisper_models(change(_VALID))


# ------------------------------------------------------------ huella antes de cargar


def _model_in(directory: Path, content: bytes = b"pesos del modelo") -> PinnedWhisperModel:
    (directory / "modelo").mkdir(parents=True, exist_ok=True)
    (directory / "modelo" / "model.bin").write_bytes(content)
    return PinnedWhisperModel(
        name="modelo",
        license="MIT",
        repository="org/modelo",
        revision="0" * 40,
        directory="modelo",
        files=(
            PinnedFile(
                path="model.bin", size=len(content), sha256=hashlib.sha256(content).hexdigest()
            ),
        ),
    )


def test_con_la_huella_correcta_devuelve_el_directorio(tmp_path: Path) -> None:
    assert verify_whisper_files(_model_in(tmp_path), tmp_path) == tmp_path / "modelo"


def test_falta_un_fichero(tmp_path: Path) -> None:
    model = _model_in(tmp_path)
    (tmp_path / "modelo" / "model.bin").unlink()

    with pytest.raises(SpeechModelUnavailableError, match=r"Falta model\.bin.*no se descargan"):
        verify_whisper_files(model, tmp_path)


@pytest.mark.parametrize("tampered", [b"pesos del modelX", b"pesos del modelo y algo mas"])
def test_la_huella_no_coincide(tmp_path: Path, tampered: bytes) -> None:
    model = _model_in(tmp_path)
    (tmp_path / "modelo" / "model.bin").write_bytes(tampered)

    with pytest.raises(SpeechModelUnavailableError, match="no es el fijado"):
        verify_whisper_files(model, tmp_path)


def test_sin_el_modelo_no_abre_faster_whisper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Si llegara a importarlo, fallaría al leer este módulo vacío.
    monkeypatch.setitem(sys.modules, "faster_whisper", None)

    with pytest.raises(SpeechModelUnavailableError, match="Falta"):
        FasterWhisper.from_pinned("base", tmp_path, cpu_threads=1)


# ------------------------------------------------------------ modelo real, si está en local


def _present(name: str, *, only: str | None = None) -> bool:
    model = load_pinned_whisper_models()[name]
    return all(
        (MODELS_DIR / model.directory / file.path).is_file()
        for file in model.files
        if only is None or file.path == only
    )


def _skip_unless_present(name: str, *, only: str | None = None) -> pytest.MarkDecorator:
    return pytest.mark.skipif(
        not _present(name, only=only),
        reason=(
            f"{name} no está en local ({MODELS_DIR}); CI no lo tiene ni lo descarga. "
            "Se copia desde la revisión de speech/pinned_models.toml."
        ),
    )


@pytest.mark.req("RF-VO-04")
@pytest.mark.parametrize(
    "name",
    [
        pytest.param(name, marks=_skip_unless_present(name, only="tokenizer.json"))
        for name in CANDIDATES
    ],
)
def test_el_vocabulario_de_oficio_cabe_en_el_prompt_de_cada_candidato(name: str) -> None:
    from tokenizers import Tokenizer  # noqa: PLC0415 - solo con el tokenizador en local

    model = load_pinned_whisper_models()[name]
    tokenizer = Tokenizer.from_file(str(MODELS_DIR / model.directory / "tokenizer.json"))
    prompt = " " + load_trade_vocabulary().strip()

    assert len(tokenizer.encode(prompt, add_special_tokens=False).ids) <= MAX_PROMPT_TOKENS


@pytest.mark.slow
@pytest.mark.parametrize(
    "name", [pytest.param(name, marks=_skip_unless_present(name)) for name in CANDIDATES]
)
def test_modelo_real_cargado_sin_red(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*_args, **_kwargs):
        raise AssertionError("El modelo de Whisper ha intentado usar la red.")

    # Sin resolver nombres no hay descarga posible. No se toca socket.connect:
    # el bucle de asyncio en Windows lo usa para su par de sockets interno.
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    for variable in (
        "HF_HUB_OFFLINE",
        "HF_HUB_DISABLE_TELEMETRY",
        "TOKENIZERS_PARALLELISM",
        "ORT_DISABLE_TELEMETRY",
    ):
        monkeypatch.setenv(variable, os.environ.get(variable, ""))
    whisper = FasterWhisper.from_pinned(name, MODELS_DIR, cpu_threads=1)
    vocabulary = load_trade_vocabulary()
    whisper.require_prompt_fits(vocabulary)

    silence = parse_wav(wav_bytes(b"\x00\x00" * 32_000))

    assert asyncio.run(whisper.transcribe(silence, prompt=vocabulary)) == ""
