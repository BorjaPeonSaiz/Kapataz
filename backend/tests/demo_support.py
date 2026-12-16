"""El espacio de demostración de una cuenta, vacío, para las pruebas (RF-CF-04).

Sirve con el doble en memoria y con PostgreSQL. Cargarlo con datos es cosa de
``LoadDemoSpace`` y ``seed_demo``, que tienen sus propias pruebas.
"""

import asyncio

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import Tenant, TenantId
from tests.billing_support import SEED_AT
from tests.support import Harness


async def add_demo_space(factory: UnitOfWorkFactory, account_id: TenantId) -> TenantId:
    async with factory() as uow:
        await uow.set_tenant(account_id)
        parent = await uow.accounts.get_tenant(account_id)
        assert parent is not None
        demo = Tenant.demo_of(parent, SEED_AT)
        await uow.accounts.add_tenant(demo)
        await uow.commit()
    return demo.id


def enter_demo(h: Harness, account_id: TenantId) -> TenantId:
    """Crea el espacio y entra en él, como la pantalla: las escrituras mandan ``demo``."""
    demo_id = asyncio.run(add_demo_space(h.uow_factory, account_id))
    response = h.client.put("/api/auth/space", json={"space": "demo"}, headers=h.write_headers())
    assert response.status_code == 200, response.text
    h.space = "demo"
    return demo_id
