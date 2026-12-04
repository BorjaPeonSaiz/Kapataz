"""Los modelos de embeddings son los fijados, con su huella, y no se descargan (LLM03, ADR-007).

- ``pinned_models.toml`` fija los tres candidatos del Bloque 5 con revisión,
  ficheros, tamaño y SHA-256; un fijado incompleto o ambiguo no se acepta.
- ``LocalEmbeddings`` comprueba la huella **antes** de cargar: si falta un
  fichero o no coincide, no llega a abrir fastembed, no usa la red y no lo
  reintenta en cada búsqueda.
- Con el modelo en local (``models/embeddings/``, ignorado por git, o
  ``KAPATAZ_EMBEDDINGS_DIR``), se carga de verdad sin red. Sin él, se salta:
  CI no tiene los modelos ni red para bajarlos.
"""

import asyncio
import hashlib
import os
import re
import socket
from pathlib import Path

import pytest

from kapataz.application.ports.embeddings import EmbeddingError, EmbeddingModelUnavailableError
from kapataz.infrastructure.embeddings import local_embeddings
from kapataz.infrastructure.embeddings.local_embeddings import LocalEmbeddings
from kapataz.infrastructure.embeddings.pinning import (
    ModelRuntime,
    PinnedFile,
    PinnedModel,
    load_pinned_models,
    verify_model_files,
)
from tests.pdf_support import REPO_ROOT

# LLM03 y el requisito al que sirven los embeddings: la búsqueda de trabajos
# parecidos (RF-CO-04), como el OCR de Tesseract cita RF-IN-03.
pytestmark = [pytest.mark.owasp("LLM03"), pytest.mark.req("RF-CO-04")]

CANDIDATES = {
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": 384,
    "jinaai/jina-embeddings-v2-base-es": 768,
    "minishlab/potion-multilingual-128M": 256,
}
MODELS_DIR = Path(os.environ.get("KAPATAZ_EMBEDDINGS_DIR") or REPO_ROOT / "models" / "embeddings")
GITIGNORE = REPO_ROOT / ".gitignore"

_VALID = """
schema_version = 1

[[models]]
name = "org/modelo"
dimension = 4
license = "MIT"
runtime = "onnx"
repository = "org/modelo-onnx"
revision = "0123456789abcdef0123456789abcdef01234567"
directory = "modelo"

[[models.files]]
path = "onnx/model.onnx"
size = 10
sha256 = "{sha}"
""".replace("{sha}", "a" * 64)


# ------------------------------------------------------------ fichero de fijado


def test_el_fichero_de_fijado_tiene_los_tres_candidatos_con_huella() -> None:
    models = load_pinned_models()

    assert {name: model.dimension for name, model in models.items()} == CANDIDATES
    for model in models.values():
        assert re.fullmatch(r"[0-9a-f]{40}", model.revision), "La revisión es un commit."
        assert model.license in {"Apache-2.0", "MIT"}
        assert model.embedding_model.id == f"{model.name}@{model.revision}"
        assert model.files
        for file in model.files:
            assert re.fullmatch(r"[0-9a-f]{64}", file.sha256)
            assert file.size > 0
            assert model.url(file) == (
                f"https://huggingface.co/{model.repository}/resolve/{model.revision}/{file.path}"
            )
        weights = {"onnx": (".onnx",), "static": (".safetensors",)}[model.runtime.value]
        assert any(file.path.endswith(weights) for file in model.files)
        assert any(file.path == "tokenizer.json" for file in model.files)


