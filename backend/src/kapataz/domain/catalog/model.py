"""Entidad CatalogItem: concepto facturable genérico («punto de luz», RF-CF-02)."""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import NewType, Self
from uuid import UUID

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import Money
from kapataz.domain.clock import Clock
from kapataz.domain.errors import DomainError
from kapataz.domain.text import is_trimmed_text

CatalogItemId = NewType("CatalogItemId", UUID)

MAX_CONCEPT_LENGTH = 200
MAX_UNIT_LENGTH = 20
# Un catálogo de oficio tiene decenas o cientos de conceptos: se lee entero.
MAX_CATALOG_ITEMS = 500


def is_unit_text(value: str) -> bool:
    """Si ``value`` vale como unidad de una línea («ud», «m2», «h»)."""
    return is_trimmed_text(value, MAX_UNIT_LENGTH) and value.isprintable()


class InvalidCatalogItemError(DomainError):
    slug = "concepto-no-valido"


class CatalogItemOrigin(StrEnum):
    """De dónde sale el concepto: lo creó el usuario o salió del histórico (RF-CF-02)."""

    MANUAL = "manual"
    HISTORY = "history"


@dataclass(frozen=True, slots=True, kw_only=True)
class CatalogItem:
    """Concepto con unidad y precio de referencia opcional.

    ``is_material`` es la marca por defecto de las líneas que salen de este
    concepto, para el límite del 40 % (RN-F-13); la línea la puede cambiar.

    Archivar no borra (``docs/07`` §9.3): el concepto deja de proponerse en el
    editor y al agente, y los presupuestos que lo citan siguen citándolo.
    """

    id: CatalogItemId
    tenant_id: TenantId
    concept: str
    unit: str
    reference_price: Money | None
    origin: CatalogItemOrigin
    is_material: bool
    created_at: datetime
    archived_at: datetime | None = None

    def __post_init__(self) -> None:
        for value, limit in ((self.concept, MAX_CONCEPT_LENGTH), (self.unit, MAX_UNIT_LENGTH)):
            if not is_trimmed_text(value, limit):
                raise InvalidCatalogItemError("Concepto o unidad vacíos o demasiado largos.")
        if self.reference_price is not None and not self.reference_price.is_positive():
            raise InvalidCatalogItemError("El precio de referencia es mayor que cero.")
        if self.created_at.tzinfo is None:
            raise InvalidCatalogItemError("La fecha de alta debe llevar zona horaria.")
        if self.archived_at is not None and self.archived_at.tzinfo is None:
            raise InvalidCatalogItemError("La fecha de archivo debe llevar zona horaria.")

    @property
    def is_active(self) -> bool:
        """Si se propone en el editor y al agente (``propose_price`` solo recibe activos)."""
        return self.archived_at is None

    def archive(self, *, clock: Clock) -> Self:
        if not self.is_active:
            return self
        return replace(self, archived_at=clock.now())

    def restore(self) -> Self:
        return replace(self, archived_at=None)
