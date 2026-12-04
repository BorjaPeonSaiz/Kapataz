"""FakeEmbeddings: vectores deterministas para CI y pruebas (ADR-007, ADR-008).

Dos formas de dar un vector:

- **Fijado por la prueba** (``fixed``): el texto exacto se convierte en el
  vector que se le da. Es lo que pide ``test_busqueda_hibrida.py`` (ADR-007):
  colocar a mano un documento cerca de la consulta y otro lejos.
- **Derivado del texto**, para todo lo demás: una bolsa de palabras con
  *feature hashing* (SHA-256, no ``hash()``, que cambia entre procesos),
  normalizada. Dos textos con palabras en común quedan cerca, sin modelo ni
  red, y el mismo texto da el mismo vector en cualquier máquina.

``available=False`` simula un modelo que no carga, para probar que la
búsqueda sigue solo por texto (ADR-007, ajuste 1).
"""

import hashlib
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Final

from kapataz.application.ports.embeddings import (
    EmbeddingModel,
    EmbeddingModelUnavailableError,
    Vector,
)

FAKE_MODEL_ID: Final = "fake-embeddings@1"
DEFAULT_DIMENSION: Final = 16
_WORD = re.compile(r"\w+")


class FakeEmbeddings:
    """Gemelo determinista de ``LocalEmbeddings``.

    ``documents`` y ``queries`` guardan los textos recibidos, para comprobar
    qué se vectoriza; nunca se registran.
    """

    def __init__(
        self,
        *,
        dimension: int = DEFAULT_DIMENSION,
        fixed: Mapping[str, Sequence[float]] | None = None,
        model_id: str = FAKE_MODEL_ID,
        available: bool = True,
    ) -> None:
        self._model = EmbeddingModel(id=model_id, dimension=dimension)
        self._fixed: dict[str, Vector] = {}
        for text, vector in (fixed or {}).items():
            if len(vector) != dimension:
                msg = f"Un vector fijado tiene {len(vector)} componentes y no {dimension}."
                raise ValueError(msg)
            if not all(math.isfinite(value) for value in vector):
                raise ValueError("Un vector fijado solo tiene componentes finitas.")
            if not any(vector):
                # El vector nulo no tiene distancia coseno: pgvector daría NaN.
                raise ValueError("Un vector fijado no puede ser nulo.")
            self._fixed[text] = tuple(float(value) for value in vector)
        self.available = available
        self.documents: list[str] = []
        self.queries: list[str] = []

    @property
    def model(self) -> EmbeddingModel:
        return self._model

    async def embed_documents(self, texts: Sequence[str]) -> tuple[Vector, ...]:
        self._check_available()
        self.documents.extend(texts)
        return tuple(self.vector_for(text) for text in texts)

    async def embed_query(self, text: str) -> Vector:
        self._check_available()
        self.queries.append(text)
        return self.vector_for(text)

    def vector_for(self, text: str) -> Vector:
        """El vector de ``text``: el fijado si lo hay; si no, el derivado de sus palabras."""
        fixed = self._fixed.get(text)
        if fixed is not None:
            return fixed
        return hashed_vector(text, self._model.dimension)

    def _check_available(self) -> None:
        if not self.available:
            raise EmbeddingModelUnavailableError("El modelo de embeddings de prueba no está.")


def hashed_vector(text: str, dimension: int) -> Vector:
    """Bolsa de palabras con *feature hashing* y norma 1, sin distinguir mayúsculas ni tildes.

    Un texto sin palabras da el primer vector de la base: nunca el vector
    nulo, que no tiene distancia coseno.
    """
    values = [0.0] * dimension
    for word in _WORD.findall(_folded(text)):
        digest = hashlib.sha256(word.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % dimension
        values[index] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(value * value for value in values))
    if norm == 0:
        return (1.0,) + (0.0,) * (dimension - 1)
    return tuple(value / norm for value in values)


def _folded(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))
