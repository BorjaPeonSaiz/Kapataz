"""Errores de las compras. Los slugs son estables: la API los traduce a ``/problemas/<slug>``."""

from kapataz.domain.errors import DomainError


class InvalidSupplierError(DomainError):
    slug = "proveedor-no-valido"


class InvalidPurchaseError(DomainError):
    """La compra no se puede representar: un estado imposible, no un dato que no cuadra."""

    slug = "compra-no-valida"


class DuplicateSupplierTaxIdError(DomainError):
    """Ya hay un proveedor con ese NIF en la cuenta: es único, como el de un cliente."""

    slug = "proveedor-con-nif-repetido"


class SupplierWithPurchasesError(DomainError):
    """Un proveedor con compras no se borra: se fusiona con otro o se corrige (RF-CM-02)."""

    slug = "proveedor-con-compras"


class InvalidSupplierMergeError(DomainError):
    """Un proveedor no se fusiona consigo mismo."""

    slug = "fusion-no-valida"
