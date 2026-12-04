"""EmbeddingPort: vectores de texto calculados en nuestro servidor (ADR-007).

Anthropic no ofrece embeddings y usar otro proveedor añadiría a alguien más
que trata datos (RNF-01): el modelo es abierto y corre en local, con ONNX en
CPU (``LocalEmbeddings``). En CI, ``FakeEmbeddings`` (ADR-008).

- **El modelo viaja con el vector.** Un vector solo se compara con otros del
  mismo modelo: cada fila de ``chunk_embeddings`` guarda ``EmbeddingModel.id``
  y la búsqueda filtra por el modelo en uso (LLM08; ADR-007, «Ajustes
  aprobados el 01/12/2026»). La dimensión se expone para comprobar cada
  vector antes de guardarlo.
- **Documentos y consultas por separado.** Algunos modelos tratan distinto un
  fragmento indexado y una consulta (prefijos o tareas). El adaptador decide;
  quien llama solo dice qué es cada texto.
- **Fallo sin datos.** ``EmbeddingError`` nunca lleva el texto de entrada: la
  api registra el fallo y sigue buscando solo por texto (ADR-007, ajuste 1).
"""

__all__ = [
    "EmbeddingError",
    "EmbeddingModel",
    "EmbeddingModelUnavailableError",
    "EmbeddingPort",
    "Vector",
]

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

type Vector = tuple[float, ...]

# Lo que cabe en la columna ``model`` de ``chunk_embeddings``: nombre del
# modelo y, tras «@», la revisión fijada. Sin espacios ni caracteres de control.
MAX_MODEL_ID_LENGTH: Final = 200
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/@:+-]*")


class EmbeddingError(Exception):
    """No se ha podido calcular un vector. El mensaje nunca lleva el texto de entrada."""


class EmbeddingModelUnavailableError(EmbeddingError):
    """El modelo no está o no es el fijado (huella distinta, LLM03): no se carga ni se descarga."""


@dataclass(frozen=True, slots=True)
class EmbeddingModel:
    """Identificador estable del modelo y dimensión de sus vectores.

    ``id`` es lo que se guarda con cada vector. En ``LocalEmbeddings`` incluye
    la revisión fijada del repositorio de origen: otra revisión es otro
    modelo, y sus vectores no se mezclan con los anteriores.
    """

    id: str
    dimension: int

    def __post_init__(self) -> None:
        if len(self.id) > MAX_MODEL_ID_LENGTH or _MODEL_ID.fullmatch(self.id) is None:
            msg = f"Identificador de modelo no válido (hasta {MAX_MODEL_ID_LENGTH} caracteres)."
            raise ValueError(msg)
        if self.dimension < 1:
            raise ValueError("La dimensión de un vector es positiva.")


class EmbeddingPort(Protocol):
    """Calcula vectores de texto con un modelo fijo, siempre el mismo para indexar y buscar."""

    @property
    def model(self) -> EmbeddingModel:
        """El modelo y su dimensión. No carga el modelo: se puede leer sin coste."""
        ...

    async def embed_documents(self, texts: Sequence[str]) -> tuple[Vector, ...]:
        """Un vector por texto, en el mismo orden, para indexar fragmentos.

        Lanza ``EmbeddingError`` si no se puede calcular alguno; nunca
        devuelve una lista parcial.
        """
        ...

    async def embed_query(self, text: str) -> Vector:
        """El vector de una consulta de búsqueda. Lanza ``EmbeddingError`` si falla."""
        ...
