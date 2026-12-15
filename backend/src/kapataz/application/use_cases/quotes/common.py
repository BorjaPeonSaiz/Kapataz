"""Lo común a los casos de uso de presupuestos (RF-PR-01 a RF-PR-08, ADR-034, ADR-035).

- **Carga para cambiar** (``quote_for_change``): el presupuesto de la cuenta
  y el ``lock_version`` que trae la pantalla. Uno de otra cuenta no existe
  (404, RN-10); uno guardado después de abrirlo, 409.
- **Contenido de una versión** (``build_version``): las líneas que manda la
  pantalla sobre las que ya había. Una línea que sigue conserva su origen
  si su precio no cambia y, si cambia, pasa a precio a mano con la propuesta
  sustituida (``QuoteLine.reprice``). Una línea nueva que sale del catálogo
  cita el concepto si lleva su precio de referencia. Una línea que pide «usar
  la propuesta» (``use_proposal``) toma el precio y el origen que calcula el
  servidor con la regla de ADR-023 (``prices.propose_quote_lines``): la
  pantalla nunca manda la mediana ni su rango, así que no se pueden falsear.
- **Registro** (``record_event``): cada operación añade su evento en la
  misma transacción (ADR-035), solo con ids y números.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from uuid import UUID

from kapataz.application.errors import ApplicationError
from kapataz.application.ports.persistence import UnitOfWork
from kapataz.application.use_cases.documents.common import CustomerNotFoundError
from kapataz.application.use_cases.prices.propose_quote_lines import (
    LineCatalogItemNotFoundError,
    LinePriceProposal,
    LinePriceRequest,
    SimilarQuoteLine,
    propose_line_prices,
)
from kapataz.application.use_cases.prices.samples import today_in_spain
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.model import (
    AuditActor,
    AuditDetail,
    AuditEvent,
    AuditEventId,
    AuditEventType,
)
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.errors import QuoteNotFoundError
from kapataz.domain.billing.ids import QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.quote import (
    DEFAULT_VALIDITY_DAYS,
    PriceReferenceKind,
    PriceSource,
    Quote,
    QuoteLine,
    QuoteVersion,
)
from kapataz.domain.catalog.model import CatalogItemId
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId

# Líneas de una versión: las que caben en una pantalla de edición y en el PDF
# sin que el presupuesto deje de ser un presupuesto.
MAX_QUOTE_LINES = 200


class QuoteLineNotFoundError(ApplicationError):
    """La pantalla cita una línea que la versión no tiene (otra pestaña la quitó)."""

    slug = "linea-no-encontrada"


class QuoteVersionNotFoundError(ApplicationError):
    """El presupuesto no tiene esa versión (o el presupuesto no existe en la cuenta)."""

    slug = "version-no-encontrada"


class CatalogItemNotFoundError(ApplicationError):
    """El concepto no existe en la cuenta, o es de otra (RN-10): no se distingue."""

    slug = "concepto-no-encontrado"


class TooManyQuoteLinesError(ApplicationError):
    slug = "demasiadas-lineas"


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteLineInput:
    """Una línea tal como la manda la pantalla.

    ``id`` es el de una línea que ya está en la versión, o None si es nueva.
    ``catalog_item_id``, solo en una nueva, dice de qué concepto sale.
    ``use_proposal`` pide el precio que propone el servidor (ADR-023), en una
    nueva o en una que ya está; entonces ``unit_price`` no se manda y
    ``catalog_item_id`` es el concepto que se tiene en cuenta, si se elige.
    ``similar_quote`` es la línea del presupuesto parecido que el usuario pidió
    al agente (P1); la pantalla no la manda.
    """

    id: QuoteLineId | None
    description: str = field(repr=False)
    quantity: Quantity
    unit: str | None
    unit_price: Money | None
    discount: Percentage | None = None
    is_material: bool = False
    outside_works: bool = False
    catalog_item_id: CatalogItemId | None = None
    use_proposal: bool = False
    similar_quote: SimilarQuoteLine | None = None

    def __post_init__(self) -> None:
        if self.similar_quote is not None and not self.use_proposal:
            msg = "Un presupuesto parecido solo cuenta al pedir la propuesta del servidor."
            raise ValueError(msg)
        if self.use_proposal and self.unit_price is not None:
            # El precio propuesto lo pone el servidor: dos precios serían ambiguos.
            msg = "Con la propuesta del servidor, la línea no trae precio."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteDraftInput:
    """El contenido editable de un borrador (``docs/07`` §2, «Editor»)."""

    subject: str | None = field(default=None, repr=False)
    conditions: str | None = field(default=None, repr=False)
    validity_days: int = DEFAULT_VALIDITY_DAYS
    recipient_type: RecipientType | None = None
    dwelling_over_two_years: bool | None = None
    lines: tuple[QuoteLineInput, ...] = ()


@dataclass(frozen=True, slots=True)
class QuoteView:
    """Un presupuesto con lo que la pantalla enseña de fuera de él.

    ``referenced_numbers``: el número de los presupuestos de la app que citan
    sus líneas como presupuesto parecido (RN-06).
    """

    quote: Quote
    customer_name: str = field(repr=False)
    referenced_numbers: Mapping[QuoteId, DocumentNumber]


async def quote_for_change(uow: UnitOfWork, quote_id: QuoteId, lock_version: int) -> Quote:
    """El presupuesto de la cuenta con el ``lock_version`` que leyó la pantalla."""
    quote = await own_quote(uow, quote_id)
    quote.ensure_lock_version(lock_version)
    return quote


async def own_quote(uow: UnitOfWork, quote_id: QuoteId) -> Quote:
    quote = await uow.quotes.get(quote_id)
    if quote is None:
        raise QuoteNotFoundError("El presupuesto no existe.")
    return quote


async def quote_view(uow: UnitOfWork, quote: Quote) -> QuoteView:
    customer = await uow.customers.get(quote.customer_id)
    if customer is None:  # pragma: no cover - la clave foránea compuesta lo impide
        raise QuoteNotFoundError("El presupuesto no existe.")
    cited = {
        QuoteId(source.reference_id)
        for version in quote.versions
        for line in version.lines
        for source in _sources(line)
        if source.reference_kind is PriceReferenceKind.QUOTE and source.reference_id is not None
    }
    numbers = await uow.quotes.numbers_of(cited) if cited else {}
    return QuoteView(quote=quote, customer_name=customer.name, referenced_numbers=numbers)


def _sources(line: QuoteLine) -> tuple[PriceSource, ...]:
    if line.replaced_proposal is None:
        return (line.price_source,)
    return (line.price_source, line.replaced_proposal.source)


async def require_customer(uow: UnitOfWork, customer_id: CustomerId) -> None:
    """El cliente existe en la cuenta; el de otra no existe (mismo error que en la ingesta)."""
    if await uow.customers.get(customer_id) is None:
        raise CustomerNotFoundError("El cliente no existe.")


async def build_version(
    uow: UnitOfWork,
    *,
    previous: QuoteVersion | None,
    version_id: QuoteVersionId,
    number: int,
    data: QuoteDraftInput,
    clock: Clock,
    new_line_id: Callable[[], UUID],
) -> QuoteVersion:
    """La versión ``number`` con el contenido de ``data`` sobre las líneas de ``previous``.

    Con ``previous`` y el mismo ``version_id`` es la misma versión reescrita
    (un borrador): conserva su fecha de alta.
    """
    if len(data.lines) > MAX_QUOTE_LINES:
        msg = f"Un presupuesto tiene como mucho {MAX_QUOTE_LINES} líneas."
        raise TooManyQuoteLinesError(msg)
    existing = {line.id: line for line in previous.lines} if previous is not None else {}
    proposals = iter(await _proposals(uow, data.lines, clock))
    lines = [
        await _line(
            uow, existing, line, new_line_id, next(proposals) if line.use_proposal else None
        )
        for line in data.lines
    ]
    same_version = previous is not None and previous.id == version_id
    return QuoteVersion(
        id=version_id,
        version=number,
        lines=tuple(lines),
        recipient_type=data.recipient_type,
        dwelling_over_two_years=data.dwelling_over_two_years,
        valid_until=None,
        created_at=previous.created_at if same_version and previous else clock.now(),
        subject=data.subject,
        conditions=data.conditions,
        validity_days=data.validity_days,
    )


async def _proposals(
    uow: UnitOfWork, lines: Sequence[QuoteLineInput], clock: Clock
) -> tuple[LinePriceProposal, ...]:
    """Las propuestas de las líneas que la piden, en una sola pasada por el catálogo."""
    requests = [
        LinePriceRequest(
            description=line.description,
            unit=line.unit,
            catalog_item_id=line.catalog_item_id,
            similar_quote=line.similar_quote,
        )
        for line in lines
        if line.use_proposal
    ]
    if not requests:
        return ()
    return await propose_line_prices(uow, requests, today=today_in_spain(clock))


async def _line(
    uow: UnitOfWork,
    existing: Mapping[QuoteLineId, QuoteLine],
    data: QuoteLineInput,
    new_line_id: Callable[[], UUID],
    proposed: LinePriceProposal | None,
) -> QuoteLine:
    current = None
    if data.id is not None:
        current = existing.get(data.id)
        if current is None:
            raise QuoteLineNotFoundError("La línea ya no está en el presupuesto.")
    if proposed is not None:
        # La propuesta sustituye lo que hubiera, también el rastro de un cambio a mano.
        return QuoteLine(
            id=current.id if current is not None else QuoteLineId(new_line_id()),
            description=data.description,
            quantity=data.quantity,
            unit_price=proposed.proposal.unit_price,
            price_source=proposed.proposal.source,
            unit=data.unit,
            discount=data.discount,
            is_material=data.is_material,
            outside_works=data.outside_works,
        )
    if current is not None:
        # El precio, por ``reprice``: el mismo deja el origen; otro lo pasa a mano.
        return replace(
            current.reprice(data.unit_price),
            description=data.description,
            quantity=data.quantity,
            unit=data.unit,
            discount=data.discount,
            is_material=data.is_material,
            outside_works=data.outside_works,
        )
    start = await _proposed_start(uow, data, QuoteLineId(new_line_id()))
    return replace(
        start.reprice(data.unit_price),
        description=data.description,
        quantity=data.quantity,
        unit=data.unit,
        discount=data.discount,
        is_material=data.is_material,
        outside_works=data.outside_works,
    )


async def _proposed_start(uow: UnitOfWork, data: QuoteLineInput, line_id: QuoteLineId) -> QuoteLine:
    """Una línea nueva como la propone la app, antes de los cambios del usuario.

    Del catálogo, con su precio de referencia y citándolo; si no, sin precio.
    """
    if data.catalog_item_id is None:
        return QuoteLine(
            id=line_id,
            description=data.description,
            quantity=data.quantity,
            unit_price=None,
            price_source=PriceSource.none(),
        )
    item = await uow.catalog.get(data.catalog_item_id)
    if item is None:
        raise LineCatalogItemNotFoundError("El concepto de la línea no existe.")
    price = item.reference_price
    return QuoteLine(
        id=line_id,
        description=data.description,
        quantity=data.quantity,
        unit_price=price,
        price_source=PriceSource.none() if price is None else PriceSource.catalog(item.id),
    )


def with_new_ids(
    lines: Sequence[QuoteLine], new_line_id: Callable[[], UUID]
) -> tuple[QuoteLine, ...]:
    return tuple(replace(line, id=QuoteLineId(new_line_id())) for line in lines)


async def record_event(
    uow: UnitOfWork,
    *,
    tenant_id: TenantId,
    user_id: UserId | None,
    event_type: AuditEventType,
    quote: Quote,
    clock: Clock,
    new_id: Callable[[], UUID],
    details: Mapping[str, AuditDetail] | None = None,
    actor: AuditActor = AuditActor.USER,
) -> None:
    """Añade el evento de ``quote`` a la transacción del cambio (ADR-035)."""
    event = AuditEvent.record(
        id=AuditEventId(new_id()),
        tenant_id=tenant_id,
        actor=actor,
        user_id=user_id,
        event_type=event_type,
        subject_id=quote.id,
        details=details,
        clock=clock,
    )
    await uow.audit_events.add(event)
