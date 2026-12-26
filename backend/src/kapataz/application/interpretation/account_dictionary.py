"""Diccionario de la cuenta para la seudonimización (capa 1 de ADR-030, RN-11).

Los datos registrados de la cuenta (el profesional, con su nombre comercial,
teléfono, email e IBAN, sus clientes y sus proveedores) se sustituyen siempre, aunque el
reconocimiento de nombres no los vea. Se lee en
su propia transacción, con la cuenta fijada (RLS, ADR-024): nunca entra un
dato de otra cuenta. Quien es cliente y proveedor entra con los dos papeles; el
seudonimizador lo sustituye igual.
"""

from typing import Final, Protocol

from kapataz.application.ports.pseudonymizer import AccountDictionary, KnownParty, PartyRole
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import Customer
from kapataz.domain.purchases.supplier import Supplier
from kapataz.domain.settings.professional import Professional

# Más clientes y más proveedores de los que tiene un autónomo de oficio; si se pasara, los que
# no entran siguen cubiertos por los patrones y el reconocimiento de nombres.
MAX_DICTIONARY_CUSTOMERS: Final = 10_000
MAX_DICTIONARY_SUPPLIERS: Final = 10_000


class AccountDictionarySource(Protocol):
    async def for_tenant(self, tenant_id: TenantId) -> AccountDictionary: ...


class UnitOfWorkAccountDictionary:
    def __init__(
        self,
        uow_factory: PurchaseUnitOfWorkFactory,
        *,
        max_customers: int = MAX_DICTIONARY_CUSTOMERS,
        max_suppliers: int = MAX_DICTIONARY_SUPPLIERS,
    ) -> None:
        self._uow_factory = uow_factory
        self._max_customers = max_customers
        self._max_suppliers = max_suppliers

    async def for_tenant(self, tenant_id: TenantId) -> AccountDictionary:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            professional = await uow.professional.get()
            customers = await uow.customers.list_all(limit=self._max_customers)
            suppliers = await uow.suppliers.list_all(limit=self._max_suppliers)
        parties = [
            *(_known_party(PartyRole.CUSTOMER, customer) for customer in customers),
            *(_known_party(PartyRole.SUPPLIER, supplier) for supplier in suppliers),
        ]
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


def _known_party(role: PartyRole, party: Customer | Supplier) -> KnownParty:
    return KnownParty(
        role=role,
        names=(party.name,),
        tax_ids=_text(party.tax_id),
        addresses=_text(party.address),
    )
