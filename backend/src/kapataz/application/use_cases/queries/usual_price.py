"""``precio_habitual(concepto)``: lo que suele cobrar el profesional por un concepto (RN-07).

Las muestras son las líneas facturadas cuyo concepto tiene todas las palabras
pedidas: de facturas emitidas ordinarias y del histórico aprobado (RN-08).
El precio sale de ``domain.catalog.usual_price`` (mediana sin atípicos por
MAD, provisional hasta ADR-023) y va con su número de muestras, su rango y
las facturas de las que sale (RF-CO-03, RN-06).
"""

from dataclasses import dataclass, field
from typing import Final

from kapataz.application.ports.billing_queries import MAX_CUSTOMER_SEARCH_LENGTH, SourceRef
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Quantity
from kapataz.domain.catalog.usual_price import UsualPrice, outliers, usual_price

# Muestras más recientes que se usan: un concepto muy repetido no carga años de líneas.
MAX_PRICE_SAMPLES: Final = 200
# Muestras que se citan, de la más reciente a la más antigua.
MAX_CITED_SAMPLES: Final = 20
MAX_CONCEPT_LENGTH: Final = MAX_CUSTOMER_SEARCH_LENGTH


@dataclass(frozen=True, slots=True, kw_only=True)
class UsualPriceSample:
    """Una línea que cuenta (o que se excluyó por atípica) y el documento del que sale."""

    ref: SourceRef
    description: str = field(repr=False)
    unit_price: Money
    quantity: Quantity | None
    unit: str | None = field(repr=False)
    outlier: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class UsualPriceResult:
    """``price`` es None sin muestras (RF-CO-06); con menos de 3, ``is_reliable`` es falso."""

    price: UsualPrice | None
    samples: tuple[UsualPriceSample, ...]
    samples_truncated: bool
    # Si se llegó a ``MAX_PRICE_SAMPLES``: hay líneas más antiguas que no cuentan.
    capped: bool


class GetUsualPrice:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def execute(self, tenant_id: TenantId, concept: str) -> UsualPriceResult:
        wanted = " ".join(concept.split())
        if not 1 <= len(wanted) <= MAX_CONCEPT_LENGTH:
            msg = f"El concepto tiene de 1 a {MAX_CONCEPT_LENGTH} caracteres."
            raise ValueError(msg)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            samples = await uow.billing_queries.price_samples(wanted, limit=MAX_PRICE_SAMPLES)
        prices = [sample.unit_price for sample in samples]
        flags = outliers(prices)
        cited = tuple(
            UsualPriceSample(
                ref=sample.ref,
                description=sample.description,
                unit_price=sample.unit_price,
                quantity=sample.quantity,
                unit=sample.unit,
                outlier=outlier,
            )
            for sample, outlier in zip(samples[:MAX_CITED_SAMPLES], flags, strict=False)
        )
        return UsualPriceResult(
            price=usual_price(prices),
            samples=cited,
            samples_truncated=len(samples) > MAX_CITED_SAMPLES,
            capped=len(samples) >= MAX_PRICE_SAMPLES,
        )
