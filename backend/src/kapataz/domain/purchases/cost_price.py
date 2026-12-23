"""Precio de coste: el último de cada proveedor y unidad (RF-CM-04, RN-15, ADR-036 D5).

Sin mediana: interesa lo que cuesta hoy, no lo que costaba de media. Por cada
proveedor y unidad, el precio unitario de la línea más reciente por fecha del
documento; a igual fecha, la del último confirmado. Es sin IVA y con el
descuento de la línea aplicado (ADR-036, «Decisiones de la fase 1», 3).

Qué líneas son «el mismo concepto» lo decide la consulta (las que contienen
todas las palabras pedidas, o la referencia exacta), como en el precio
habitual; aquí solo se elige el último entre las que encontró.

No se guarda: se calcula al consultar, así que excluir un documento lo retira
en la misma transacción (RN-08). Es interno (RN-15): ningún documento para el
cliente lo recibe.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime

from kapataz.domain.billing.money import Money
from kapataz.domain.purchases.ids import PurchaseDocumentId, SupplierId
from kapataz.domain.purchases.model import CostPriceKind, PurchaseDocument, PurchaseLine


@dataclass(frozen=True, slots=True, kw_only=True)
class CostPrice:
    """El precio unitario neto de una línea de compra, con lo que hace falta para citarlo."""

    supplier_id: SupplierId
    unit: str | None
    unit_price: Money
    kind: CostPriceKind
    issue_date: date
    approved_at: datetime
    purchase_document_id: PurchaseDocumentId
    line_position: int


def net_unit_price(line: PurchaseLine) -> Money | None:
    """Precio unitario sin IVA y con el descuento aplicado, o None si la línea no lo trae.

    Sin precio impreso, se deduce del importe y la cantidad, que ya son netos.
    Un albarán sin valorar no tiene ninguno de los dos.
    """
    if line.unit_price is not None:
        if line.discount is None:
            return line.unit_price
        return Money.round(line.unit_price.as_fraction() * (1 - line.discount.as_fraction()))
    if line.amount is not None and line.quantity is not None:
        return Money.round(line.amount.as_fraction() / line.quantity.as_fraction())
    return None


def cost_prices_of(document: PurchaseDocument) -> tuple[CostPrice, ...]:
    """Un precio por cada línea del documento que lo trae, en el orden de las líneas."""
    prices: list[CostPrice] = []
    for position, line in enumerate(document.lines):
        price = net_unit_price(line)
        if price is None:
            continue
        prices.append(
            CostPrice(
                supplier_id=document.supplier_id,
                unit=line.unit,
                unit_price=price,
                kind=document.kind.cost_price_kind,
                issue_date=document.issue_date,
                approved_at=document.approved_at,
                purchase_document_id=document.id,
                line_position=position,
            )
        )
    return tuple(prices)


def latest_cost_prices(candidates: Iterable[CostPrice]) -> tuple[CostPrice, ...]:
    """El último precio de cada proveedor y unidad, del más reciente al más antiguo.

    El documento y la posición solo desempatan para que el resultado no
    dependa del orden de llegada.
    """
    latest: dict[tuple[SupplierId, str | None], CostPrice] = {}
    for candidate in candidates:
        key = (candidate.supplier_id, candidate.unit)
        current = latest.get(key)
        if current is None or _recency(candidate) > _recency(current):
            latest[key] = candidate
    return tuple(sorted(latest.values(), key=_recency, reverse=True))


def _recency(price: CostPrice) -> tuple[date, datetime, str, int]:
    return (
        price.issue_date,
        price.approved_at,
        str(price.purchase_document_id),
        price.line_position,
    )
