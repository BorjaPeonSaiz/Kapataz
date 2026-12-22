"""Los dos lectores de ``speech/pinned_models.toml`` leen lo mismo (LLM03, ADR-011).

``deploy/speech_dockerfile.py`` (solo biblioteca estándar) escribe con él las
etapas del Dockerfile que descargan los modelos de Whisper, e
``infrastructure/speech/pinning.py`` comprueba con él la huella antes de
cargarlos. Si se separan, la imagen llevaría unos ficheros y ``FasterWhisper``
comprobaría otros, y ``kapataz-voz`` no arrancaría.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from kapataz.infrastructure.speech import pinning
from kapataz.infrastructure.speech.pinning import PINNED_MODELS_FILE, load_pinned_whisper_models
from tests.pdf_support import REPO_ROOT

pytestmark = [pytest.mark.owasp("LLM03"), pytest.mark.req("RF-VO-02")]

DEPLOY = REPO_ROOT / "deploy"


@pytest.fixture
def script(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    # Importa embeddings_dockerfile, que está a su lado, como cuando se ejecuta.
    monkeypatch.syspath_prepend(str(DEPLOY))
    spec = importlib.util.spec_from_file_location(
        "speech_dockerfile", DEPLOY / "speech_dockerfile.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_el_script_lee_el_fichero_del_paquete(script: ModuleType) -> None:
    package = Path(pinning.__file__).resolve().parent

    assert script.PINNED.resolve() == package / PINNED_MODELS_FILE


def _described(model) -> tuple[object, ...]:
    return (
        model.name,
        model.directory,
        model.repository,
        model.revision,
        model.license,
        tuple((file.path, file.size, file.sha256) for file in model.files),
    )


def test_los_dos_lectores_dan_los_mismos_modelos_y_ficheros(script: ModuleType) -> None:
    from_script = script.load_models(script.PINNED.read_text("utf-8"))
    from_adapter = load_pinned_whisper_models()

    assert [_described(model) for model in from_script] == [
        _described(model) for model in from_adapter.values()
    ]
    rendered = script.render(from_script)
    for model in from_adapter.values():
        assert f"AS speech-{model.name}\n" in rendered
        for file in model.files:
            assert f"--checksum=sha256:{file.sha256}" in rendered
            assert model.url(file) in rendered
            assert f"{script.MODELS_DIR}/{model.directory}/{file.path}" in rendered


def test_el_dockerfile_y_compose_del_repositorio_coinciden(
    script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    assert script.main(["--check"]) == 0, capsys.readouterr().err


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda text: text.replace("ARG VOICE_MODEL=base", "ARG VOICE_MODEL=medium"), "ARG"),
        (
            lambda text: text.replace(
                "FROM speech-${VOICE_MODEL} AS speech-model", "FROM speech-base AS speech-model"
            ),
            "FROM speech-",
        ),
        (lambda text: text.replace("COPY --from=speech-model", "COPY --from=speech-small"), "COPY"),
        (
            lambda text: text.replace("ENV VOICE_MODEL=${VOICE_MODEL}", "ENV VOICE_MODEL=small"),
            "ENV VOICE_MODEL",
        ),
    ],
)
def test_la_imagen_no_puede_anunciar_un_modelo_que_no_lleva(
    script: ModuleType, change, message: str
) -> None:
    models = script.load_models(script.PINNED.read_text("utf-8"))
    dockerfile = script.DOCKERFILE.read_text("utf-8")
    compose = script.COMPOSE.read_text("utf-8")
    assert script.coherence(dockerfile, compose, models) == []

    problems = script.coherence(change(dockerfile), compose, models)

    assert any(message in problem for problem in problems), problems


def test_un_nombre_que_no_vale_como_etapa_se_rechaza(script: ModuleType) -> None:
    text = script.PINNED.read_text("utf-8").replace('name = "base"', 'name = "Base"', 1)

    with pytest.raises(script.PinningError, match="name"):
        script.load_models(text)
