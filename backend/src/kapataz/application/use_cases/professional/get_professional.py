"""Lee «Mis datos» (RF-CF-01, ``docs/08`` §4)."""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.use_cases.professional.common import ProfessionalView, professional_view
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.clock import Clock
from kapataz.domain.spain_time import spain_date


class GetProfessional:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, tenant_id: TenantId) -> ProfessionalView:
        year = spain_date(self._clock.now()).year
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            return await professional_view(uow, await uow.professional.get(), year)
