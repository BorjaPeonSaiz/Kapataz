"""Genera o comprueba las etapas de los modelos de Whisper del Dockerfile.

La fuente única de los modelos es el fichero de fijado
(backend/src/kapataz/infrastructure/speech/pinned_models.toml: repositorio,
revisión, ficheros, tamaño y SHA-256; LLM03, ADR-011, ADR-022). El bloque
entre los marcadores «>>> modelos de Whisper» y «<<< modelos de Whisper» lo
escribe este script, como deploy/embeddings_dockerfile.py el de los
embeddings, del que toma la validación y el troceado del Dockerfile.

    python3 deploy/speech_dockerfile.py --check   # el CI: falla si no coincide
    python3 deploy/speech_dockerfile.py --write   # reescribe el bloque

En Windows, sin python3: uv run --no-project --python 3.12 python ...

Por cada modelo, una etapa «speech-<nombre>» que parte de «runtime-base» y
descarga cada fichero con ADD --checksum=sha256:... desde la revisión fijada
de Hugging Face, de solo lectura (root, 0644) en VOICE_MODEL_DIR. El
argumento de construcción VOICE_MODEL elige la etapa («FROM
speech-${VOICE_MODEL} AS speech-model»), y la etapa final copia de ella
solo el directorio de los modelos y fija VOICE_MODEL con la misma clave: la
imagen nunca anuncia un modelo que no lleva. BuildKit solo construye, y solo
descarga, la etapa elegida. La clave es el nombre del fijado (el valor de
VOICE_MODEL), que tiene que valer como nombre de etapa.

La imagen lleva los dos modelos, el de embeddings y el de Whisper, aunque
cada contenedor solo carga uno: es la misma imagen para todos (D1 de la
propuesta 03). La copia va debajo de las capas de la app, así que se comparte
entre versiones de la imagen.

--check comprueba además:
- que el valor por defecto de VOICE_MODEL es una de las claves;
- la etapa «speech-model», la copia a la final y ENV VOICE_MODEL;
- que VOICE_MODEL_DIR es el mismo en el Dockerfile y en docker-compose.yml.

Solo biblioteca estándar (tomllib: Python 3.11 o posterior).
"""

import argparse
import re
import sys
import tomllib
from dataclasses import dataclass

from embeddings_dockerfile import (
    _LICENSE,
    _NAME,
    _REVISION,
    _SEGMENT,
    _SHA256,
    BASE_STAGE,
    COMPOSE,
    DOCKERFILE,
    ROOT,
    File,
    PinningError,
    _megabytes,
    _path,
    _positive,
    _split,
    _text,
)

PINNED = ROOT / "backend/src/kapataz/infrastructure/speech/pinned_models.toml"

MODELS_DIR = "/opt/kapataz/models/speech"
KEY_ARG = "VOICE_MODEL"
SELECTED_STAGE = "speech-model"
BEGIN = "# >>> modelos de Whisper"
END = "# <<< modelos de Whisper"

# El nombre es la clave de la etapa: en minúsculas, como exige Docker.
_KEY = re.compile(r"[a-z][a-z0-9._-]*")


@dataclass(frozen=True)
class Model:
    name: str
    directory: str
    repository: str
    revision: str
    license: str
    files: tuple[File, ...]


def load_models(text: str) -> list[Model]:
    """Los modelos del fijado, validados, en el orden del fichero."""
    data = tomllib.loads(text)
    if data.get("schema_version") != 1:
        msg = "speech/pinned_models.toml: se espera schema_version = 1"
        raise PinningError(msg)
    models: list[Model] = []
    names: set[str] = set()
    directories: set[str] = set()
    for entry in data.get("models", []):
        where = f"speech/pinned_models.toml, modelo {len(models) + 1}"
        name = _text(entry, "name", _KEY, where)
        directory = _text(entry, "directory", _SEGMENT, name)
        if name in names or directory in directories:
            msg = f"{name}: nombre o carpeta repetidos"
            raise PinningError(msg)
        names.add(name)
        directories.add(directory)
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
                directory=directory,
                repository=_text(entry, "repository", _NAME, name),
                revision=_text(entry, "revision", _REVISION, name),
                license=_text(entry, "license", _LICENSE, name),
                files=tuple(files),
            )
        )
    if not models:
        msg = "speech/pinned_models.toml no fija ningún modelo"
        raise PinningError(msg)
    return models


