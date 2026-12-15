"""Lo común al catálogo: el concepto de la cuenta y el nombre repetido entre los activos."""

from dataclasses import dataclass, field

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.billing.money import Money
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId


class CatalogItemNotFoundError(ApplicationError):
    """El concepto no existe en la cuenta, o es de otra (RN-10): no se distingue."""

    slug = "concepto-no-encontrado"


class DuplicateConceptError(ApplicationError):
    """Ya hay un concepto activo con ese nombre (§9.2): se elige otro o se edita el que hay."""

    slug = "concepto-repetido"


@dataclass(frozen=True, slots=True, kw_only=True)
class CatalogItemInput:
    concept: str = field(repr=False)
    unit: str
    reference_price: Money | None
    is_material: bool = False


async def own_item(uow: UnitOfWork, item_id: CatalogItemId) -> CatalogItem:
    item = await uow.catalog.get(item_id)
    if item is None:
        raise CatalogItemNotFoundError("El concepto no existe.")
    return item


async def require_unique_concept(
    uow: UnitOfWork, concept: str, *, except_id: CatalogItemId | None = None
) -> None:
    same = [item for item in await uow.catalog.active_with_concept(concept) if item.id != except_id]
    if same:
        raise DuplicateConceptError("Ya tienes un concepto con este nombre.")
