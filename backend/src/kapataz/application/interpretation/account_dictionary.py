"""Diccionario de la cuenta para la seudonimización (capa 1 de ADR-030, RN-11).

Los datos registrados de la cuenta (el profesional, con su nombre comercial,
teléfono, email e IBAN, sus clientes y sus proveedores) se sustituyen siempre, aunque el
reconocimiento de nombres no los vea. Se lee en
su propia transacción, con la cuenta fijada (RLS, ADR-024): nunca entra un
dato de otra cuenta. Quien es cliente y proveedor entra con los dos papeles; el
seudonimizador lo sustituye igual.

Los datos que tuvieron antes de cambiarlos o de fusionar su ficha entran también
(S10-54): pueden seguir en una conversación o en un documento.
"""

from typing import Final, Protocol

from kapataz.application.ports.pseudonymizer import AccountDictionary, KnownParty, PartyRole
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.model import Customer
from kapataz.domain.former_data import FormerDataKind, FormerDatum, professional_data
from kapataz.domain.purchases.supplier import Supplier
from kapataz.domain.settings.professional import Professional

# Más clientes y más proveedores de los que tiene un autónomo de oficio; si se pasara, los que
# no entran siguen cubiertos por los patrones y el reconocimiento de nombres.
MAX_DICTIONARY_CUSTOMERS: Final = 10_000
MAX_DICTIONARY_SUPPLIERS: Final = 10_000
# Datos anteriores de clientes, otros tantos de proveedores y otros del profesional; si se
# pasara, se quedan los más recientes.
MAX_DICTIONARY_FORMER: Final = 10_000


class AccountDictionarySource(Protocol):
    async def for_tenant(self, tenant_id: TenantId) -> AccountDictionary: ...


class UnitOfWorkAccountDictionary:
    def __init__(
        self,
        uow_factory: PurchaseUnitOfWorkFactory,
        *,
        max_customers: int = MAX_DICTIONARY_CUSTOMERS,
        max_suppliers: int = MAX_DICTIONARY_SUPPLIERS,
        max_former: int = MAX_DICTIONARY_FORMER,
    ) -> None:
        self._uow_factory = uow_factory
        self._max_customers = max_customers
        self._max_suppliers = max_suppliers
        self._max_former = max_former

    async def for_tenant(self, tenant_id: TenantId) -> AccountDictionary:
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            professional = await uow.professional.get()
            customers = await uow.customers.list_all(limit=self._max_customers)
            suppliers = await uow.suppliers.list_all(limit=self._max_suppliers)
            # Después de las fichas: lo que se corrija entre las dos lecturas sale en una o en otra.
            former_customers = await uow.customers.former.recent(limit=self._max_former)
            former_suppliers = await uow.suppliers.former.recent(limit=self._max_former)
            former_professional = await uow.professional.former.recent(limit=self._max_former)
        parties = [
            *(_known_party(PartyRole.CUSTOMER, customer) for customer in customers),
            *(_known_party(PartyRole.SUPPLIER, supplier) for supplier in suppliers),
            *(_former_party(PartyRole.CUSTOMER, datum) for datum in former_customers),
            *(_former_party(PartyRole.SUPPLIER, datum) for datum in former_suppliers),
            *(_former_party(PartyRole.PROFESSIONAL, datum) for datum in former_professional),
        ]
        if professional is not None:
            parties.insert(0, _professional(professional))
        return AccountDictionary(tuple(parties))


def _professional(professional: Professional) -> KnownParty:
    """Nombre o razón social y nombre comercial, NIF, domicilio, teléfono, email e IBAN."""
    return _party_with(PartyRole.PROFESSIONAL, professional_data(professional))


def _text(value: object) -> tuple[str, ...]:
    return () if value is None else (str(value),)


def _known_party(role: PartyRole, party: Customer | Supplier) -> KnownParty:
    return KnownParty(
        role=role,
        names=(party.name,),
        tax_ids=_text(party.tax_id),
        addresses=_text(party.address),
    )


def _former_party(role: PartyRole, datum: FormerDatum) -> KnownParty:
    """Un dato suelto, con su propio seudónimo, salvo si solo cambia en tildes o separadores."""
    return _party_with(role, (datum,), former=True)


def _party_with(
    role: PartyRole, data: tuple[FormerDatum, ...], *, former: bool = False
) -> KnownParty:
    def values(kind: FormerDataKind) -> tuple[str, ...]:
        # Sin repetir: el nombre comercial puede ser la razón social.
        return tuple(dict.fromkeys(datum.value for datum in data if datum.kind is kind))

    return KnownParty(
        role=role,
        names=values(FormerDataKind.NAME),
        tax_ids=values(FormerDataKind.TAX_ID),
        addresses=values(FormerDataKind.ADDRESS),
        # Teléfono en E.164 (+34...) e IBAN compacto: los patrones del
        # diccionario admiten el prefijo y los separadores con que se imprimen.
        phones=values(FormerDataKind.PHONE),
        emails=values(FormerDataKind.EMAIL),
        ibans=values(FormerDataKind.IBAN),
        former=former,
    )
