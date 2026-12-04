"""LocalEmbeddings: embeddings con fastembed (ONNX en CPU) en nuestro servidor (ADR-007).

Es el único sitio que importa ``fastembed`` y lo que usa por debajo
(onnxruntime, huggingface_hub y tokenizers; import-linter). Reglas de carga
(ADR-007, «Ajustes aprobados el 01/12/2026»; LLM03):

- **Perezosa:** el modelo se carga en el primer cálculo, no al arrancar, también
  en el worker (en la primera tarea de indexado). ``load`` lo adelanta sin
  calcular nada: lo usan las pruebas de LLM03 y, a mano, la medida de memoria
  (``docs/operacion/despliegue.md`` §12.5).
- **Huella antes de cargar:** ``verify_model_files`` comprueba cada fichero
  contra ``pinned_models.toml``. Si falta uno o no coincide, no se carga.
- **Sin red:** fastembed recibe el directorio del modelo
  (``specific_model_path``) y ``local_files_only``, y el proceso corre con
  ``HF_HUB_OFFLINE=1``. Nunca se descarga nada en tiempo de ejecución, y la
  telemetría de onnxruntime y la de huggingface_hub van apagadas
  (``ORT_DISABLE_TELEMETRY=1`` y ``HF_HUB_DISABLE_TELEMETRY=1``).
- **Un hilo:** ONNX con 1 hilo (``threads=1``) y el tokenizador sin
  paralelismo, para no competir con el resto de la api. Los cálculos se
  hacen de uno en uno, fuera del bucle de eventos (``asyncio.to_thread``).
- **Un texto por hilo** (S5-01): ``embed_documents`` lanza un
  ``asyncio.to_thread`` por texto, no uno para toda la lista. El tiempo
  máximo de la tarea del worker (``asyncio.timeout``) cancela la espera, no
  el hilo, que no se puede parar: con todo el documento en un hilo, seguiría
  calculando el resto, con el modelo bloqueado, después de agotarse el
  tiempo. Así, entre un texto y el siguiente la tarea se puede cancelar, lo
  que sigue tras el corte es un solo texto y nunca se devuelve una lista a
  medias.
- **Fallo recordado:** si el modelo no carga, el error se guarda y se repite
  sin volver a intentarlo hasta reiniciar: comprobar otra vez la huella de
  cientos de MB en cada búsqueda la haría lenta sin arreglar nada. La
  búsqueda sigue solo por texto (``SearchMode.TEXT_ONLY``).
- **Memoria acotada** (``docs/operacion/despliegue.md`` §12.5): los
  fragmentos se vectorizan de uno en uno (el hilo por texto de arriba) y
  ONNX va sin su arena de memoria (``enable_cpu_mem_arena=False``). En un
  lote, ONNX rellena cada texto hasta el más largo y la atención crece con el cuadrado
  de esa longitud; con la arena, onnxruntime se queda después la memoria del
  lote más grande, y el worker, que no se reinicia entre tareas, la arrastra
  a la importación siguiente (spaCy, OCR). De uno en uno, el pico lo marca el
  fragmento más largo (el tokenizador lo corta en 512 tokens) y, sin la
  arena, esa memoria se devuelve al terminar. La consulta es un solo texto:
  ni el lote ni la arena le cambian la latencia (medido).
- **La consulta, en su propio hilo y con tiempo máximo** (S5-04):
  ``embed_query`` usa un ejecutor de un solo hilo, solo suyo, y espera como
  mucho ``query_timeout`` (1,5 s; más la primera vez, que carga el modelo).
  Si se agota, lanza ``EmbeddingTimeoutError`` y la búsqueda sigue solo por
  texto. El hilo no se puede parar: una consulta colgada ocupa ese hilo, no
  uno del ejecutor por defecto de ``asyncio``, y las siguientes esperan su
  turno con el mismo tiempo máximo.
- **Sin datos en logs:** ni los textos ni los mensajes de fastembed, que
  podrían citarlos; solo el modelo y el tipo de error.
"""

import asyncio
import math
import os
import threading
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Final

import structlog

from kapataz.application.ports.embeddings import (
    EmbeddingError,
    EmbeddingModel,
    EmbeddingModelUnavailableError,
    Vector,
)
from kapataz.infrastructure.embeddings.pinning import (
    ModelRuntime,
    PinnedModel,
    load_pinned_models,
    verify_model_files,
)

_log = structlog.get_logger(__name__)

# S5-04: lo que espera la búsqueda al vector de la consulta. La primera vez
# también carga el modelo (comprobar la huella y abrir ONNX lleva segundos).
QUERY_TIMEOUT_SECONDS: Final = 1.5
FIRST_QUERY_TIMEOUT_SECONDS: Final = 60.0


class EmbeddingTimeoutError(EmbeddingError):
    """El vector de la consulta no ha llegado a tiempo: la búsqueda sigue solo por texto."""


