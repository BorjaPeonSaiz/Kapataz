"""Diccionario de la cuenta de cada profesional: qué datos personales están registrados.

La verdad de referencia marca, para cada dato personal impreso, de quién es y si
está en el diccionario de la cuenta (docs/04-evaluacion-ia.md §4.2, capa 1 de
ADR-030). La cuenta de evaluación de un lote es la del profesional con todos sus
clientes dados de alta:

- del profesional: nombre, nombre comercial, NIF, domicilio, teléfono, email e IBAN;
- de cada cliente: nombre, NIF y domicilio (lo que guarda ``Customer``).

El administrador de una comunidad, los firmantes y las personas citadas en el texto
no están registrados. Los proveedores, solo los que el lote de compras da de alta
(``SupplierData.registered``), con nombre, NIF y domicilio, que es lo que guarda
``Supplier``; en los demás lotes, ninguno.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from synthetic.model import PartyData, ProfessionalDataset


class Holder(StrEnum):
    """De quién es un dato personal impreso."""

    PROFESSIONAL = "profesional"
    CUSTOMER = "cliente"
    SUPPLIER = "proveedor"
    THIRD_PARTY = "tercero"


type Entry = tuple[str, str]


def _key(kind: str, value: str) -> Entry:
    return kind, " ".join(value.split()).casefold()


@dataclass(frozen=True, slots=True)
class AccountRegistry:
    """Los datos registrados de una cuenta, por tipo de dato y valor."""

    professional: frozenset[Entry]
    customers: frozenset[Entry]
    suppliers: frozenset[Entry] = frozenset()

    def holder(self, kind: str, value: str) -> Holder | None:
        key = _key(kind, value)
        if key in self.professional:
            return Holder.PROFESSIONAL
        if key in self.customers:
            return Holder.CUSTOMER
        if key in self.suppliers:
            return Holder.SUPPLIER
        return None

    def is_registered(self, kind: str, value: str) -> bool:
        return self.holder(kind, value) is not None


def account_registry(data: ProfessionalDataset) -> AccountRegistry:
    p = data.professional
    own = [
        ("nombre", p.name),
        ("nombre", p.trade_name),
        ("nif", p.tax_id),
        ("direccion", p.address),
        ("telefono", p.phone),
        ("email", p.email),
        ("iban", p.iban),
    ]
    customers = [
        entry
        for c in data.customers
        for entry in (("nombre", c.name), ("nif", c.tax_id), ("direccion", c.address))
    ]
    suppliers = [
        entry
        for supplier in data.suppliers
        if supplier.registered
        for entry in (
            ("nombre", supplier.party.name),
            ("nif", supplier.party.tax_id or ""),
            ("direccion", supplier.party.address),
        )
        if entry[1]
    ]
    return AccountRegistry(_entries(own), _entries(customers), _entries(suppliers))


def _entries(items: Iterable[Entry]) -> frozenset[Entry]:
    return frozenset(_key(kind, value) for kind, value in items)


def party_entries(party: PartyData) -> frozenset[Entry]:
    """Los datos impresos de una parte, para reconocer los de un proveedor."""
    items = [
        ("nombre", party.name),
        ("nif", party.tax_id),
        ("direccion", party.address),
        ("telefono", party.phone),
        ("email", party.email),
    ]
    return _entries((kind, value) for kind, value in items if value)


def account_json(data: ProfessionalDataset) -> dict[str, object]:
    """La cuenta de evaluación tal como la carga quien mide: el profesional y sus clientes.

    Con proveedores dados de alta, también ellos (lote de compras).
    """
    p = data.professional
    account: dict[str, object] = {
        "professional": p.slug,
        "owner": {
            "names": [p.name, p.trade_name],
            "tax_id": p.tax_id,
            "address": p.address,
            "phone": p.phone,
            "email": p.email,
            "iban": p.iban,
        },
        "customers": [
            {"name": c.name, "tax_id": c.tax_id, "address": c.address} for c in data.customers
        ],
    }
    registered = [supplier.party for supplier in data.suppliers if supplier.registered]
    if registered:
        account["suppliers"] = [
            {"name": s.name, "tax_id": s.tax_id, "address": s.address} for s in registered
        ]
    return account
