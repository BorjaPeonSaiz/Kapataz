"""Quitar un dato anterior suelto si alguien pide que se suprima (S10-54, art. 17 del RGPD).

Los datos anteriores no salen en ninguna pantalla, así que solo se quitan desde
el servidor (``kapataz-admin forget-former-data``). Es de administración: la
cuenta la elige quien opera, y la API no la importa.
"""

from dataclasses import dataclass
from itertools import chain
from typing import Final

from kapataz.application.ports.former_data import FormerDataRepository
from kapataz.application.ports.purchases import PurchaseUnitOfWork, PurchaseUnitOfWorkFactory
from kapataz.domain.accounts.errors import TenantNotFoundError
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.former_data import PartyData, party_data, professional_data

# Muchas más fichas de las que puede tener una cuenta: se miran todas.
_EVERYONE: Final = 1_000_000


@dataclass(frozen=True, slots=True)
class ForgottenData:
    """Cuántas filas se han borrado. Ninguna si el dato sigue en una ficha o en «Mis datos».

    ``left``: cuántos datos anteriores conservan quienes lo tenían. Pueden ser
    otras grafías del mismo nombre, y nadie las ve.
    """

    rows: int = 0
    left: int = 0
    still_registered: bool = False


class ForgetFormerData:
    def __init__(self, uow_factory: PurchaseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, written: str) -> ForgottenData:
        """Borra el dato ``written`` de todos los que lo tuvieron.

        Si alguien lo tiene aún en su ficha, o el profesional en sus datos, no
        borra nada: al corregirlo se volvería a guardar.
        """
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            if await uow.accounts.get_tenant(tenant_id) is None:
                raise TenantNotFoundError("La cuenta no existe.")
            # Una fusión a medias lo copiaría después al proveedor que se queda.
            await uow.suppliers.lock_all()
            if await _is_registered(uow, written):
                return ForgottenData(still_registered=True)
            customer_rows, customers_left = await _forget(uow.customers.former, written)
            supplier_rows, suppliers_left = await _forget(uow.suppliers.former, written)
            own_rows, own_left = await _forget(uow.professional.former, written)
            await uow.commit()
        return ForgottenData(
            rows=customer_rows + supplier_rows + own_rows,
            left=customers_left + suppliers_left + own_left,
        )


async def _is_registered(uow: PurchaseUnitOfWork, written: str) -> bool:
    customers = await uow.customers.list_all(limit=_EVERYONE)
    suppliers = await uow.suppliers.list_all(limit=_EVERYONE)
    professional = await uow.professional.get()
    parties: tuple[PartyData, ...] = (*customers, *suppliers)
    own = () if professional is None else professional_data(professional)
    registered = chain(own, *(party_data(party) for party in parties))
    return any(datum.is_written_as(written) for datum in registered)


async def _forget[OwnerId](former: FormerDataRepository[OwnerId], written: str) -> tuple[int, int]:
    """Las filas borradas y las que les quedan a sus dueños."""
    found = {datum for datum in await former.recent(limit=None) if datum.is_written_as(written)}
    owners = await former.forget(found)
    left = [len(await former.of(owner)) for owner in set(owners)]
    return len(owners), sum(left)