def render(models: list[Model]) -> str:
    """El bloque del Dockerfile, marcadores incluidos, terminado en salto de línea."""
    lines = [
        f"{BEGIN} (generado por deploy/speech_dockerfile.py",
        "# desde backend/src/kapataz/infrastructure/speech/pinned_models.toml;",
        "# no se edita a mano: python3 deploy/speech_dockerfile.py --write).",
        f"# {KEY_ARG} -> modelo (tamaño, licencia):",
    ]
    for model in models:
        size = sum(file.size for file in model.files)
        lines.append(
            f"#   {model.name} -> {model.repository} ({_megabytes(size)}, {model.license})"
        )
    for model in models:
        target = f"{MODELS_DIR}/{model.directory}"
        # Como en los embeddings: ADD --chmod daría 0644 a los directorios que
        # crea, y el usuario 10001 no podría entrar. Se crean antes, con 0755.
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
            f"FROM {BASE_STAGE} AS speech-{model.name}",
            f"RUN install -d -m 0755 {' '.join(directories)}",
        ]
        for file in model.files:
            url = f"https://huggingface.co/{model.repository}/resolve/{model.revision}/{file.path}"
            lines += [
                f"ADD --checksum=sha256:{file.sha256} --chmod=0644 \\",
                f"    {url} \\",
                f"    {target}/{file.path}",
            ]
    lines.append(END)
    return "\n".join(lines) + "\n"


def coherence(dockerfile: str, compose: str, models: list[Model]) -> list[str]:
    """Lo que debe coincidir fuera del bloque generado."""
    found: list[str] = []
    keys = {model.name for model in models}
    defaults = re.findall(rf"^ARG {KEY_ARG}=(\S+)\s*$", dockerfile, flags=re.MULTILINE)
    if len(defaults) != 1 or defaults[0] not in keys:
        found.append(
            f"Dockerfile: hace falta un único «ARG {KEY_ARG}=<clave>» global con una de: "
            + ", ".join(sorted(keys))
        )
    expected_lines = (
        rf"FROM speech-\$\{{{KEY_ARG}\}} AS {SELECTED_STAGE}",
        rf"COPY --from={SELECTED_STAGE} {re.escape(MODELS_DIR)} {re.escape(MODELS_DIR)}",
        rf"ENV VOICE_MODEL=\$\{{{KEY_ARG}\}}",
    )
    for line in expected_lines:
        if not re.search(rf"^{line}\s*$", dockerfile, flags=re.MULTILINE):
            found.append(f"Dockerfile: falta «{line.replace(chr(92), '')}»")
    if not re.search(
        rf"^(?:ENV)?\s+VOICE_MODEL_DIR={re.escape(MODELS_DIR)}(?:\s|$)",
        dockerfile,
        re.MULTILINE,
    ):
        found.append(f"Dockerfile: ENV VOICE_MODEL_DIR debe ser {MODELS_DIR}")
    if not re.search(rf"^\s+VOICE_MODEL_DIR: {re.escape(MODELS_DIR)}\s*$", compose, re.MULTILINE):
        found.append(f"docker-compose.yml: VOICE_MODEL_DIR debe ser {MODELS_DIR}")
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
        before, block, after = _split(dockerfile, BEGIN, END)
        expected = render(models)
        if args.write:
            dockerfile = before + expected + after
            with DOCKERFILE.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(dockerfile)
            block = expected
        problems = coherence(dockerfile, COMPOSE.read_text("utf-8"), models)
    except (OSError, PinningError, tomllib.TOMLDecodeError) as error:
        sys.stderr.write(f"speech_dockerfile: {error}\n")
        return 2
    if block != expected:
        problems.insert(
            0,
            "Dockerfile: el bloque de modelos de Whisper no coincide con "
            "speech/pinned_models.toml; ejecuta python3 deploy/speech_dockerfile.py --write",
        )
    for problem in problems:
        sys.stderr.write(f"speech_dockerfile: {problem}\n")
    if not problems:
        sys.stdout.write(
            f"speech_dockerfile: el Dockerfile coincide con el fijado ({len(models)} modelos)\n"
        )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
