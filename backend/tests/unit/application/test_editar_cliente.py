"""Editar un cliente vuelve a indexar lo suyo si cambia el nombre (D3, ADR-007)."""

import asyncio
from typing import Any

import pytest

from kapataz.application.use_cases.customers.update_customer import UpdateCustomer
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.errors import DataModifiedError
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import SEED_AT, add_customer, create_account
from tests.documents_support import add_approved
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.quote_support import add_named_customer, add_quote

pytestmark = pytest.mark.req("RN-F-06")


class Scene:
    """Un cliente con un documento aprobado, un presupuesto enviado y otro sin enviar."""

    def __init__(self) -> None:
        self.factory = factory = MemoryUnitOfWorkFactory()
        self.tenant_id = asyncio.run(create_account(factory))
        self.customer_id = asyncio.run(add_customer(factory, self.tenant_id))
        other = asyncio.run(add_named_customer(factory, self.tenant_id, "Otro Cliente"))
        self.document, _ = asyncio.run(add_approved(factory, self.tenant_id, self.customer_id))
        asyncio.run(add_approved(factory, self.tenant_id, other))
        self.sent = self._quote(self.customer_id, 1, sent=True)
        self._quote(self.customer_id, 2, sent=False)
        self._quote(other, 3, sent=True)
        factory.state.queued_indexing.clear()
        factory.state.queued_quote_indexing.clear()

    def _quote(self, customer_id: CustomerId, sequence: int, *, sent: bool) -> Any:
        quote = add_quote(
            self.factory,
            self.tenant_id,
            customer_id,
            sequence=sequence,
            sent_at=SEED_AT if sent else None,
        )
        return asyncio.run(quote)

    @property
    def customer(self) -> Customer:
        return self.factory.state.customers[self.customer_id]

    def update(self, *, name: str, lock_version: int = 0) -> Customer:
        use_case = UpdateCustomer(self.factory, FakeSubscriptions())
        before = self.customer
        return asyncio.run(
            use_case.execute(
                self.tenant_id,
                self.customer_id,
                name=name,
                tax_id=before.tax_id,
                address="Calle Nueva 3",
                lock_version=lock_version,
            )
        )

    def queued(self) -> tuple[list[Any], list[Any]]:
        state = self.factory.state
        return list(state.queued_indexing.values()), list(state.queued_quote_indexing.values())


@pytest.mark.req("RF-CO-04")
def test_al_cambiar_el_nombre_se_reindexa_solo_lo_de_ese_cliente():
    scene = Scene()
    scene.update(name="Cliente Renombrado")

    assert scene.queued() == (
        [(scene.tenant_id, scene.document.id)],
        [(scene.tenant_id, scene.sent.id)],
    )


@pytest.mark.req("RF-CO-04")
def test_sin_cambiar_el_nombre_no_se_reindexa_nada():
    scene = Scene()
    saved = scene.update(name=scene.customer.name)

    assert (saved.address, saved.lock_version) == ("Calle Nueva 3", 1)
    assert scene.queued() == ([], [])


def test_un_conflicto_no_guarda_ni_encola():
    scene = Scene()
    before = scene.customer
    with pytest.raises(DataModifiedError):
        scene.update(name="Cliente Renombrado", lock_version=1)

    assert scene.customer == before
    assert scene.queued() == ([], [])
