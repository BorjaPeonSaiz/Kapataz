"""Fijado de los modelos de embeddings y comprobación de su huella (LLM03, ADR-007, ADR-022).

``pinned_models.toml`` fija cada modelo candidato: su nombre en fastembed, la
dimensión, la licencia, el repositorio de origen con la **revisión** exacta y
cada fichero que se carga, con su tamaño y su SHA-256. Es la fuente de:

- la etapa ``models`` del Dockerfile (fase 2.2), que descarga cada fichero de
  ``PinnedModel.url`` con ``ADD --checksum=sha256:...``;
- ``LocalEmbeddings``, que comprueba la huella de los ficheros **antes** de
  cargarlos y se niega si falta uno o no coincide. Nunca descarga nada.

Los modelos no se suben al repositorio. En local se guardan en
``models/embeddings/<directory>/`` (ignorado por git); en la imagen, donde
diga la etapa ``models``.
"""

__all__ = [
    "PINNED_MODELS_FILE",
    "ModelRuntime",
    "PinnedFile",
    "PinnedModel",
    "load_pinned_models",
    "verify_model_files",
]

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from kapataz.application.ports.embeddings import EmbeddingModel, EmbeddingModelUnavailableError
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


class ModelRuntime(StrEnum):
    """Cómo lo ejecuta fastembed: una red ONNX o un modelo estático (model2vec) con numpy."""

    ONNX = "onnx"
    STATIC = "static"


@dataclass(frozen=True, slots=True, kw_only=True)
class PinnedModel:
    """Un modelo fijado.

    ``name`` es el nombre del modelo en fastembed, que decide cómo se ejecuta
    (fichero de pesos, agregación y normalización). ``repository`` y
    ``revision`` son el origen en Hugging Face: la revisión es un *commit*,
    nunca una rama. ``directory`` es su carpeta dentro del directorio de
    modelos.
    """

    name: str
    dimension: int
    license: str
    runtime: ModelRuntime
    repository: str
    revision: str
    directory: str
    files: tuple[PinnedFile, ...]

    @property
    def embedding_model(self) -> EmbeddingModel:
        """Lo que se guarda con cada vector: el nombre y la revisión, y la dimensión."""
        return EmbeddingModel(id=f"{self.name}@{self.revision}", dimension=self.dimension)

    @property
    def size(self) -> int:
        return sum(file.size for file in self.files)

    def url(self, file: PinnedFile) -> str:
        """De dónde se descarga ``file`` en la revisión fijada (etapa ``models`` del Dockerfile)."""
        return huggingface_url(self.repository, self.revision, file)


def load_pinned_models(text: str | None = None) -> Mapping[str, PinnedModel]:
    """Los modelos fijados, por nombre. Sin ``text``, lee ``pinned_models.toml`` del paquete.

    Lanza ``ValueError`` si el fichero no es válido: un fijado incompleto no
    se usa a medias.
    """
    if text is None:
        text = (
            resources.files("kapataz.infrastructure.embeddings")
            .joinpath(PINNED_MODELS_FILE)
            .read_text("utf-8")
        )
    data = tomllib.loads(text)
    if data.get("schema_version") != SCHEMA_VERSION:
        msg = f"{PINNED_MODELS_FILE}: se espera schema_version = {SCHEMA_VERSION}."
        raise ValueError(msg)
    models: dict[str, PinnedModel] = {}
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


def verify_model_files(model: PinnedModel, models_dir: Path) -> Path:
    """Comprueba que los ficheros del modelo están y son los fijados; devuelve su directorio.

    Lanza ``EmbeddingModelUnavailableError`` si falta alguno o si su tamaño o
    su huella no coinciden (LLM03). El mensaje dice qué fichero y qué hacer;
    nunca lleva su contenido. No descarga nada.
    """
    directory = models_dir / model.directory
    problem = first_file_problem(model.files, directory)
    if problem is None:
        return directory
    file, kind = problem
    if kind is FileProblem.MISSING:
        msg = (
            f"Falta {file.path} del modelo de embeddings {model.name} en {directory}. "
            "Los modelos no se descargan al arrancar: van en la imagen (etapa «models») "
            "o se copian a mano desde la revisión fijada."
        )
    else:
        msg = (
            f"{file.path} del modelo de embeddings {model.name} no es el fijado: "
            f"su huella no coincide con {PINNED_MODELS_FILE} (LLM03). No se carga."
        )
    raise EmbeddingModelUnavailableError(msg)


def _model(entry: Mapping[str, Any]) -> PinnedModel:
    name = required_string(PINNED_MODELS_FILE, entry, "name")
    files = parse_files(PINNED_MODELS_FILE, name, entry.get("files", []))
    dimension = entry.get("dimension")
    if type(dimension) is not int or dimension < 1:
        msg = f"{PINNED_MODELS_FILE}: {name} necesita una dimensión positiva."
        raise ValueError(msg)
    model = PinnedModel(
        name=name,
        dimension=dimension,
        license=required_string(PINNED_MODELS_FILE, entry, "license"),
        runtime=ModelRuntime(required_string(PINNED_MODELS_FILE, entry, "runtime")),
        repository=matching_string(PINNED_MODELS_FILE, entry, "repository", REPOSITORY),
        revision=matching_string(PINNED_MODELS_FILE, entry, "revision", REVISION),
        directory=matching_string(PINNED_MODELS_FILE, entry, "directory", DIRECTORY),
        files=files,
    )
    _ = model.embedding_model  # el identificador cabe en ``chunk_embeddings.model``
    return model
