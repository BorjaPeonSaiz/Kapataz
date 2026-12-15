"""Sugerencias del catálogo desde el histórico (RF-CF-02, RN-07, D9; ``docs/07`` §9.4).

- **Qué se sugiere:** los conceptos que más se repiten en lo facturado de la
  ventana de P2 y que aún no están en el catálogo (``concepts.frequent_concepts``),
  con el precio que propondría el editor para ese concepto y esa unidad: la
  mediana sin atípicos, su rango, sus muestras y las excluidas
  (``prices.samples``). Solo los que tienen al menos 3 muestras que cuentan
  (RN-07). Solo documentos aprobados (RN-08): si se excluye uno, la
  sugerencia se recalcula en la siguiente consulta, porque no se guarda.
- **Aceptar** crea el concepto con ``origin = history`` y el precio de ese
  momento, que vuelve a calcular el servidor: la pantalla solo manda el
  concepto y la unidad, nunca una cifra. Nada entra en el catálogo sin que
  el usuario lo acepte (``docs/07``, decisión 14).
- **Descartar** guarda el concepto y la unidad en la cuenta para que la
  sugerencia no vuelva (``docs/07`` §9.4). No impide añadir el concepto a
  mano. Descartar dos veces deja lo mismo.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final
from uuid import UUID, uuid4

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.subscriptions import SubscriptionPort
from kapataz.application.use_cases.catalog.common import require_unique_concept
from kapataz.application.use_cases.documents.common import require_active_subscription
from kapataz.application.use_cases.prices.samples import (
    concept_samples,
    price_point,
    require_unit_text,
    today_in_spain,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.catalog.concepts import ConceptLine, DismissedSuggestion, frequent_concepts
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId, CatalogItemOrigin
from kapataz.domain.catalog.price_proposal import sample_window_start
from kapataz.domain.catalog.usual_price import UsualPrice, usual_price
from kapataz.domain.clock import Clock

# Las que caben en el desplegable sin que deje de ser una sugerencia.
MAX_SUGGESTIONS: Final = 20
# Líneas facturadas que se leen para buscar conceptos frecuentes: las más
# recientes de la ventana. Un autónomo factura unos cientos de líneas al año.
SUGGESTION_SCAN_LIMIT: Final = 5000
# Un catálogo de oficio tiene decenas o cientos de conceptos.
_CATALOG_LIMIT: Final = 500
# Los descartes se hacen de uno en uno y a mano: el tope solo acota la consulta.
_DISMISSED_LIMIT: Final = 5000


class CatalogSuggestionUnavailableError(ApplicationError):
    """El concepto ya no tiene muestras suficientes para sugerir un precio (RN-07)."""

    slug = "sugerencia-no-disponible"


@dataclass(frozen=True, slots=True, kw_only=True)
class CatalogSuggestion:
    """Un concepto para el catálogo, con el precio y el respaldo que se enseñan.

    ``unit`` es None si ninguna línea la trae: la elige el usuario al aceptar.
    """

    concept: str = field(repr=False)
    unit: str | None = field(repr=False)
    usual: UsualPrice


class ListCatalogSuggestions:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def execute(self, tenant_id: TenantId) -> tuple[CatalogSuggestion, ...]:
        today = today_in_spain(self._clock)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            lines = await uow.billing_queries.priced_lines(
                since=sample_window_start(today), limit=SUGGESTION_SCAN_LIMIT
            )
            catalog = (
                *await uow.catalog.list_items(archived=False, search=None, limit=_CATALOG_LIMIT),
                *await uow.catalog.list_items(archived=True, search=None, limit=_CATALOG_LIMIT),
            )
            dismissed = await uow.catalog.dismissed_suggestions(limit=_DISMISSED_LIMIT)
            candidates = frequent_concepts(
                (
                    ConceptLine(description=line.description, point=price_point(line))
                    for line in lines
                ),
                today=today,
                catalog=catalog,
                limit=MAX_SUGGESTIONS,
                dismissed=dismissed,
            )
            suggestions: list[CatalogSuggestion] = []
            for candidate in candidates:
                # El mismo precio que daría el editor con ese concepto y esa unidad.
                samples = await concept_samples(
                    uow, candidate.concept, unit=candidate.unit, today=today
                )
                usual = usual_price([point.unit_price for point in samples.points])
                if usual is not None and usual.is_reliable:
                    suggestion = CatalogSuggestion(
                        concept=candidate.concept, unit=candidate.unit, usual=usual
                    )
                    suggestions.append(suggestion)
        return tuple(suggestions)


class AcceptCatalogSuggestion:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subscriptions: SubscriptionPort,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions
        self._new_id = new_id

    async def execute(self, tenant_id: TenantId, *, concept: str, unit: str) -> CatalogItem:
        """Añade el concepto con el precio habitual de ahora, o 409 si ya no lo hay."""
        await require_active_subscription(self._subscriptions, tenant_id)
        today = today_in_spain(self._clock)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await require_unique_concept(uow, concept)
            samples = await concept_samples(uow, concept, unit=unit, today=today)
            usual = usual_price([point.unit_price for point in samples.points])
            if usual is None or not usual.is_reliable:
                msg = "Ya no hay muestras suficientes para proponer un precio."
                raise CatalogSuggestionUnavailableError(msg)
            item = CatalogItem(
                id=CatalogItemId(self._new_id()),
                tenant_id=tenant_id,
                concept=concept,
                unit=unit,
                reference_price=usual.median,
                origin=CatalogItemOrigin.HISTORY,
                is_material=False,
                created_at=self._clock.now(),
            )
            await uow.catalog.add(item)
            await uow.commit()
        return item


class DismissCatalogSuggestion:
    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Clock, subscriptions: SubscriptionPort
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subscriptions = subscriptions

    async def execute(self, tenant_id: TenantId, *, concept: str, unit: str | None) -> None:
        await require_active_subscription(self._subscriptions, tenant_id)
        require_unit_text(unit)
        suggestion = DismissedSuggestion.of(concept, unit)
        async with self._uow_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.catalog.dismiss_suggestion(tenant_id, suggestion, at=self._clock.now())
            await uow.commit()