class LocalEmbeddings:
    """``EmbeddingPort`` con un modelo fijado, cargado desde ``models_dir/<directory>``."""

    def __init__(
        self,
        pinned: PinnedModel,
        models_dir: Path,
        *,
        query_timeout: float = QUERY_TIMEOUT_SECONDS,
        first_query_timeout: float = FIRST_QUERY_TIMEOUT_SECONDS,
    ) -> None:
        if query_timeout <= 0 or first_query_timeout <= 0:
            msg = "Los tiempos máximos de la consulta son positivos."
            raise ValueError(msg)
        self._pinned = pinned
        self._models_dir = models_dir
        self._engine: Any = None
        self._failure: EmbeddingModelUnavailableError | None = None
        self._lock = threading.Lock()
        self._query_timeout = query_timeout
        self._first_query_timeout = first_query_timeout
        # Un hilo solo para las consultas (S5-04); se crea al usarlo.
        self._query_executor: ThreadPoolExecutor | None = None
        self._executor_lock = threading.Lock()

    @classmethod
    def from_pinned(
        cls, name: str, models_dir: Path, *, query_timeout: float = QUERY_TIMEOUT_SECONDS
    ) -> "LocalEmbeddings":
        """El modelo ``name`` de ``pinned_models.toml``. ``ValueError`` si no está fijado."""
        pinned = load_pinned_models().get(name)
        if pinned is None:
            msg = f"El modelo de embeddings {name} no está en el fichero de fijado."
            raise ValueError(msg)
        return cls(pinned, models_dir, query_timeout=query_timeout)

    @property
    def model(self) -> EmbeddingModel:
        return self._pinned.embedding_model

    def load(self) -> None:
        """Comprueba la huella y carga el modelo, una sola vez.

        Lanza ``EmbeddingModelUnavailableError`` si falta, si no es el fijado o
        si fastembed no lo puede abrir; después, el mismo error sin reintentar.
        """
        with self._lock:
            self._load_locked()

    async def embed_documents(self, texts: Sequence[str]) -> tuple[Vector, ...]:
        # Un hilo por texto: puntos de cancelación y un solo texto en ONNX
        # cada vez, sin relleno hasta el más largo de un lote. Con jina y 1
        # CPU, el reindexado de la demo baja de unos 85 s a unos 25 s y el
        # pico del proceso, de 1.436 a 994 MiB (§12.5); los vectores salen
        # iguales.
        vectors: list[Vector] = []
        for text in texts:
            vectors.extend(await asyncio.to_thread(self._embed, [text], query=False))
        return tuple(vectors)

    async def embed_query(self, text: str) -> Vector:
        timeout = self._query_timeout if self._engine is not None else self._first_query_timeout
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(self._executor(), self._embed_one_query, text)
        try:
            return await asyncio.wait_for(future, timeout)
        except TimeoutError:
            # El hilo sigue hasta terminar; la búsqueda no lo espera.
            _log.warning("embeddings_consulta_sin_tiempo", modelo=self._pinned.name)
            msg = "El vector de la consulta no ha llegado a tiempo."
            raise EmbeddingTimeoutError(msg) from None

    def _executor(self) -> ThreadPoolExecutor:
        with self._executor_lock:
            if self._query_executor is None:
                self._query_executor = ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="embeddings-consulta"
                )
            return self._query_executor

    def _embed_one_query(self, text: str) -> Vector:
        (vector,) = self._embed([text], query=True)
        return vector

    def _load_locked(self) -> None:
        if self._engine is not None:
            return
        if self._failure is not None:
            raise self._failure
        try:
            directory = verify_model_files(self._pinned, self._models_dir)
            self._engine = _open(self._pinned, directory)
        except EmbeddingModelUnavailableError as error:
            self._fail(error, type(error).__name__)
            raise
        except Exception as error:  # noqa: BLE001 - cualquier fallo de fastembed u ONNX
            unavailable = EmbeddingModelUnavailableError(
                f"No se ha podido cargar el modelo de embeddings {self._pinned.name}."
            )
            self._fail(unavailable, type(error).__name__)
            raise unavailable from None

    def _fail(self, error: EmbeddingModelUnavailableError, reason: str) -> None:
        self._failure = error
        _log.error("embeddings_modelo_no_disponible", modelo=self._pinned.name, motivo=reason)

    def _embed(self, texts: list[str], *, query: bool) -> tuple[Vector, ...]:
        with self._lock:
            self._load_locked()
            try:
                raw: Iterable[Any] = (
                    self._engine.query_embed(texts) if query else self._engine.passage_embed(texts)
                )
                vectors = tuple(tuple(float(value) for value in vector) for vector in raw)
            except Exception as error:  # noqa: BLE001 - nunca el mensaje, que puede citar el texto
                _log.error(
                    "embeddings_calculo_fallido",
                    modelo=self._pinned.name,
                    motivo=type(error).__name__,
                )
                raise EmbeddingError("No se ha podido calcular el vector.") from None
        self._check(vectors, expected=len(texts))
        return vectors

    def _check(self, vectors: tuple[Vector, ...], *, expected: int) -> None:
        dimension = self._pinned.dimension
        if len(vectors) != expected or any(
            len(vector) != dimension or not all(math.isfinite(value) for value in vector)
            for vector in vectors
        ):
            _log.error("embeddings_vector_no_valido", modelo=self._pinned.name)
            raise EmbeddingError("El modelo ha devuelto un vector que no es del tamaño fijado.")


def _open(pinned: PinnedModel, directory: Path) -> Any:  # noqa: ANN401 - fastembed sin tipos completos
    # Antes de importar fastembed y huggingface_hub, que leen el entorno al cargarse.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    # onnxruntime 1.32 trae telemetría hacia Microsoft; apagada también fuera de Docker (RNF-01).
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    from fastembed import TextEmbedding  # noqa: PLC0415 - carga pesada, solo al usar el modelo

    options: dict[str, Any] = {
        "model_name": pinned.name,
        "cache_dir": str(directory),
        "specific_model_path": str(directory),
        "local_files_only": True,
    }
    if pinned.runtime is ModelRuntime.ONNX:
        # Los modelos estáticos no usan ONNX y avisan si se les pasa.
        options["threads"] = 1
        # Sin la arena, onnxruntime devuelve la memoria de cada cálculo en vez
        # de quedarse la del más grande (fastembed 0.9.1 la expone así).
        options["enable_cpu_mem_arena"] = False
    return TextEmbedding(**options)
