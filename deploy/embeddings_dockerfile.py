"""Genera o comprueba las etapas de los modelos de embeddings del Dockerfile.

La fuente única de los modelos es el fichero de fijado
(backend/src/kapataz/infrastructure/embeddings/pinned_models.toml: repositorio,
revisión, ficheros, tamaño y SHA-256; LLM03, ADR-007, ADR-022). El Dockerfile
no repite esa lista a mano: el bloque entre los marcadores «>>> modelos de
embeddings» y «<<< modelos de embeddings» lo escribe este script.

    python3 deploy/embeddings_dockerfile.py --check   # el CI: falla si no coincide
    python3 deploy/embeddings_dockerfile.py --write   # reescribe el bloque

En Windows, sin python3: uv run --no-project --python 3.12 python ...

Por cada modelo, una etapa «embeddings-<clave>» que parte de «runtime-base» y
descarga cada fichero con ADD --checksum=sha256:... desde la revisión fijada
de Hugging Face, de solo lectura (root, 0644) en EMBEDDINGS_MODEL_DIR. La
etapa fija también EMBEDDINGS_MODEL, así que la imagen nunca lleva un modelo
y anuncia otro. La clave es el «directory» del fijado en minúsculas (los
nombres de etapa de Docker no admiten mayúsculas ni «/»), y el argumento de
construcción EMBEDDINGS_MODEL_KEY elige la etapa: BuildKit solo construye, y
solo descarga, la del modelo elegido.

--check comprueba además:
- que el valor por defecto de EMBEDDINGS_MODEL_KEY es una de las claves;
- que EMBEDDINGS_MODEL_DIR es el mismo en el Dockerfile y en docker-compose.yml.

Solo biblioteca estándar (tomllib: Python 3.11 o posterior). Cada valor se
valida con una expresión estricta antes de escribirlo en el Dockerfile: el
fijado no puede inyectar instrucciones.
"""

import argparse
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PINNED = ROOT / "backend/src/kapataz/infrastructure/embeddings/pinned_models.toml"
DOCKERFILE = ROOT / "Dockerfile"
COMPOSE = ROOT / "docker-compose.yml"

MODELS_DIR = "/opt/kapataz/models/embeddings"
BASE_STAGE = "runtime-base"
KEY_ARG = "EMBEDDINGS_MODEL_KEY"
BEGIN = "# >>> modelos de embeddings"
END = "# <<< modelos de embeddings"

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*")
_REVISION = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_KEY = re.compile(r"[a-z][a-z0-9._-]*")
_LICENSE = re.compile(r"[A-Za-z0-9.+-]+")


class PinningError(ValueError):
    """El fichero de fijado no sirve para generar el Dockerfile."""


@dataclass(frozen=True)
class File:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Model:
    name: str
    key: str
    directory: str
    repository: str
    revision: str
    dimension: int
    license: str
    files: tuple[File, ...]