def test_los_modelos_descargados_no_entran_en_git() -> None:
    assert "/models/" in GITIGNORE.read_text("utf-8").splitlines()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda text: text.replace("schema_version = 1", "schema_version = 2"), "schema"),
        (
            lambda text: text.replace('"0123456789abcdef0123456789abcdef01234567"', '"main"'),
            "revision",
        ),
        (lambda text: text.replace('"onnx/model.onnx"', '"../fuera.onnx"'), "ruta"),
        (lambda text: text.replace('"onnx/model.onnx"', '"/etc/model.onnx"'), "ruta"),
        (lambda text: text.replace("a" * 64, "a" * 63), "sha256"),
        (lambda text: text.replace("size = 10", "size = 0"), "tamaño"),
        (lambda text: text.replace('runtime = "onnx"', 'runtime = "pytorch"'), "pytorch"),
        (lambda text: text + text.split("schema_version = 1", 1)[1], "repetido"),
        (lambda text: text.split("[[models.files]]", 1)[0], "ningún fichero"),
    ],
)
def test_un_fijado_incompleto_o_ambiguo_se_rechaza(change, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_pinned_models(change(_VALID))


# ------------------------------------------------------------ huella antes de cargar


def _model_in(directory: Path, content: bytes = b"pesos del modelo") -> PinnedModel:
    """Un modelo fijado de prueba con un solo fichero, ya escrito en ``directory``."""
    (directory / "modelo").mkdir(parents=True, exist_ok=True)
    (directory / "modelo" / "model.onnx").write_bytes(content)
    return PinnedModel(
        name="org/modelo",
        dimension=3,
        license="MIT",
        runtime=ModelRuntime.ONNX,
        repository="org/modelo",
        revision="0" * 40,
        directory="modelo",
        files=(
            PinnedFile(
                path="model.onnx", size=len(content), sha256=hashlib.sha256(content).hexdigest()
            ),
        ),
    )


def test_con_la_huella_correcta_devuelve_el_directorio(tmp_path: Path) -> None:
    model = _model_in(tmp_path)

    assert verify_model_files(model, tmp_path) == tmp_path / "modelo"


def test_falta_un_fichero(tmp_path: Path) -> None:
    model = _model_in(tmp_path)
    (tmp_path / "modelo" / "model.onnx").unlink()

    with pytest.raises(EmbeddingModelUnavailableError, match=r"Falta model\.onnx.*no se descargan"):
        verify_model_files(model, tmp_path)


@pytest.mark.parametrize("tampered", [b"pesos del modelX", b"pesos del modelo y algo mas"])
def test_la_huella_no_coincide(tmp_path: Path, tampered: bytes) -> None:
    model = _model_in(tmp_path)
    (tmp_path / "modelo" / "model.onnx").write_bytes(tampered)

    with pytest.raises(EmbeddingModelUnavailableError, match="no es el fijado"):
        verify_model_files(model, tmp_path)


def _forbid_opening(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    opened: list[str] = []

    def fail(*_args, **_kwargs):
        opened.append("fastembed")
        raise AssertionError("No debe abrir fastembed sin comprobar la huella.")

    monkeypatch.setattr(local_embeddings, "_open", fail)
    return opened


def test_local_embeddings_sin_modelo_no_carga_ni_descarga(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = _forbid_opening(monkeypatch)
    embeddings = LocalEmbeddings.from_pinned(next(iter(CANDIDATES)), tmp_path)

    with pytest.raises(EmbeddingModelUnavailableError, match="Falta"):
        asyncio.run(embeddings.embed_query("baño completo"))
    assert opened == []
    assert not any(tmp_path.iterdir()), "No ha creado ni descargado nada."
    # El modelo y su dimensión se leen sin cargarlo.
    assert embeddings.model.dimension == CANDIDATES[next(iter(CANDIDATES))]


def test_local_embeddings_con_huella_distinta_no_carga(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = _forbid_opening(monkeypatch)
    model = _model_in(tmp_path)
    (tmp_path / "modelo" / "model.onnx").write_bytes(b"pesos cambiados")

    with pytest.raises(EmbeddingModelUnavailableError, match="no es el fijado"):
        LocalEmbeddings(model, tmp_path).load()
    assert opened == []


def test_el_fallo_se_recuerda_sin_volver_a_comprobar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real_verify = verify_model_files

    def counting(model, models_dir):
        calls.append(model.name)
        return real_verify(model, models_dir)

    monkeypatch.setattr(local_embeddings, "verify_model_files", counting)
    embeddings = LocalEmbeddings(_model_in(tmp_path, b"x"), tmp_path / "otro")

    for _ in range(3):
        with pytest.raises(EmbeddingModelUnavailableError):
            asyncio.run(embeddings.embed_query("baño"))
    assert calls == ["org/modelo"]


# ------------------------------------------------------------ cálculo con un motor simulado


class _Engine:
    def __init__(self, vector, *, fail: bool = False) -> None:
        self.vector = vector
        self.fail = fail
        self.calls: list[tuple[str, int]] = []

    def query_embed(self, texts):
        return self._run("query", texts)

    def passage_embed(self, texts):
        return self._run("passage", texts)

    def _run(self, kind: str, texts):
        self.calls.append((kind, len(texts)))
        if self.fail:
            raise RuntimeError("fallo que cita el texto: Construcciones Ruiz")
        return [list(self.vector) for _ in texts]


def _with_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, engine: _Engine):
    monkeypatch.setattr(local_embeddings, "_open", lambda _pinned, _directory: engine)
    return LocalEmbeddings(_model_in(tmp_path), tmp_path)


def test_consulta_y_documentos_por_su_camino(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _Engine((0.6, 0.8, 0.0))
    embeddings = _with_engine(tmp_path, monkeypatch, engine)

    assert asyncio.run(embeddings.embed_query("baño")) == (0.6, 0.8, 0.0)
    assert asyncio.run(embeddings.embed_documents(["a", "b"])) == ((0.6, 0.8, 0.0),) * 2
    assert asyncio.run(embeddings.embed_documents([])) == ()
    # Los documentos, de uno en uno (test_local_embeddings_memoria.py).
    assert engine.calls == [("query", 1), ("passage", 1), ("passage", 1)]


@pytest.mark.parametrize("vector", [(1.0, 0.0), (float("nan"), 0.0, 0.0)])
def test_un_vector_que_no_es_del_tamano_fijado_es_un_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, vector
) -> None:
    embeddings = _with_engine(tmp_path, monkeypatch, _Engine(vector))

    with pytest.raises(EmbeddingError, match="tamaño fijado"):
        asyncio.run(embeddings.embed_query("baño"))


@pytest.mark.owasp("LLM08")
def test_un_fallo_del_motor_no_lleva_el_texto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, captured_logs
) -> None:
    embeddings = _with_engine(tmp_path, monkeypatch, _Engine((1.0, 0.0, 0.0), fail=True))

    with pytest.raises(EmbeddingError) as raised:
        asyncio.run(embeddings.embed_query("Construcciones Ruiz"))
    assert "Ruiz" not in str(raised.value)
    assert raised.value.__cause__ is None
    # Ni en el log del fallo, que lleva solo el modelo y el tipo de error.
    logged = captured_logs.getvalue()
    assert "embeddings_calculo_fallido" in logged
    assert "Ruiz" not in logged


def test_un_fallo_al_abrir_el_modelo_se_traduce_y_se_recuerda(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[int] = []

    def broken(_pinned, _directory):
        opened.append(1)
        raise RuntimeError("onnx roto")

    monkeypatch.setattr(local_embeddings, "_open", broken)
    embeddings = LocalEmbeddings(_model_in(tmp_path), tmp_path)

    for _ in range(2):
        with pytest.raises(EmbeddingModelUnavailableError, match="No se ha podido cargar"):
            embeddings.load()
    assert opened == [1]


def test_fastembed_se_abre_sin_red_con_un_hilo_y_el_directorio_fijado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fastembed  # noqa: PLC0415 - solo para sustituir la clase en esta prueba

    received: list[dict[str, object]] = []
    monkeypatch.setattr(fastembed, "TextEmbedding", lambda **options: received.append(options))
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setenv("HF_HUB_DISABLE_TELEMETRY", "0")
    monkeypatch.setenv("TOKENIZERS_PARALLELISM", "true")
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    onnx = _model_in(tmp_path)
    static = PinnedModel(
        name="org/estatico",
        dimension=3,
        license="MIT",
        runtime=ModelRuntime.STATIC,
        repository="org/estatico",
        revision="0" * 40,
        directory="estatico",
        files=onnx.files,
    )

    local_embeddings._open(onnx, tmp_path / "modelo")
    local_embeddings._open(static, tmp_path / "estatico")

    assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
    assert os.environ["TOKENIZERS_PARALLELISM"] == "false"
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"
    assert received[0] == {
        "model_name": "org/modelo",
        "cache_dir": str(tmp_path / "modelo"),
        "specific_model_path": str(tmp_path / "modelo"),
        "local_files_only": True,
        "threads": 1,
        "enable_cpu_mem_arena": False,
    }
    # Un modelo estático no usa ONNX: sin «threads» ni la arena, que fastembed
    # rechaza con un aviso.
    assert "threads" not in received[1]
    assert "enable_cpu_mem_arena" not in received[1]
    assert received[1]["specific_model_path"] == str(tmp_path / "estatico")


# ------------------------------------------------------------ modelo real, si está en local


def _model_present(name: str) -> bool:
    model = load_pinned_models()[name]
    return all((MODELS_DIR / model.directory / file.path).is_file() for file in model.files)


@pytest.mark.slow
@pytest.mark.parametrize(
    "name",
    [
        pytest.param(
            name,
            marks=pytest.mark.skipif(
                not _model_present(name),
                reason=(
                    f"{name} no está en local ({MODELS_DIR}); CI no lo tiene ni lo descarga. "
                    "Se copia desde la revisión de pinned_models.toml."
                ),
            ),
        )
        for name in CANDIDATES
    ],
)
def test_modelo_real_cargado_sin_red(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*_args, **_kwargs):
        raise AssertionError("El modelo de embeddings ha intentado usar la red.")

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
    embeddings = LocalEmbeddings.from_pinned(name, MODELS_DIR)

    query = asyncio.run(embeddings.embed_query("reforma de baño completo"))
    documents = asyncio.run(
        embeddings.embed_documents(["Reforma integral de baño", "Cuadro eléctrico comunidad"])
    )

    assert len(query) == CANDIDATES[name]
    assert all(len(vector) == CANDIDATES[name] for vector in documents)
    assert asyncio.run(embeddings.embed_query("reforma de baño completo")) == query
