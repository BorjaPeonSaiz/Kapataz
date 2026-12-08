"""tools/demo_billing.py: la facturación de ejemplo del espacio de demostración (RF-CF-04).

Lo que se comprueba aquí, sin base de datos, es el plan: fechas, números,
clientes, importes y cobros. Que la app lo emite y lo cobra de verdad está en
``tests/integration/persistence/test_seed_demo.py``.
"""

from datetime import date
from decimal import Decimal

import pytest

from demo_billing import (
    APP_INVOICE_SERIES,
    OVERDUE_TERM_DAYS,
    amounts,
    collectible,
    demo_billing,
    treatment,
)
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.billing.payment import PaymentMethod
from kapataz.domain.billing.quote import QuoteStatus
from kapataz.domain.billing.tax import TaxRate
from synthetic.model import SyntheticDataset, Trade

pytestmark = pytest.mark.req("RF-CF-04")

# La fecha de los casos del dataset del agente (evals/agent).
CASES_DAY = date(2026, 7, 6)


@pytest.mark.parametrize("trade", list(Trade))
def test_todo_pasa_despues_del_dataset_y_antes_del_dia_de_los_casos(
    dataset: SyntheticDataset, trade
):
    data = dataset.professional(trade)
    billing = demo_billing(data)
    last_document = max(
        *(i.issue_date for i in data.invoices), *(q.issue_date for q in data.quotes)
    )

    first = min(item.invoice.issue_date for item in billing.invoices)
    assert last_document < first
    assert billing.last_day < CASES_DAY
    days = [
        *(item.invoice.issue_date for item in billing.invoices),
        *(p.paid_at for item in billing.invoices for p in item.payments),
        *(q.issue_date for q in billing.sent_quotes),
    ]
    assert all(day.weekday() < 5 for day in days)


@pytest.mark.req("RN-F-01")
@pytest.mark.parametrize("trade", list(Trade))
def test_las_emitidas_van_en_su_serie_correlativas_y_en_orden_de_fecha(
    dataset: SyntheticDataset, trade
):
    billing = demo_billing(dataset.professional(trade))
    numbers = [DocumentNumber.parse(item.invoice.number) for item in billing.invoices]
    issue_days = [item.invoice.issue_date for item in billing.invoices]

    assert {str(n.series) for n in numbers} == {APP_INVOICE_SERIES}
    assert [n.sequence for n in numbers] == [1, 2, 3, 4]
    assert issue_days == sorted(issue_days)
    # Ni la serie del histórico importado (S3-12).
    assert dataset.professional(trade).professional.invoice_series != APP_INVOICE_SERIES


@pytest.mark.req("RF-FA-06")
@pytest.mark.req("RN-F-10")
@pytest.mark.parametrize("trade", list(Trade))
def test_una_vencida_una_cobrada_una_en_parte_y_una_sin_vencer(dataset: SyntheticDataset, trade):
    overdue, paid, partial, not_due = demo_billing(dataset.professional(trade)).invoices

    assert overdue.payments == ()
    assert overdue.invoice.due_date < CASES_DAY
    assert (overdue.invoice.due_date - overdue.invoice.issue_date).days == OVERDUE_TERM_DAYS
    assert sum(p.amount for p in paid.payments) == collectible(paid.invoice)
    assert 0 < sum(p.amount for p in partial.payments) < collectible(partial.invoice)
    assert partial.invoice.due_date > CASES_DAY
    assert not_due.payments == ()
    assert not_due.invoice.due_date > CASES_DAY
    for item in (paid, partial):
        for payment in item.payments:
            assert payment.amount == payment.amount.quantize(Decimal("0.01"))
            # RN-F-13: el efectivo en una obra al 10 % lleva aviso; la demo no lo usa.
            assert payment.method is not PaymentMethod.CASH


@pytest.mark.parametrize("trade", list(Trade))
def test_los_presupuestos_enviados_siguen_la_numeracion_del_dataset(
    dataset: SyntheticDataset, trade
):
    data = dataset.professional(trade)
    sent = demo_billing(data).sent_quotes
    taken = {q.number for q in data.quotes}
    last = max(DocumentNumber.parse(q.number) for q in data.quotes)

    assert [q.status for q in sent] == [QuoteStatus.SENT, QuoteStatus.SENT]
    assert not taken & {q.number for q in sent}
    assert [DocumentNumber.parse(q.number).sequence for q in sent] == [
        last.sequence + 1,
        last.sequence + 2,
    ]
    assert all(q.valid_until > CASES_DAY for q in sent)


@pytest.mark.parametrize("trade", list(Trade))
def test_cada_trabajo_es_de_un_cliente_distinto_del_tipo_que_pide(dataset: SyntheticDataset, trade):
    data = dataset.professional(trade)
    billing = demo_billing(data)
    keys = [
        *(item.invoice.customer_key for item in billing.invoices),
        *(q.customer_key for q in billing.sent_quotes),
    ]

    assert len(set(keys)) == len(keys)
    for item in billing.invoices:
        assert data.customer(item.invoice.customer_key).recipient_type is (
            item.invoice.recipient_type
        )


@pytest.mark.req("RN-F-13")
@pytest.mark.req("RN-03")
def test_importes_y_tipos_con_las_reglas_del_dominio(dataset: SyntheticDataset):
    """Un caso de cada: obra al 10 %, al 21 % por el material, e inversión con IRPF."""
    electrician = demo_billing(dataset.professional(Trade.ELECTRICIAN)).invoices
    bricklayer = demo_billing(dataset.professional(Trade.BRICKLAYER)).invoices

    # Revisión de la comunidad: obra con poco material, al 10 %.
    assert electrician[0].invoice.recipient_type is RecipientType.COMMUNITY
    assert treatment(electrician[0].invoice).rate == TaxRate.reduced()
    assert amounts(electrician[0].invoice) == (
        Decimal("307.00"),
        Decimal("30.70"),
        Decimal("337.70"),
    )
    # Portero automático: más del 40 % de material, al 21 % aunque sea un particular.
    assert electrician[3].invoice.recipient_type is RecipientType.PRIVATE
    assert treatment(electrician[3].invoice).rate == TaxRate.general()
    # Ayudas a una constructora: inversión del sujeto pasivo y 1 % de IRPF.
    assert treatment(bricklayer[1].invoice).is_reverse_charge
    assert amounts(bricklayer[1].invoice) == (
        Decimal("804.00"),
        Decimal("0.00"),
        Decimal("795.96"),
    )
