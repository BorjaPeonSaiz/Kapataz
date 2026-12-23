"""Fijado de los modelos de Whisper y comprobación de su huella (LLM03, ADR-011, ADR-022).

``pinned_models.toml`` fija cada candidato del Bloque 9 (D10): su nombre, la
licencia, el repositorio de origen con la **revisión** exacta y cada fichero
que se carga, con su tamaño y su SHA-256. ``FasterWhisper`` comprueba la
huella **antes** de cargar y se niega si falta un fichero o no coincide.
Nunca descarga nada.
"""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from kapataz.infrastructure.pinned_files import (
    DIRECTORY,
    REPOSITORY,
    REVISION,
    FileProblem,
    PinnedFile,
    first_file_problem,
    huggingface_url,
    matching_string,
    parse_files,
    required_string,
)

PINNED_MODELS_FILE: Final = "pinned_models.toml"
SCHEMA_VERSION: Final = 1


class SpeechModelUnavailableError(Exception):
    """El modelo de Whisper no está o no es el fijado: ``kapataz-voz`` no arranca."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PinnedWhisperModel:
    """Un modelo de Whisper fijado. ``name`` es el valor de ``VOICE_MODEL``."""

    name: str
    license: str
    repository: str
    revision: str
    directory: str
    files: tuple[PinnedFile, ...]

    @property
    def id(self) -> str:
        """Lo que anota la evaluación: el nombre y la revisión."""
        return f"{self.name}@{self.revision}"

    @property
    def size(self) -> int:
        return sum(file.size for file in self.files)

    def url(self, file: PinnedFile) -> str:
        return huggingface_url(self.repository, self.revision, file)


def load_pinned_whisper_models(text: str | None = None) -> Mapping[str, PinnedWhisperModel]:
    """Los modelos fijados, por nombre. Sin ``text``, lee ``pinned_models.toml`` del paquete.

    ``ValueError`` si el fichero no es válido: un fijado incompleto no se usa a medias.
    """
    if text is None:
        text = (
            resources.files("kapataz.infrastructure.speech")
            .joinpath(PINNED_MODELS_FILE)
            .read_text("utf-8")
        )
    data = tomllib.loads(text)
    if data.get("schema_version") != SCHEMA_VERSION:
        msg = f"{PINNED_MODELS_FILE}: se espera schema_version = {SCHEMA_VERSION}."
        raise ValueError(msg)
    models: dict[str, PinnedWhisperModel] = {}
    directories: set[str] = set()
    for entry in data.get("models", []):
        model = _model(entry)
        if model.name in models or model.directory in directories:
            msg = f"{PINNED_MODELS_FILE}: {model.name} está repetido."
            raise ValueError(msg)
        models[model.name] = model
        directories.add(model.directory)
    if not models:
        msg = f"{PINNED_MODELS_FILE} no fija ningún modelo."
        raise ValueError(msg)
    return MappingProxyType(models)


def verify_whisper_files(model: PinnedWhisperModel, models_dir: Path) -> Path:
    """Comprueba que los ficheros del modelo están y son los fijados; devuelve su directorio.

    ``SpeechModelUnavailableError`` si falta alguno o si su tamaño o su huella
    no coinciden (LLM03). No descarga nada.
    """
    directory = models_dir / model.directory
    problem = first_file_problem(model.files, directory)
    if problem is None:
        return directory
    file, kind = problem
    if kind is FileProblem.MISSING:
        msg = (
            f"Falta {file.path} del modelo de Whisper {model.name} en {directory}. "
            "Los modelos no se descargan al arrancar: van en la imagen "
            "o se copian a mano desde la revisión fijada."
        )
    else:
        msg = (
            f"{file.path} del modelo de Whisper {model.name} no es el fijado: "
            f"su huella no coincide con {PINNED_MODELS_FILE} (LLM03). No se carga."
        )
    raise SpeechModelUnavailableError(msg)


def _model(entry: Mapping[str, Any]) -> PinnedWhisperModel:
    name = matching_string(PINNED_MODELS_FILE, entry, "name", DIRECTORY)
    return PinnedWhisperModel(
        name=name,
        license=required_string(PINNED_MODELS_FILE, entry, "license"),
        repository=matching_string(PINNED_MODELS_FILE, entry, "repository", REPOSITORY),
        revision=matching_string(PINNED_MODELS_FILE, entry, "revision", REVISION),
        directory=matching_string(PINNED_MODELS_FILE, entry, "directory", DIRECTORY),
        files=parse_files(PINNED_MODELS_FILE, name, entry.get("files", [])),
    )
