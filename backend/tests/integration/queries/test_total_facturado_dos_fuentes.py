"""``total_facturado`` suma emitidas e histórico, y cada fuente lleva su origen y su enlace.

ADR-017, verificación del Bloque 6 (Borja, 29/11/2026). Las rectificativas
restan: la de diferencias con su base negativa y la de sustitución con lo que
sustituye. Ni un borrador ni un documento sin aprobar cuentan (RN-08), y nada
de otra cuenta (RN-10). Escenario en ``conftest.py``.
"""

import asyncio
from datetime import date
from decimal import Decimal

import pytest

from kapataz.application.ports.billing_queries import DateRange, SourceKind
from kapataz.application.use_cases.queries.common import (
    CustomerNotFoundError,
    InvoicedGrouping,
    RelativePeriod,
)
from kapataz.application.use_cases.queries.total_invoiced import TotalInvoiced
from kapataz.domain.billing.money import Money
from kapataz.infrastructure.clock import FrozenClock
from tests.integration.queries.conftest import TODAY

pytestmark = pytest.mark.req("RF-CO-03")


def _money(amount: str) -> Money:
    return Money(Decimal(amount))


def _total(app_factory, tenant_id, **arguments):
    use_case = TotalInvoiced(app_factory, FrozenClock(TODAY))
    return asyncio.run(use_case.execute(tenant_id, **arguments))


def test_suma_emitidas_e_historico_y_cita_cada_fuente(app_factory, scenario):
    result = _total(app_factory, scenario.a.tenant_id, period=RelativePeriod.THIS_YEAR)

    assert result.period == DateRange(date(2026, 1, 1), date(2026, 12, 31))
    # Emitidas: 1250 + 850 - 250 + (800 - 850) = 1800; histórico: H1, 1000.
    assert (result.amounts.issued.base, result.amounts.issued.tax) == (
        _money("1800.00"),
        _money("378.00"),
    )
    assert (result.amounts.imported.base, result.amounts.imported.tax) == (
        _money("1000.00"),
        _money("210.00"),
    )
    assert result.amounts.total.base == _money("2800.00")
    assert result.amounts.total.total == _money("3388.00")
    assert result.amounts.total.document_count == 5

    cited = {(source.ref.kind, source.ref.id): source for source in result.sources}
    h1_document, _ = scenario.h1
    assert set(cited) == {
        (SourceKind.ISSUED_INVOICE, scenario.f1.id),
        (SourceKind.ISSUED_INVOICE, scenario.f2.id),
        (SourceKind.ISSUED_INVOICE, scenario.r1.id),
        (SourceKind.ISSUED_INVOICE, scenario.r2.id),
        # El histórico se cita por su documento: lo que se abre es el PDF.
        (SourceKind.HISTORICAL_INVOICE, h1_document.id),
    }
    assert cited[SourceKind.ISSUED_INVOICE, scenario.f1.id].ref.number == "F-2026-0001"
    assert cited[SourceKind.HISTORICAL_INVOICE, h1_document.id].ref.number == "2026-0042"
    # Cada fuente, con lo que aporta neto: la sustitución, en lo que resta.
    assert cited[SourceKind.ISSUED_INVOICE, scenario.r2.id].base == _money("-50.00")
    assert cited[SourceKind.ISSUED_INVOICE, scenario.r1.id].base == _money("-250.00")
    assert not result.sources_truncated


def test_el_historico_de_otro_periodo_no_cuenta(app_factory, scenario):
    result = _total(app_factory, scenario.a.tenant_id, period=RelativePeriod.LAST_YEAR)

    h2_document, _ = scenario.h2
    assert result.amounts.issued.document_count == 0
    assert result.amounts.imported.base == _money("1020.00")
    assert [source.ref.id for source in result.sources] == [h2_document.id]


@pytest.mark.req("RN-08")
def test_ni_borradores_ni_documentos_sin_aprobar(app_factory, scenario):
    result = _total(
        app_factory,
        scenario.a.tenant_id,
        period=DateRange(date(2020, 1, 1), date(2026, 12, 31)),
    )

    ids = {source.ref.id for source in result.sources}
    assert scenario.draft_id not in ids
    assert scenario.in_review.id not in ids
    # Un presupuesto histórico no es una factura.
    assert scenario.hq[0].id not in ids


@pytest.mark.req("RF-CO-04")
def test_por_cliente_las_rectificativas_restan_a_su_cliente(app_factory, scenario):
    result = _total(
        app_factory,
        scenario.a.tenant_id,
        period=RelativePeriod.THIS_YEAR,
        group_by=InvoicedGrouping.CUSTOMER,
    )

    by_customer = {group.customer_id: group for group in result.groups}
    # Ruiz suma F1, resta R1 y suma H1; López suma F2 y resta lo que sustituye R2.
    assert by_customer[scenario.a.ruiz].amounts.total.base == _money("2000.00")
    assert by_customer[scenario.a.ruiz].amounts.imported.base == _money("1000.00")
    assert by_customer[scenario.a.lopez].amounts.total.base == _money("800.00")
    assert by_customer[scenario.a.ruiz].customer_name == "Construcciones Ruiz"
    assert [group.customer_id for group in result.groups] == [scenario.a.ruiz, scenario.a.lopez]


@pytest.mark.req("RF-CO-05")
def test_por_trimestre_con_el_periodo_resuelto_con_el_reloj(app_factory, scenario):
    result = _total(
        app_factory,
        scenario.a.tenant_id,
        period=RelativePeriod.THIS_YEAR,
        group_by=InvoicedGrouping.QUARTER,
    )

    assert [(group.period, group.amounts.total.base) for group in result.groups] == [
        (DateRange(date(2026, 1, 1), date(2026, 3, 31)), _money("1000.00")),
        (DateRange(date(2026, 10, 1), date(2026, 12, 31)), _money("1800.00")),
    ]


@pytest.mark.req("RF-CO-04")
def test_de_un_cliente(app_factory, scenario):
    result = _total(
        app_factory,
        scenario.a.tenant_id,
        period=RelativePeriod.THIS_QUARTER,
        customer_id=scenario.a.ruiz,
    )

    assert result.period == DateRange(date(2026, 10, 1), date(2026, 12, 31))
    assert result.amounts.total.base == _money("1000.00")
    assert {source.ref.id for source in result.sources} == {scenario.f1.id, scenario.r1.id}


@pytest.mark.req("RN-10")
@pytest.mark.req("RNF-13")
def test_otra_cuenta_no_suma_ni_ve_los_clientes_de_esta(app_factory, scenario):
    result = _total(
        app_factory, scenario.b.tenant_id, period=DateRange(date(2020, 1, 1), date(2026, 12, 31))
    )

    b_document, _ = scenario.b_historical
    assert {source.ref.id for source in result.sources} == {
        scenario.b_invoice.id,
        b_document.id,
    }
    assert result.amounts.total.base == _money("14200.00")
    # Un cliente de otra cuenta no existe (la API responde 404, nunca 403).
    with pytest.raises(CustomerNotFoundError):
        _total(
            app_factory,
            scenario.b.tenant_id,
            period=RelativePeriod.THIS_YEAR,
            customer_id=scenario.a.ruiz,
        )
