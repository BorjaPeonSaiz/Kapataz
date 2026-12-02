"""La consulta de búsqueda y sus filtros se validan al construirse (RF-CO-04, ADR-007).

``buscar_trabajos_similares`` recibirá estos valores del modelo: una consulta
vacía, enorme o con un límite fuera de rango no llega a la base de datos ni al
modelo de embeddings. Los filtros solo admiten lo que tiene el histórico.
"""

from datetime import date

import pytest

from kapataz.application.ports.search import (
    DEFAULT_RESULTS,
    MAX_QUERY_LENGTH,
    MAX_RESULTS,
    SearchFilters,
    SearchQuery,
)
from kapataz.domain.documents.extraction import DocumentKind

pytestmark = pytest.mark.req("RF-CO-04")


def test_por_defecto_cinco_resultados_y_sin_filtros():
    query = SearchQuery(text="cuadro eléctrico")

    assert query.limit == DEFAULT_RESULTS == 5
    assert query.filters == SearchFilters()


@pytest.mark.parametrize("text", ["", "   ", "\n\t"])
def test_una_consulta_vacia_se_rechaza(text: str):
    with pytest.raises(ValueError, match="vacía"):
        SearchQuery(text=text)


@pytest.mark.owasp("LLM10")
def test_la_consulta_tiene_un_largo_maximo():
    SearchQuery(text="a" * MAX_QUERY_LENGTH)

    with pytest.raises(ValueError, match=str(MAX_QUERY_LENGTH)):
        SearchQuery(text="a" * (MAX_QUERY_LENGTH + 1))


@pytest.mark.owasp("LLM10")
@pytest.mark.parametrize("limit", [0, -1, MAX_RESULTS + 1])
def test_el_limite_de_resultados_esta_acotado(limit: int):
    SearchQuery(text="cuadro", limit=1)
    SearchQuery(text="cuadro", limit=MAX_RESULTS)

    with pytest.raises(ValueError, match="resultados"):
        SearchQuery(text="cuadro", limit=limit)


def test_el_historico_solo_tiene_facturas_y_presupuestos():
    SearchFilters(kind=DocumentKind.INVOICE)
    SearchFilters(kind=DocumentKind.QUOTE)

    with pytest.raises(ValueError, match="facturas y presupuestos"):
        SearchFilters(kind=DocumentKind.OTHER)


def test_las_fechas_no_pueden_ir_al_reves():
    day = date(2025, 3, 14)
    SearchFilters(issued_from=day, issued_to=day)
    SearchFilters(issued_from=day)
    SearchFilters(issued_to=day)

    with pytest.raises(ValueError, match="posterior"):
        SearchFilters(issued_from=date(2025, 3, 15), issued_to=day)
