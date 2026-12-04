"""Los dos lectores de ``pinned_models.toml`` leen lo mismo (LLM03, ADR-007).

``deploy/embeddings_dockerfile.py`` (solo biblioteca estándar) escribe con él
las etapas del Dockerfile que descargan los modelos, y
``infrastructure/embeddings/pinning.py`` comprueba con él la huella antes de
cargarlos. Cada uno lo lee a su manera: si se separan, la imagen llevaría unos
ficheros y el adaptador comprobaría otros, y el modelo no cargaría.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from kapataz.infrastructure.embeddings import pinning
from kapataz.infrastructure.embeddings.pinning import PINNED_MODELS_FILE, load_pinned_models
from tests.pdf_support import REPO_ROOT

pytestmark = [pytest.mark.owasp("LLM03"), pytest.mark.req("RF-CO-04")]

SCRIPT = REPO_ROOT / "deploy" / "embeddings_dockerfile.py"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("embeddings_dockerfile", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_el_script_lee_el_fichero_del_paquete() -> None:
    # El adaptador lo lee como recurso de su paquete; el script, por su ruta.
    package = Path(pinning.__file__).resolve().parent

    assert _script().PINNED.resolve() == package / PINNED_MODELS_FILE


def _described(model) -> tuple[object, ...]:
    """Lo que tienen en común las dos lecturas de un modelo (las dos clases son distintas)."""
    return (
        model.name,
        model.directory,
        model.repository,
        model.revision,
        model.dimension,
        model.license,
        tuple((file.path, file.size, file.sha256) for file in model.files),
    )


def test_los_dos_lectores_dan_los_mismos_modelos_y_ficheros() -> None:
    script = _script()
    from_script = script.load_models(script.PINNED.read_text("utf-8"))
    from_adapter = load_pinned_models()

    assert [_described(model) for model in from_script] == [
        _described(model) for model in from_adapter.values()
    ]
    # Y el Dockerfile descarga cada fichero de la URL que da el adaptador, con su huella.
    rendered = script.render(from_script)
    for model in from_adapter.values():
        for file in model.files:
            assert f"--checksum=sha256:{file.sha256}" in rendered
            assert model.url(file) in rendered
