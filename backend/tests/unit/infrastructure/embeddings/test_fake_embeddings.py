"""FakeEmbeddings: vectores deterministas y vectores fijados por la prueba (ADR-007, ADR-008)."""

import asyncio
import math

import pytest

from kapataz.application.ports.embeddings import (
    EmbeddingModel,
    EmbeddingModelUnavailableError,
    EmbeddingPort,
)
from kapataz.infrastructure.embeddings.fake_embeddings import (
    DEFAULT_DIMENSION,
    FAKE_MODEL_ID,
    FakeEmbeddings,
    hashed_vector,
)

pytestmark = pytest.mark.infra("doble determinista de EmbeddingPort para CI (ADR-008)")


def _cosine(a, b) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_cumple_el_puerto_y_expone_modelo_y_dimension() -> None:
    fake: EmbeddingPort = FakeEmbeddings(dimension=8)

    assert fake.model == EmbeddingModel(id=FAKE_MODEL_ID, dimension=8)


def test_vectores_deterministas_de_norma_1() -> None:
    fake = FakeEmbeddings()

    vectors = asyncio.run(fake.embed_documents(["Cuadro eléctrico", "Cuadro eléctrico"]))
    query = asyncio.run(fake.embed_query("Cuadro eléctrico"))

    assert vectors[0] == vectors[1] == query
    assert len(query) == DEFAULT_DIMENSION
    assert math.isclose(math.sqrt(_cosine(query, query)), 1.0)
    # El mismo vector en otro proceso: no depende de hash(), que cambia.
    assert hashed_vector("Cuadro eléctrico", DEFAULT_DIMENSION) == query


def test_sin_distinguir_mayusculas_ni_tildes_y_con_palabras_en_comun_mas_cerca() -> None:
    fake = FakeEmbeddings(dimension=64)

    base = fake.vector_for("Reforma de baño completo")

    assert fake.vector_for("REFORMA DE BANO COMPLETO") == base
    near = _cosine(base, fake.vector_for("baño completo"))
    far = _cosine(base, fake.vector_for("cuadro eléctrico comunidad"))
    assert near > far


def test_texto_sin_palabras_no_da_el_vector_nulo() -> None:
    vector = FakeEmbeddings(dimension=4).vector_for("¡¿ … ?!")

    assert vector == (1.0, 0.0, 0.0, 0.0)


def test_vectores_fijados_por_la_prueba() -> None:
    fake = FakeEmbeddings(
        dimension=3, fixed={"baño completo": (1, 0, 0), "reforma de aseo": (0.9, 0.1, 0)}
    )

    assert asyncio.run(fake.embed_query("baño completo")) == (1.0, 0.0, 0.0)
    documents = asyncio.run(fake.embed_documents(["reforma de aseo", "otro texto"]))
    assert documents[0] == (0.9, 0.1, 0.0)
    assert documents[1] == hashed_vector("otro texto", 3)
    assert fake.queries == ["baño completo"]
    assert fake.documents == ["reforma de aseo", "otro texto"]


@pytest.mark.parametrize(
    ("vector", "message"),
    [
        ((1.0, 0.0), "componentes"),
        ((math.nan, 0.0, 0.0), "finitas"),
        ((0.0, 0.0, 0.0), "nulo"),
    ],
)
def test_un_vector_fijado_no_valido_se_rechaza(vector, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        FakeEmbeddings(dimension=3, fixed={"texto": vector})


def test_modelo_no_disponible() -> None:
    fake = FakeEmbeddings(available=False)

    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(fake.embed_query("baño"))
    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(fake.embed_documents(["baño"]))
    assert fake.queries == []
    # La dimensión y el modelo se leen igual: no hace falta cargarlo.
    assert fake.model.dimension == DEFAULT_DIMENSION


@pytest.mark.parametrize(
    "model_id", ["", " modelo", "modelo con espacios", "a" * 201, "modelo\n@1"]
)
def test_identificador_de_modelo_no_valido(model_id: str) -> None:
    with pytest.raises(ValueError, match="Identificador"):
        EmbeddingModel(id=model_id, dimension=4)


def test_dimension_no_valida() -> None:
    with pytest.raises(ValueError, match="dimensión"):
        EmbeddingModel(id="modelo@1", dimension=0)
