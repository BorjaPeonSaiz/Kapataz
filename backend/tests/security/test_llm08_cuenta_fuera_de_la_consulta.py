"""La cuenta de una búsqueda no viaja en la consulta, y la consulta no entra en el SQL (LLM08).

``buscar_trabajos_similares`` recibirá su consulta del modelo (RF-CO-04): lo
que llegue en ella no puede elegir la cuenta (RN-10) ni cambiar la sentencia
SQL. Prueba estructural, sin base de datos:

- ``SearchQuery`` y ``SearchFilters`` no tienen ningún campo de cuenta: la
  cuenta entra por ``SearchPort.search(tenant_id, …)``, que la toma de la
  sesión o de la tarea;
- los filtros solo añaden condiciones fijas, con los valores como parámetros,
  sea cual sea su valor.

Que las tablas no crucen cuentas y que una consulta hostil no altere nada lo
prueban contra PostgreSQL ``tests/integration/search/test_aislamiento_busqueda.py``
y ``tests/integration/search/test_llm08_busqueda.py``.
"""

import dataclasses
import inspect
from collections.abc import Callable
from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.application.ports.search import SearchFilters, SearchPort, SearchQuery
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.infrastructure.search import hybrid_postgres_search
from kapataz.infrastructure.search.hybrid_postgres_search import HybridPostgresSearch

pytestmark = [pytest.mark.req("RN-10"), pytest.mark.owasp("LLM08")]

_ACCOUNT_WORDS = ("tenant", "account", "cuenta")
# La condición que añade cada filtro.
_CLAUSES = {
    "customer_id": "AND c.customer_id = :customer_id",
    "kind": "AND c.document_kind = :document_kind",
    "issued_from": "AND c.issue_date >= :issued_from",
    "issued_to": "AND c.issue_date <= :issued_to",
}


@pytest.mark.parametrize("model", [SearchQuery, SearchFilters])
def test_la_consulta_no_lleva_cuenta(model: type):
    names = [field.name for field in dataclasses.fields(model)]

    assert [name for name in names if any(word in name for word in _ACCOUNT_WORDS)] == []


@pytest.mark.parametrize("search", [SearchPort.search, HybridPostgresSearch.search])
def test_la_cuenta_entra_aparte_de_la_consulta(search: Callable[..., object]):
    parameters = list(inspect.signature(search).parameters)

    assert parameters == ["self", "tenant_id", "query"]


_DATES = st.dates(min_value=date(1900, 1, 1), max_value=date(2200, 12, 31))


def _ordered(pair: tuple[date | None, date | None]) -> tuple[date | None, date | None]:
    first, last = pair
    if first is None or last is None or first <= last:
        return pair
    return last, first


@pytest.mark.owasp("A05")
@given(
    customer=st.one_of(st.none(), st.uuids().map(CustomerId)),
    kind=st.one_of(st.none(), st.sampled_from([DocumentKind.INVOICE, DocumentKind.QUOTE])),
    dates=st.tuples(st.one_of(st.none(), _DATES), st.one_of(st.none(), _DATES)).map(_ordered),
)
def test_los_filtros_solo_anaden_condiciones_fijas(customer, kind, dates):
    filters = SearchFilters(
        customer_id=customer, kind=kind, issued_from=dates[0], issued_to=dates[1]
    )

    clauses, params = hybrid_postgres_search._filters(filters)

    expected = [clause for name, clause in _CLAUSES.items() if getattr(filters, name) is not None]
    # Solo las condiciones fijas de los filtros que llevan valor, y nada más.
    assert clauses == " ".join(expected)
    # Cada valor va solo como parámetro, nunca escrito en el SQL.
    assert len(params) == len(expected)
    for value in params.values():
        assert str(value) not in clauses
