"""Diccionario de la cuenta para la seudonimización (capa 1 de ADR-030, RN-11).

Los datos registrados de la cuenta (el profesional, con su nombre comercial,
teléfono, email e IBAN, y sus clientes) se sustituyen siempre, aunque el
reconocimiento de nombres no los vea. Se lee en
su propia transacción, con la cuenta fijada (RLS, ADR-024): nunca entra un
dato de otra cuenta. Los proveedores se añaden cuando existan en el modelo.
"""

from typing import Final, Protocol

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.pseudonymizer import AccountDictionary, KnownParty, PartyRole
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import Customer
from kapataz.domain.settings.professional import Professional

# Más clientes de los que tiene un autónomo de oficio; si se pasara, los que
# no entran siguen cubiertos por los patrones y el reconocimiento de nombres.
MAX_DICTIONARY_CUSTOMERS: Final = 10_000


class AccountDictionarySource(Protocol):
    async def for_tenant(self, tenant_id: TenantId) -> AccountDictionary: ...


class UnitOfWorkAccountDictionary:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, *, max_customers: int = MAX_DICTIONARY_CUSTOMERS
    ) -> None:
        self._uow_factory = uow_factory
        self._max_customers = max_customers

    async def for_tenant(self, tenant_id: TenantId) -> AccountDictionary:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            professional = await uow.professional.get()
            customers = await uow.customers.list_all(limit=self._max_customers)
        parties = [_customer(customer) for customer in customers]
        if professional is not None:
            parties.insert(0, _professional(professional))
        return AccountDictionary(tuple(parties))


def _professional(professional: Professional) -> KnownParty:
    """Nombre o razón social y nombre comercial, NIF, domicilio, teléfono, email e IBAN."""
    names: tuple[str, ...] = (professional.name,)
    if professional.trade_name is not None and professional.trade_name != professional.name:
        names = (professional.name, professional.trade_name)
    return KnownParty(
        role=PartyRole.PROFESSIONAL,
        names=names,
        tax_ids=_text(professional.tax_id),
        addresses=_text(professional.address),
        # Teléfono en E.164 (+34...) e IBAN compacto: los patrones del
        # diccionario admiten el prefijo y los separadores con que se imprimen.
        phones=_text(professional.phone),
        emails=_text(professional.email),
        ibans=_text(professional.iban),
    )


def _text(value: object) -> tuple[str, ...]:
    return () if value is None else (str(value),)


def _customer(customer: Customer) -> KnownParty:
    return KnownParty(
        role=PartyRole.CUSTOMER,
        names=(customer.name,),
        tax_ids=() if customer.tax_id is None else (str(customer.tax_id),),
        addresses=() if customer.address is None else (customer.address,),
    )
