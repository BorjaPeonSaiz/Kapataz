"""La suscripción de la demostración es la de su cuenta (D1, RN-12)."""

import asyncio

import pytest

from kapataz.application.paying_account import PayingAccountSubscriptions
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import create_account
from tests.demo_support import add_demo_space
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

pytestmark = [pytest.mark.req("RN-12"), pytest.mark.req("RF-CF-04")]


def test_la_demostracion_pregunta_por_su_cuenta_y_la_cuenta_por_si_misma():
    factory = MemoryUnitOfWorkFactory()
    paying, unpaid = (asyncio.run(create_account(factory)) for _ in range(2))
    demo_paying = asyncio.run(add_demo_space(factory, paying))
    demo_unpaid = asyncio.run(add_demo_space(factory, unpaid))
    fake = FakeSubscriptions()
    fake.deactivate(unpaid)
    # Lo que diga la pasarela de un espacio de demostración no cuenta.
    fake.deactivate(demo_paying)
    subscriptions = PayingAccountSubscriptions(fake, factory)

    active = {
        tenant: asyncio.run(subscriptions.is_active(tenant))
        for tenant in (paying, demo_paying, unpaid, demo_unpaid)
    }

    assert active == {paying: True, demo_paying: True, unpaid: False, demo_unpaid: False}
