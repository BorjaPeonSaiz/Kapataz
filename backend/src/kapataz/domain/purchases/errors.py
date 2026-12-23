"""Errores de las compras. Los slugs son estables: la API los traduce a ``/problemas/<slug>``."""

from kapataz.domain.errors import DomainError


class InvalidSupplierError(DomainError):
    slug = "proveedor-no-valido"


class InvalidPurchaseError(DomainError):
    """La compra no se puede representar: un estado imposible, no un dato que no cuadra."""

    slug = "compra-no-valida"
