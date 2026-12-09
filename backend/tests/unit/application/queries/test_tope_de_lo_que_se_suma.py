"""Tope de lo que suman ``total_facturado`` y ``ranking_clientes`` (S6-14, RF-CO-04, RN-02).

Una suma con una parte de los documentos sería una cifra falsa: por encima
del tope no se trunca, se rechaza con ``TooManyDocumentsError`` y el modelo
pide acotar el periodo o el cliente.
"""

import asyncio
from datetime import date
from uuid import uuid4

import pytest

from kapataz.application.ports.billing_queries import DateRange
from kapataz.application.use_cases.queries.common import (
    MAX_SUMMED_DOCUMENTS,
    TooManyDocumentsError,
)
from kapataz.application.use_cases.queries.rank_customers import RankCustomers
from kapataz.application.use_cases.queries.total_invoiced import TotalInvoiced
from kapataz.domain.customers.model import CustomerId
from tests.unit.application.queries.support import clock, invoiced, money, setup

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.req("RN-02"), pytest.mark.owasp("LLM10")]

_DECADES = DateRange(date(2000, 1, 1), date(2026, 12, 31))


def test_el_total_con_el_tope_justo_suma_todos_los_documentos():
    factory, tenant = setup()
    customer = CustomerId(uuid4())
    factory.billing_queries.invoiced = tuple(
        invoiced(customer, "1.00") for _ in range(MAX_SUMMED_DOCUMENTS)
    )

    result = asyncio.run(TotalInvoiced(factory, clock()).execute(tenant, period=_DECADES))

    assert result.amounts.total.document_count == MAX_SUMMED_DOCUMENTS
    assert result.amounts.total.base == money(f"{MAX_SUMMED_DOCUMENTS}.00")


def test_el_total_por_encima_del_tope_se_rechaza_en_vez_de_sumar_una_parte():
    factory, tenant = setup()
    customer = CustomerId(uuid4())
    factory.billing_queries.invoiced = tuple(
        invoiced(customer, "1.00") for _ in range(MAX_SUMMED_DOCUMENTS + 1)
    )

    with pytest.raises(TooManyDocumentsError):
        asyncio.run(TotalInvoiced(factory, clock()).execute(tenant, period=_DECADES))

    [(_, _, arguments)] = factory.billing_queries.calls
    # Pide uno más de los que admite: así sabe si hay más sin traerlos todos.
    assert arguments["limit"] == MAX_SUMMED_DOCUMENTS + 1


def test_el_ranking_por_encima_del_tope_se_rechaza():
    factory, tenant = setup()
    factory.billing_queries.invoiced = tuple(
        invoiced(CustomerId(uuid4()), "1.00") for _ in range(MAX_SUMMED_DOCUMENTS + 1)
    )

    with pytest.raises(TooManyDocumentsError):
        asyncio.run(RankCustomers(factory, clock()).execute(tenant, period=_DECADES))


def test_el_error_tiene_su_tipo_estable():
    assert TooManyDocumentsError.slug == "consulta-demasiado-amplia"
