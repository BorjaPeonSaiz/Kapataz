"""El doble en memoria de facturas y cobros se comporta como el repositorio SQL (M-08).

Las pruebas de los casos de uso corren con ``MemoryUnitOfWorkFactory``. Si el
doble se aparta de PostgreSQL, una prueba unitaria puede pasar con un código
que en producción falla. Cada prueba de este módulo corre dos veces, con el
doble y con PostgreSQL real, y exige lo mismo a los dos: errores y mensajes,
lo que guarda ``mark_issued``, el orden de los cobros y las rectificadas que
admite ``add_draft``.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, date, datetime
from functools import partial
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from kapataz.application.ports.persistence import UnitOfWork, UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.errors import InvoiceAlreadyIssuedError, InvoiceNotFoundError
from kapataz.domain.billing.ids import InvoiceId, PaymentId
from kapataz.domain.billing.invoice import Invoice, RectifiedInvoice
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.payment import Payment, PaymentMethod
from tests.billing_support import corrective_of, draft_invoice
from tests.fakes.memory_uow import MemoryIntegrityError, MemoryUnitOfWorkFactory
from tests.integration.persistence.conftest import issue_new

IMMUTABLE = (
    "^" + re.escape("Una factura emitida no se modifica; se corrige con una rectificativa.") + "$"
)
NOT_FOUND = "^" + re.escape("La factura no existe.") + "$"


@pytest.fixture(params=["memoria", "postgresql"])
def factory(request: pytest.FixtureRequest) -> UnitOfWorkFactory:
    if request.param == "memoria":
        return MemoryUnitOfWorkFactory()
    app_factory: UnitOfWorkFactory = request.getfixturevalue("app_factory")
    return app_factory


def _in_tenant[T](
    factory: UnitOfWorkFactory, tenant_id: TenantId, action: Callable[[UnitOfWork], Awaitable[T]]
) -> T:
    async def run() -> T:
        async with factory() as uow:
            await uow.set_tenant(tenant_id)
            result = await action(uow)
            await uow.commit()
            return result

    return asyncio.run(run())


async def _add_payment(payment: Payment, uow: UnitOfWork) -> None:
    await uow.payments.add(payment)


async def _add_draft(invoice: Invoice, uow: UnitOfWork) -> None:
    await uow.invoices.add_draft(invoice)


@pytest.mark.req("RN-F-02")
def test_una_emitida_da_los_mismos_errores_en_los_dos(factory: Any) -> None:
    tenant_id, [issued] = issue_new(factory)
    invoice = issued.invoice

    with pytest.raises(InvoiceAlreadyIssuedError, match=IMMUTABLE):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.add_draft(invoice))
    with pytest.raises(InvoiceAlreadyIssuedError, match=IMMUTABLE):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.save_draft(invoice))
    with pytest.raises(InvoiceAlreadyIssuedError, match=IMMUTABLE):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.delete_draft(invoice.id))
    with pytest.raises(InvoiceAlreadyIssuedError, match=IMMUTABLE):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.mark_issued(invoice))


@pytest.mark.req("RF-FA-01")
def test_un_borrador_que_no_existe_da_el_mismo_error_en_los_dos(factory: Any) -> None:
    tenant_id, [issued] = issue_new(factory)
    missing = InvoiceId(uuid4())
    ghost = replace(draft_invoice(tenant_id, issued.invoice.customer_id), id=missing)

    with pytest.raises(InvoiceNotFoundError, match=NOT_FOUND):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.save_draft(ghost))
    with pytest.raises(InvoiceNotFoundError, match=NOT_FOUND):
        _in_tenant(factory, tenant_id, lambda uow: uow.invoices.delete_draft(missing))


@pytest.mark.req("RN-F-02")
@pytest.mark.req("RF-FA-02")
def test_mark_issued_deja_las_lineas_del_borrador(factory: Any) -> None:
    tenant_id, [issued] = issue_new(factory)

    stored = _in_tenant(factory, tenant_id, lambda uow: uow.invoices.get(issued.invoice.id))

    assert stored is not None
    assert stored.is_issued
    assert stored.lines == issued.invoice.lines
    assert stored.number == issued.invoice.number


@pytest.mark.req("RF-FA-06")
def test_los_cobros_salen_por_fecha_de_cobro_de_registro_e_id(factory: Any) -> None:
    tenant_id, [issued] = issue_new(factory)

    def payment(paid_at: date, created_at: datetime) -> Payment:
        return Payment(
            id=PaymentId(uuid4()),
            tenant_id=tenant_id,
            invoice_id=issued.invoice.id,
            amount=Money.of("10.00"),
            paid_at=paid_at,
            method=PaymentMethod.TRANSFER,
            created_at=created_at,
        )

    late = payment(date(2026, 11, 25), datetime(2026, 11, 25, 9, tzinfo=UTC))
    early_registered_late = payment(date(2026, 11, 20), datetime(2026, 11, 26, 9, tzinfo=UTC))
    early = payment(date(2026, 11, 20), datetime(2026, 11, 20, 9, tzinfo=UTC))
    # Se guardan en desorden, cada uno en su transacción.
    for item in (late, early_registered_late, early):
        _in_tenant(factory, tenant_id, partial(_add_payment, item))

    loaded = _in_tenant(
        factory, tenant_id, lambda uow: uow.payments.list_for_invoice(issued.invoice.id)
    )

    assert loaded == (early, early_registered_late, late)


@pytest.mark.req("RN-F-03")
def test_una_rectificativa_solo_cita_facturas_emitidas_de_su_cuenta(factory: Any) -> None:
    tenant_id, [issued] = issue_new(factory)
    customer_id = issued.invoice.customer_id
    draft = draft_invoice(tenant_id, customer_id)
    _in_tenant(factory, tenant_id, lambda uow: uow.invoices.add_draft(draft))
    corrective = corrective_of(tenant_id, customer_id, issued.invoice)
    # Un borrador citado como si estuviera emitido (el dominio solo ve el número).
    of_a_draft = replace(
        corrective,
        id=InvoiceId(uuid4()),
        rectified=(
            RectifiedInvoice(
                invoice_id=draft.id,
                number=DocumentNumber(Series.invoices(), 2026, 99),
                issue_date=date(2026, 11, 18),
            ),
        ),
    )
    of_nothing = replace(
        of_a_draft,
        id=InvoiceId(uuid4()),
        rectified=(replace(of_a_draft.rectified[0], invoice_id=InvoiceId(uuid4())),),
    )

    for wrong in (of_a_draft, of_nothing):
        with pytest.raises((MemoryIntegrityError, DBAPIError)):
            _in_tenant(factory, tenant_id, partial(_add_draft, wrong))
    # La de una emitida sí entra.
    _in_tenant(factory, tenant_id, lambda uow: uow.invoices.add_draft(corrective))
