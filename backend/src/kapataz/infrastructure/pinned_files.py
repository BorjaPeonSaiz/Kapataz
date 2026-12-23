"""Ficheros de un modelo fijado con su huella (LLM03, ADR-022).

Lo común a los modelos que se cargan en nuestro servidor sin red: los de
embeddings (``infrastructure/embeddings/pinned_models.toml``, ADR-007) y los
de Whisper (``infrastructure/speech/pinned_models.toml``, ADR-011). Cada
fijado da el repositorio de Hugging Face con la **revisión** exacta (un
*commit*, nunca una rama), su carpeta y cada fichero que se carga, con su
tamaño y su SHA-256.

Aquí se leen y se validan esas entradas, y se comprueba la huella de los
ficheros antes de cargarlos. Cada adaptador decide qué error lanza y qué más
fija de su modelo.
"""

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any, Final

SHA256: Final = re.compile(r"[0-9a-f]{64}")
REVISION: Final = re.compile(r"[0-9a-f]{40}")
REPOSITORY: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*")
DIRECTORY: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_HASH_BLOCK = 1 << 20


@dataclass(frozen=True, slots=True)
class PinnedFile:
    """Un fichero del modelo: ruta relativa a su directorio, tamaño en bytes y SHA-256."""

    path: str
    size: int
    sha256: str


class FileProblem(StrEnum):
    MISSING = "missing"
    MISMATCH = "mismatch"


def huggingface_url(repository: str, revision: str, file: PinnedFile) -> str:
    """De dónde se descarga ``file`` en la revisión fijada (etapa de modelos del Dockerfile)."""
    return f"https://huggingface.co/{repository}/resolve/{revision}/{file.path}"


def first_file_problem(
    files: Iterable[PinnedFile], directory: Path
) -> tuple[PinnedFile, FileProblem] | None:
    """El primer fichero que falta o no es el fijado (tamaño o SHA-256); ``None`` si están todos."""
    for file in files:
        path = directory / file.path
        if not path.is_file():
            return file, FileProblem.MISSING
        if path.stat().st_size != file.size or _sha256(path) != file.sha256:
            return file, FileProblem.MISMATCH
    return None


def parse_files(
    source: str, model: str, entries: Iterable[Mapping[str, Any]]
) -> tuple[PinnedFile, ...]:
    """Los ficheros de ``model``. ``ValueError`` si no hay ninguno, se repite o uno no vale."""
    files = tuple(_file(source, model, entry) for entry in entries)
    if not files:
        msg = f"{source}: {model} no fija ningún fichero."
        raise ValueError(msg)
    if len({file.path for file in files}) != len(files):
        msg = f"{source}: {model} repite un fichero."
        raise ValueError(msg)
    return files


def required_string(source: str, entry: Mapping[str, Any], key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value or value != value.strip():
        msg = f"{source}: falta «{key}» o no es un texto."
        raise ValueError(msg)
    return value


def matching_string(
    source: str, entry: Mapping[str, Any], key: str, pattern: re.Pattern[str]
) -> str:
    value = required_string(source, entry, key)
    if pattern.fullmatch(value) is None:
        msg = f"{source}: «{key}» no tiene la forma esperada."
        raise ValueError(msg)
    return value


def _file(source: str, model: str, entry: Mapping[str, Any]) -> PinnedFile:
    path = required_string(source, entry, "path")
    pure = PurePosixPath(path)
    # Ruta relativa y sin «..»: un fijado no puede apuntar fuera de su directorio.
    if pure.is_absolute() or ".." in pure.parts or "\\" in path or str(pure) != path:
        msg = f"{source}: ruta no válida en {model}."
        raise ValueError(msg)
    size = entry.get("size")
    if type(size) is not int or size < 1:
        msg = f"{source}: {model}/{path} necesita su tamaño."
        raise ValueError(msg)
    return PinnedFile(path=path, size=size, sha256=matching_string(source, entry, "sha256", SHA256))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(_HASH_BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()
