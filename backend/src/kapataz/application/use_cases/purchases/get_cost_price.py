"""``precio_de_coste(concepto, proveedor_id?)``: a cuánto se compra algo (RF-CM-04, RN-15).

Primero, las líneas con esa referencia de artículo exacta; si no hay ninguna,
las que tienen todas las palabras del concepto. De ellas, el último precio de
cada proveedor y unidad (``domain.purchases.cost_price``), sin IVA y con el
descuento aplicado, con su fecha, si es pagado u oferta, y su documento.

Es interno: solo lo reciben las herramientas de lectura del agente, y el
contrato de import-linter impide que llegue a un documento para el cliente.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Final

from kapataz.application.ports.billing_queries import MAX_SEARCH_TEXT_LENGTH
from kapataz.application.ports.purchase_queries import PurchaseLineMatch, PurchaseRef
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.application.use_cases.purchases.common import require_supplier
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.catalog.units import normalize_unit
from kapataz.domain.purchases.cost_price import CostPrice, latest_cost_prices
from kapataz.domain.purchases.ids import SupplierId

MAX_CONCEPT_LENGTH: Final = MAX_SEARCH_TEXT_LENGTH
# Líneas que se miran, de la más reciente a la más antigua: el último precio de
# un proveedor solo queda fuera si hay más de estas compradas después.
MAX_COST_LINES: Final = 500
# Precios que se enseñan: uno por proveedor y unidad.
MAX_COST_PRICES: Final = 20


@dataclass(frozen=True, slots=True, kw_only=True)
class CostPriceItem:
    """El último precio de un proveedor en una unidad, y la línea de la que sale."""

    ref: PurchaseRef
    supplier_id: SupplierId
    supplier_name: str = field(repr=False)
    description: str = field(repr=False)
    item_reference: str | None = field(repr=False)
    price: CostPrice
    # Si de ese proveedor y unidad hay otro artículo con esas palabras («cable» de
    # 1,5 y de 2,5): este es solo el último comprado.
    has_other_items: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class CostPriceResult:
    """Del más reciente al más antiguo; vacío si no se ha comprado (RF-CO-06)."""

    prices: tuple[CostPriceItem, ...]
    # Si hay más líneas de las que se miran o más precios de los que se enseñan.
    truncated: bool


class GetCostPrice:
    def __init__(self, uow_factory: PurchaseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(
        self, tenant_id: TenantId, concept: str, *, supplier_id: SupplierId | None = None
    ) -> CostPriceResult:
        wanted = " ".join(concept.split())
        if not 1 <= len(wanted) <= MAX_CONCEPT_LENGTH:
            msg = f"El concepto tiene de 1 a {MAX_CONCEPT_LENGTH} caracteres."
            raise ValueError(msg)
        limit = MAX_COST_LINES + 1
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await require_supplier(uow, supplier_id)
            queries = uow.purchase_queries
            found = await queries.lines_by_reference(wanted, supplier_id=supplier_id, limit=limit)
            if not found:
                found = await queries.lines_by_concept(wanted, supplier_id=supplier_id, limit=limit)
        return _result(found)


def _result(found: tuple[PurchaseLineMatch, ...]) -> CostPriceResult:
    lines = {
        (match.ref.purchase_id, match.position): (match, price)
        for match in found[:MAX_COST_LINES]
        if (price := match.cost_price) is not None
    }
    latest = latest_cost_prices(price for _, price in lines.values())
    items_of: dict[tuple[SupplierId, str | None], set[str]] = defaultdict(set)
    for match, price in lines.values():
        items_of[_group(price)].add(" ".join(match.line.description.casefold().split()))
    items = []
    for price in latest[:MAX_COST_PRICES]:
        match, _ = lines[price.purchase_document_id, price.line_position]
        items.append(
            CostPriceItem(
                ref=match.ref,
                supplier_id=match.supplier_id,
                supplier_name=match.supplier_name,
                description=match.line.description,
                item_reference=match.line.item_reference,
                price=price,
                has_other_items=len(items_of[_group(price)]) > 1,
            )
        )
    return CostPriceResult(
        prices=tuple(items),
        truncated=len(found) > MAX_COST_LINES or len(latest) > MAX_COST_PRICES,
    )


def _group(price: CostPrice) -> tuple[SupplierId, str | None]:
    """El proveedor y la unidad: de cada uno se enseña un precio (ADR-036, D5)."""
    return price.supplier_id, normalize_unit(price.unit)
