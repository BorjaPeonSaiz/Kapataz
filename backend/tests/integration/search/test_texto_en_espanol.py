"""Búsqueda de texto en español sin tildes de por medio (RF-CO-04, ADR-007, migración 0015).

``kapataz_es`` es ``spanish`` con ``unaccent`` delante de ``spanish_stem``: lo
que el autónomo escribe deprisa, sin tildes ni eñes, encuentra lo que el PDF
trae bien escrito, y las variantes de una palabra (plural, género, derivadas)
caen en la misma raíz. La columna generada ``chunks.search_vector`` usa esa
configuración y no obliga a marcar ``unaccent`` como ``IMMUTABLE``.
"""

import pytest

from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.search_support import add_chunk

pytestmark = pytest.mark.req("RF-CO-04")

_MATCHES = (
    "SELECT to_tsvector('public.kapataz_es', CAST(:document AS text)) "
    "@@ plainto_tsquery('public.kapataz_es', CAST(:query AS text))"
)


@pytest.mark.parametrize(
    ("document", "query"),
    [
        pytest.param("Reforma del baño", "reforma bano", id="sin-enye"),
        pytest.param("Reforma del baño", "REFORMA BAÑO", id="mayusculas"),
        pytest.param("Reforma de baños", "reformas del baño", id="plural"),
        pytest.param("Instalación eléctrica", "instalacion electrica", id="sin-tildes"),
        pytest.param("Alicatado de cocina", "alicatados cocinas", id="variantes"),
        pytest.param("Sustitución de tuberías", "tuberia", id="tilde-y-plural"),
        pytest.param(
            "Cuadro eléctrico de la comunidad", "cuadros electricos comunidades", id="raices"
        ),
        pytest.param(
            "Cambio de magnetotérmico y diferencial",
            "magnetotermicos diferenciales",
            id="terminos-del-oficio",
        ),
        pytest.param("Pingüino de obra", "pinguino", id="dieresis"),
    ],
)
def test_coinciden_con_y_sin_tilde_y_con_otra_forma_de_la_palabra(database, document, query):
    rows = run_sql(database, APP_ROLE, _MATCHES, {"document": document, "query": query})
    assert rows == [(True,)]


@pytest.mark.parametrize(
    ("document", "query"),
    [
        pytest.param("Reforma del baño", "cocina", id="otra-palabra"),
        pytest.param("Reforma del baño", "reforma cocina", id="falta-una"),
    ],
)
def test_no_coinciden_palabras_distintas(database, document, query):
    rows = run_sql(database, APP_ROLE, _MATCHES, {"document": document, "query": query})
    assert rows == [(False,)]


def test_la_columna_generada_usa_kapataz_es_y_encuentra_el_fragmento(database, approve):
    _, historical = approve()
    chunk_id = add_chunk(database, historical, "Reforma integral del baño con plato de ducha")

    rows = run_sql(
        database,
        APP_ROLE,
        "SELECT id, search_vector = to_tsvector('public.kapataz_es', content) FROM chunks "
        "WHERE search_vector @@ plainto_tsquery('public.kapataz_es', 'bano ducha')",
        tenant_id=historical.tenant_id,
    )

    assert rows == [(chunk_id, True)]


def test_unaccent_sigue_sin_ser_immutable_y_el_indice_es_gin(database):
    # unaccent entra como diccionario de la configuración, no como función en la
    # expresión: la función conserva su volatilidad de la extensión (STABLE).
    [(volatility, index_definition)] = run_sql(
        database,
        OWNER_ROLE,
        "SELECT (SELECT provolatile::text FROM pg_proc "
        "        WHERE oid = 'public.unaccent(text)'::regprocedure), "
        "(SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_chunks_search_vector')",
    )
    assert volatility == "s"
    assert "USING gin (search_vector)" in index_definition
