"""Proveedor de una cuenta, aparte de los clientes (RF-CM-02, ADR-036).

El mismo NIF puede ser cliente y proveedor: son registros distintos. A
diferencia del cliente, el NIF de un proveedor puede ser extranjero, porque no
se le emite nada: una tienda de otro país de la UE factura con su NIF-IVA.
"""

from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Final, Self

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.customers.errors import InvalidTaxIdError
from kapataz.domain.customers.model import is_valid_address
from kapataz.domain.customers.tax_id import TaxId, domestic_tax_id, eu_vat_country
from kapataz.domain.documents.extraction import is_printed_tax_id
from kapataz.domain.errors import DataModifiedError
from kapataz.domain.purchases.errors import InvalidSupplierError, InvalidSupplierMergeError
from kapataz.domain.purchases.ids import SupplierId
from kapataz.domain.redaction import masked_repr, name_repr, redacted_tax_id
from kapataz.domain.text import is_trimmed_text

SPAIN: Final = "ES"


class SupplierTaxIdType(StrEnum):
    """Tipo del identificador, como ``tax_id_type`` de ``customers``."""

    SPANISH_NIF = "nif"
    EU_VAT_NUMBER = "nif_iva"
    OTHER = "otro"


@dataclass(frozen=True, slots=True)
class SupplierTaxId:
    """Identificador fiscal de un proveedor, normalizado.

    Un NIF español válido es ``nif`` de España; uno con el prefijo de otro
    Estado de la UE, ``nif_iva`` de ese país; cualquier otro, ``otro``, sin
    país (un NIF mal impreso o de fuera de la UE). No se valida el control de
    un NIF-IVA extranjero: no se le emite nada y solo sirve para deduplicar.
    El NIF-IVA español va sin su «ES» (``domestic_tax_id``): es el mismo NIF.
    """

    value: str
    type: SupplierTaxIdType = field(init=False, compare=False)
    country: str | None = field(init=False, compare=False)

    def __post_init__(self) -> None:
        if not is_printed_tax_id(self.value) or domestic_tax_id(self.value) != self.value:
            raise InvalidSupplierError("El NIF del proveedor va normalizado.")
        kind, country = _classify(self.value)
        object.__setattr__(self, "type", kind)
        object.__setattr__(self, "country", country)

    @classmethod
    def from_printed(cls, printed: str) -> Self | None:
        """El NIF impreso como identificador del proveedor, o None si no lo parece."""
        value = domestic_tax_id(printed)
        return cls(value) if is_printed_tax_id(value) else None

    @classmethod
    def parse(cls, raw: str) -> Self:
        """El NIF que escribe el usuario. Lanza ``InvalidTaxIdError`` si no lo parece."""
        parsed = cls.from_printed(raw)
        if parsed is None:
            raise InvalidTaxIdError("El NIF del proveedor solo lleva letras y cifras.")
        return parsed

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        return f"SupplierTaxId('{redacted_tax_id(self.value)}')"


def _classify(value: str) -> tuple[SupplierTaxIdType, str | None]:
    if TaxId.from_printed(value) is not None:
        return SupplierTaxIdType.SPANISH_NIF, SPAIN
    country = eu_vat_country(value)
    if country is not None:
        return SupplierTaxIdType.EU_VAT_NUMBER, country
    return SupplierTaxIdType.OTHER, None


@dataclass(frozen=True, slots=True)
class Supplier:
    """Proveedor de una cuenta. Se crea al confirmar una compra (RF-CM-02).

    Después se puede corregir, fusionar con otro y, sin compras, borrar.

    NIF y domicilio son opcionales: una factura de proveedor puede no traer el
    domicilio, y un albarán, ni el NIF. El nombre tiene el límite del de un
    cliente, porque se deduplican igual (RF-IN-08).
    """

    id: SupplierId
    tenant_id: TenantId
    name: str
    tax_id: SupplierTaxId | None
    address: str | None
    created_at: datetime
    # Bloqueo optimista al editarlo, como ``Customer.lock_version``.
    lock_version: int = 0

    def __post_init__(self) -> None:
        if not is_trimmed_text(self.name, MAX_PARTY_NAME_LENGTH):
            msg = (
                "El nombre del proveedor no puede estar vacío ni tener espacios en los bordes, "
                f"y admite {MAX_PARTY_NAME_LENGTH} caracteres."
            )
            raise InvalidSupplierError(msg)
        if self.address is not None and not is_valid_address(self.address):
            raise InvalidSupplierError("El domicilio del proveedor no es válido.")
        if self.created_at.tzinfo is None:
            raise InvalidSupplierError("La fecha de alta debe llevar zona horaria.")

    def ensure_lock_version(self, expected: int) -> None:
        """Rechaza un cambio hecho sobre una copia antigua (bloqueo optimista)."""
        if expected != self.lock_version:
            raise DataModifiedError("El proveedor ha cambiado desde que lo abriste.")

    def absorb(self, other: Self) -> Self:
        """Este proveedor tras fusionarlo con ``other``, que desaparece.

        Conserva sus datos y solo toma del otro el NIF o el domicilio que le
        falten: sin el NIF, la siguiente compra volvería a crear el duplicado.
        """
        if other.id == self.id:
            raise InvalidSupplierMergeError("Un proveedor no se fusiona consigo mismo.")
        if other.tenant_id != self.tenant_id:
            raise InvalidSupplierMergeError("Los dos proveedores son de la misma cuenta.")
        return replace(
            self, tax_id=self.tax_id or other.tax_id, address=self.address or other.address
        )

    def __repr__(self) -> str:
        # Muchos proveedores son autónomos: nombre y domicilio son datos personales.
        return masked_repr(self, name=name_repr, address=name_repr)