def _text(entry: dict[str, object], key: str, pattern: re.Pattern[str], where: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        msg = f"{where}: «{key}» falta o no tiene la forma esperada"
        raise PinningError(msg)
    return value


def _path(entry: dict[str, object], where: str) -> str:
    value = entry.get("path")
    if not isinstance(value, str) or not all(
        _SEGMENT.fullmatch(part) and part not in {".", ".."} for part in value.split("/")
    ):
        msg = f"{where}: ruta de fichero no válida"
        raise PinningError(msg)
    return value


def _positive(entry: dict[str, object], key: str, where: str) -> int:
    value = entry.get(key)
    if type(value) is not int or value < 1:
        msg = f"{where}: «{key}» debe ser un entero positivo"
        raise PinningError(msg)
    return value


def load_models(text: str) -> list[Model]:
    """Los modelos del fijado, validados, en el orden del fichero."""
    data = tomllib.loads(text)
    if data.get("schema_version") != 1:
        msg = "pinned_models.toml: se espera schema_version = 1"
        raise PinningError(msg)
    models: list[Model] = []
    keys: set[str] = set()
    for entry in data.get("models", []):
        where = f"pinned_models.toml, modelo {len(models) + 1}"
        name = _text(entry, "name", _NAME, where)
        directory = _text(entry, "directory", _SEGMENT, name)
        key = directory.lower()
        if _KEY.fullmatch(key) is None or key in keys:
            msg = f"{name}: «{directory}» no da una clave de etapa válida y única"
            raise PinningError(msg)
        keys.add(key)
        files: list[File] = []
        for item in entry.get("files", []):
            path = _path(item, name)
            files.append(
                File(
                    path=path,
                    size=_positive(item, "size", f"{name}/{path}"),
                    sha256=_text(item, "sha256", _SHA256, f"{name}/{path}"),
                )
            )
        if not files or len({file.path for file in files}) != len(files):
            msg = f"{name}: sin ficheros o con ficheros repetidos"
            raise PinningError(msg)
        models.append(
            Model(
                name=name,
                key=key,
                directory=directory,
                repository=_text(entry, "repository", _NAME, name),
                revision=_text(entry, "revision", _REVISION, name),
                dimension=_positive(entry, "dimension", name),
                license=_text(entry, "license", _LICENSE, name),
                files=tuple(files),
            )
        )
    if not models:
        msg = "pinned_models.toml no fija ningún modelo"
        raise PinningError(msg)
    return models


def _megabytes(size: int) -> str:
    return f"{round(size / 1_000_000)} MB"


def render(models: list[Model]) -> str:
    """El bloque del Dockerfile, marcadores incluidos, terminado en salto de línea."""
    lines = [
        f"{BEGIN} (generado por deploy/embeddings_dockerfile.py",
        "# desde backend/src/kapataz/infrastructure/embeddings/pinned_models.toml;",
        "# no se edita a mano: python3 deploy/embeddings_dockerfile.py --write).",
        f"# {KEY_ARG} -> modelo (dimensión, tamaño, licencia):",
    ]
    for model in models:
        size = sum(file.size for file in model.files)
        lines.append(
            f"#   {model.key} -> {model.name}"
            f" ({model.dimension}, {_megabytes(size)}, {model.license})"
        )
    for model in models:
        target = f"{MODELS_DIR}/{model.directory}"
        # ADD --chmod también aplica el modo a los directorios que crea, y con
        # 0644 el usuario 10001 no podría entrar: se crean antes, con 0755.
        directories = sorted(
            {target}
            | {
                f"{target}/{file.path.rsplit('/', 1)[0]}"
                for file in model.files
                if "/" in file.path
            }
        )
        lines += [
            "",
            f"FROM {BASE_STAGE} AS embeddings-{model.key}",
            f"RUN install -d -m 0755 {' '.join(directories)}",
        ]
        for file in model.files:
            url = f"https://huggingface.co/{model.repository}/resolve/{model.revision}/{file.path}"
            lines += [
                f"ADD --checksum=sha256:{file.sha256} --chmod=0644 \\",
                f"    {url} \\",
                f"    {target}/{file.path}",
            ]
        lines += [
            f"ENV EMBEDDINGS_MODEL={model.name}",
            f'LABEL es.kodigolab.kapataz.embeddings-model="{model.name}@{model.revision}"',
        ]
    lines.append(END)
    return "\n".join(lines) + "\n"


def _split(dockerfile: str, begin: str = BEGIN, end_marker: str = END) -> tuple[str, str, str]:
    """Antes, bloque y después: de ``begin`` hasta el final de la línea de ``end_marker``.

    También lo usa deploy/speech_dockerfile.py, con los marcadores del bloque de Whisper.
    """
    if dockerfile.count(begin) != 1 or dockerfile.count(end_marker) != 1:
        msg = f"El Dockerfile debe tener una vez «{begin}» y una vez «{end_marker}»"
        raise PinningError(msg)
    start = dockerfile.index(begin)
    end = dockerfile.index(end_marker) + len(end_marker)
    if end < start or not dockerfile[end:].startswith("\n"):
        msg = f"Los marcadores «{begin}» y «{end_marker}» están desordenados"
        raise PinningError(msg)
    return dockerfile[:start], dockerfile[start : end + 1], dockerfile[end + 1 :]


def coherence(dockerfile: str, compose: str, models: list[Model]) -> list[str]:
    """Lo que debe coincidir fuera del bloque generado."""
    found: list[str] = []
    keys = {model.key for model in models}
    defaults = re.findall(rf"^ARG {KEY_ARG}=(\S+)\s*$", dockerfile, flags=re.MULTILINE)
    if len(defaults) != 1 or defaults[0] not in keys:
        found.append(
            f"Dockerfile: hace falta un único «ARG {KEY_ARG}=<clave>» global con una de: "
            + ", ".join(sorted(keys))
        )
    if not re.search(
        rf"^FROM embeddings-\$\{{{KEY_ARG}\}} AS runtime\s*$", dockerfile, flags=re.MULTILINE
    ):
        found.append(f"Dockerfile: falta «FROM embeddings-${{{KEY_ARG}}} AS runtime»")
    if not re.search(
        rf"^(?:ENV)?\s+EMBEDDINGS_MODEL_DIR={re.escape(MODELS_DIR)}(?:\s|$)",
        dockerfile,
        re.MULTILINE,
    ):
        found.append(f"Dockerfile: ENV EMBEDDINGS_MODEL_DIR debe ser {MODELS_DIR}")
    if not re.search(
        rf"^\s+EMBEDDINGS_MODEL_DIR: {re.escape(MODELS_DIR)}\s*$", compose, re.MULTILINE
    ):
        found.append(f"docker-compose.yml: EMBEDDINGS_MODEL_DIR debe ser {MODELS_DIR}")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="falla si el Dockerfile no coincide")
    mode.add_argument("--write", action="store_true", help="reescribe el bloque generado")
    args = parser.parse_args(argv)

    try:
        models = load_models(PINNED.read_text("utf-8"))
        dockerfile = DOCKERFILE.read_text("utf-8")
        before, block, after = _split(dockerfile)
        expected = render(models)
        if args.write:
            dockerfile = before + expected + after
            with DOCKERFILE.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(dockerfile)
            block = expected
        problems = coherence(dockerfile, COMPOSE.read_text("utf-8"), models)
    except (OSError, PinningError, tomllib.TOMLDecodeError) as error:
        sys.stderr.write(f"embeddings_dockerfile: {error}\n")
        return 2
    if block != expected:
        problems.insert(
            0,
            "Dockerfile: el bloque de modelos de embeddings no coincide con pinned_models.toml; "
            "ejecuta python3 deploy/embeddings_dockerfile.py --write",
        )
    for problem in problems:
        sys.stderr.write(f"embeddings_dockerfile: {problem}\n")
    if not problems:
        sys.stdout.write(
            f"embeddings_dockerfile: el Dockerfile coincide con el fijado ({len(models)} modelos)\n"
        )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
