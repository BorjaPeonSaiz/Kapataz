"""Borrado de lo que ya no sirve del acceso: peticiones, contadores y sesiones de plataforma
(ADR-025, ADR-031, RNF-01)."""

from dataclasses import dataclass
from datetime import timedelta

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.throttling import THROTTLE_RETENTION
from kapataz.domain.clock import Clock

# Tras usarse o caducar. Las de registro llevan el email y el hash de la contraseña.
ACCESS_REQUEST_RETENTION = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class PurgedAccessData:
    requests: int
    counters: int


class PurgeAccessData:
    """Sobre tablas globales: no recorre las cuentas ni fija ninguna."""

    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self) -> PurgedAccessData:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            requests = await uow.accounts.purge_access_requests(now - ACCESS_REQUEST_RETENTION)
            counters = await uow.auth_throttles.purge(now - THROTTLE_RETENTION)
            await uow.platform.purge_sessions(now)
            await uow.commit()
        return PurgedAccessData(requests=requests, counters=counters)
