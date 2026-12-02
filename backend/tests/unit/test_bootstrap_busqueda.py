"""Composición de la búsqueda (ADR-007): ajustes del modelo y carga perezosa.

``EMBEDDINGS_MODEL`` es un modelo de ``pinned_models.toml`` o nada (solo
texto); ``EMBEDDINGS_MODEL_DIR``, una ruta absoluta. Montar la api no carga el
modelo: lo carga la primera búsqueda.
"""

import asyncio
from pathlib import Path

import pytest
from pydantic import ValidationError

from kapataz import bootstrap
from kapataz.infrastructure.embeddings import local_embeddings
from kapataz.infrastructure.embeddings.local_embeddings import LocalEmbeddings
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch
from tests.support import make_settings

pytestmark = pytest.mark.req("RF-CO-04")

MINILM = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


def test_sin_modelo_no_hay_embeddings():
    settings = make_settings()

    assert settings.embeddings_model is None
    assert settings.embeddings_model_dir == Path("/opt/kapataz/models/embeddings")
    assert bootstrap.build_embeddings(settings) is None


def test_con_modelo_fijado_local_embeddings_sin_cargarlo(tmp_path, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(local_embeddings, "_open", lambda *_: opened.append("fastembed"))
    settings = make_settings(embeddings_model=MINILM, embeddings_model_dir=str(tmp_path))

    embeddings = bootstrap.build_embeddings(settings)

    assert isinstance(embeddings, LocalEmbeddings)
    assert embeddings.model.id.startswith(f"{MINILM}@")
    assert embeddings.model.dimension == 384
    assert opened == []


@pytest.mark.owasp("LLM03")
def test_un_modelo_que_no_esta_fijado_no_arranca():
    with pytest.raises(ValidationError, match="pinned_models"):
        make_settings(embeddings_model="org/modelo-cualquiera")


def test_la_carpeta_de_modelos_es_absoluta():
    with pytest.raises(ValidationError, match="EMBEDDINGS_MODEL_DIR"):
        make_settings(embeddings_model_dir="modelos")


def test_la_api_monta_la_busqueda_sin_cargar_el_modelo(tmp_path, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(local_embeddings, "_open", lambda *_: opened.append("fastembed"))
    settings = make_settings(embeddings_model=MINILM, embeddings_model_dir=str(tmp_path))

    container = bootstrap.build_container(settings)
    try:
        assert isinstance(container.search, HybridPostgresSearch)
        assert opened == []
    finally:
        asyncio.run(container.aclose())
