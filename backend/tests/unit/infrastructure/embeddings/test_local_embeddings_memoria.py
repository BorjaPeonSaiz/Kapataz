"""LocalEmbeddings calcula los documentos texto a texto (ADR-007, S5-01; despliegue.md §12.5).

``embed_documents`` lanza un hilo por texto, no uno para toda la lista:

- **memoria acotada:** ONNX recibe un solo texto cada vez. En un lote, lo
  rellenaría hasta el más largo, y la atención crece con el cuadrado de esa
  longitud. El worker no se reinicia entre tareas: lo que el indexado se
  queda, lo arrastra a la importación siguiente (spaCy, OCR). ONNX se abre
  además **sin la arena de memoria** de onnxruntime (probado en
  ``tests/security/test_llm03_huella_modelos_embeddings.py``, con el resto de
  opciones de fastembed);
- **se puede cortar:** el tiempo máximo de la tarea del worker cancela la
  espera, no el hilo. Entre un texto y el siguiente la tarea se puede
  cancelar, y tras el corte solo termina el texto que estaba en curso;
- **todo o nada:** si un texto falla, no devuelve los vectores de los demás.

Con un motor simulado: no hace falta el modelo.
"""

import asyncio
import hashlib
import threading
from pathlib import Path

import pytest

from kapataz.application.ports.embeddings import EmbeddingError
from kapataz.infrastructure.embeddings import local_embeddings
from kapataz.infrastructure.embeddings.local_embeddings import LocalEmbeddings
from kapataz.infrastructure.embeddings.pinning import ModelRuntime, PinnedFile, PinnedModel

pytestmark = pytest.mark.req("RF-CO-04")

_WEIGHTS = b"pesos del modelo"
# Un documento como los del histórico: el fragmento del documento, largo, y
# las líneas, cortas. En un lote, todas se rellenarían hasta el largo.
_DOCUMENT = ["Factura. Reforma del cuadro eléctrico. " * 50, *(f"Línea {n}" for n in range(51))]


class _RecordingEngine:
    """Devuelve como vector el número de la llamada, para comprobar el orden.

    ``block_on`` para en esa llamada (desde 1) hasta que se suelta ``release``;
    ``fail_on`` falla en esa llamada.
    """

    def __init__(self, *, block_on: int | None = None, fail_on: int | None = None) -> None:
        self.batches: list[int] = []
        self.block_on = block_on
        self.fail_on = fail_on
        self.blocked = threading.Event()
        self.release = threading.Event()

    def passage_embed(self, texts):
        self.batches.append(len(texts))
        call = len(self.batches)
        if call == self.block_on:
            self.blocked.set()
            self.release.wait(timeout=10)
        if call == self.fail_on:
            raise RuntimeError("fallo del motor")
        return [[float(call), 1.0, 0.0] for _ in texts]

    def query_embed(self, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def _embeddings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, engine: _RecordingEngine):
    (tmp_path / "modelo").mkdir()
    (tmp_path / "modelo" / "model.onnx").write_bytes(_WEIGHTS)
    model = PinnedModel(
        name="org/modelo",
        dimension=3,
        license="MIT",
        runtime=ModelRuntime.ONNX,
        repository="org/modelo",
        revision="0" * 40,
        directory="modelo",
        files=(
            PinnedFile(
                path="model.onnx",
                size=len(_WEIGHTS),
                sha256=hashlib.sha256(_WEIGHTS).hexdigest(),
            ),
        ),
    )
    monkeypatch.setattr(local_embeddings, "_open", lambda _pinned, _directory: engine)
    return LocalEmbeddings(model, tmp_path)


def test_los_fragmentos_de_un_documento_se_vectorizan_de_uno_en_uno(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _RecordingEngine()
    embeddings = _embeddings(tmp_path, monkeypatch, engine)

    vectors = asyncio.run(embeddings.embed_documents(_DOCUMENT))

    assert engine.batches == [1] * len(_DOCUMENT)
    # Todos los vectores, en el orden de los textos.
    assert [vector[0] for vector in vectors] == [float(n) for n in range(1, len(_DOCUMENT) + 1)]
    assert asyncio.run(embeddings.embed_documents([])) == ()


@pytest.mark.req("RNF-08")
def test_agotado_el_tiempo_no_sigue_con_el_resto_del_documento(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # S5-01: el hilo del segundo texto no se puede parar, pero tras el corte
    # no empieza ninguno más.
    engine = _RecordingEngine(block_on=2)
    embeddings = _embeddings(tmp_path, monkeypatch, engine)

    async def run() -> None:
        try:
            async with asyncio.timeout(None) as deadline:
                calculating = asyncio.create_task(embeddings.embed_documents(_DOCUMENT))
                # El tiempo se agota con el segundo texto en marcha.
                await asyncio.to_thread(engine.blocked.wait, 10)
                deadline.reschedule(asyncio.get_running_loop().time())
                await calculating
        finally:
            engine.release.set()

    with pytest.raises(TimeoutError):
        asyncio.run(run())
    # asyncio.run espera a que acaben los hilos: el segundo ha terminado y no hay tercero.
    assert engine.batches == [1, 1]


def test_si_falla_un_texto_no_devuelve_los_demas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _RecordingEngine(fail_on=3)
    embeddings = _embeddings(tmp_path, monkeypatch, engine)

    with pytest.raises(EmbeddingError):
        asyncio.run(embeddings.embed_documents(_DOCUMENT))
    assert engine.batches == [1, 1, 1]
