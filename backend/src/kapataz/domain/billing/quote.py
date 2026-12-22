"""Agregado Quote con versiones (RF-PR-01 a RF-PR-08, RN-06, RN-07, RN-F-13; ADR-034).

Estados (RF-PR-04): borrador → enviado → aceptado / rechazado / caducado, y
desde aceptado → facturado parcialmente → facturado.

Reglas del ciclo de vida (ADR-034, Borja, 10/12/2026):

- **El número se asigna al crear el borrador** (``create_draft``), no al
  enviar: un presupuesto no es una factura y su serie no tiene que ir sin
  huecos. No cambia nunca, igual que el cliente.
- **Enviar fija la versión.** ``send`` exige los datos para decidir el IVA de
  la obra y todas las líneas con precio (un 0 puesto a propósito vale), y
  guarda la hora del envío (``sent_at``) en la versión. Esa es la fecha del
  presupuesto, y la validez cuenta desde ella (D1 de ``docs/07``). Una
  versión enviada y sus líneas ya no cambian: modificar un enviado crea la
  versión siguiente, en borrador. El envío no se revierte (D2 de ``docs/07``).
- **Versión nueva sin enviar** (D4 de ``docs/07``): mientras exista, la
  enviada no se acepta ni se rechaza. Se envía o se descarta
  (``discard_new_version``), y entonces vuelve la enviada. Descartar una
  versión nueva no borra el presupuesto ni su número (P3).
- **Un borrador puede estar incompleto.** El destinatario y la vivienda
  pueden faltar mientras se edita; los totales lo dicen (``quote_totals``,
  ``vat_pending``) en vez de inventar un tipo de IVA. El tipo nunca se elige
  a mano: lo decide la regla (RN-F-13, D3 de ``docs/07``).
- **Caducar** lo hace la tarea diaria, con el ``Clock`` y la fecha de España.
- **Duplicar** crea un borrador nuevo cuyas líneas citan el presupuesto del
  que salen (RN-06).
"""

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Final, Self
from uuid import UUID

from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.calculation import TaxBreakdown, line_base, tax_breakdown
from kapataz.domain.billing.codes import LineOrigin, RecipientType
from kapataz.domain.billing.errors import (
    InvalidQuoteError,
    InvalidQuoteTransitionError,
    MissingQuoteData,
    QuoteModifiedError,
    QuoteNotEditableError,
    QuoteNotReadyToSendError,
    UnsentQuoteVersionError,
)
from kapataz.domain.billing.ids import QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.line_item import MAX_LINE_DESCRIPTION_LENGTH, LineItem
from kapataz.domain.billing.money import Money, sum_money
from kapataz.domain.billing.numbering import DocumentNumber
from kapataz.domain.billing.party import SentParties
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.tax import TaxRate, VatTreatment
from kapataz.domain.billing.works_vat import (
    MaterialShare,
    WorksVatDecision,
    decide_works_vat,
    material_share,
    requires_dwelling_age,
)
from kapataz.domain.catalog.model import MAX_UNIT_LENGTH, is_unit_text
from kapataz.domain.catalog.usual_price import MIN_SAMPLES, UsualPrice
from kapataz.domain.clock import Clock
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.extraction import is_subject_text
from kapataz.domain.spain_time import spain_date
from kapataz.domain.text import is_trimmed_text

# P9 (Borja, 10/12/2026): validez por defecto hasta que el asistente de primer
# arranque (RF-CF-01) deje fijarla en el perfil del profesional.
DEFAULT_VALIDITY_DAYS: Final = 30
# Un presupuesto de más de un año no es una oferta que el profesional pueda
# mantener: los precios del material cambian antes.
MAX_VALIDITY_DAYS: Final = 365
# Líneas de una versión: las que caben en una pantalla de edición y en el PDF
# sin que el presupuesto deje de ser un presupuesto.
MAX_QUOTE_LINES: Final = 200
# Las condiciones caben en el pie del PDF sin pasar a otra página (RF-PR-06).
MAX_CONDITIONS_LENGTH: Final = 2000


class PriceSourceKind(StrEnum):
    """Origen del precio de una línea (RN-06)."""

    CATALOG = "catalog"
    HISTORY_MEDIAN = "history_median"
    SIMILAR_QUOTE = "similar_quote"
    MANUAL = "manual"
    NONE = "none"


class PriceReferenceKind(StrEnum):
    """Qué cita un precio que sale de un documento concreto (RN-06).

    El catálogo cita un concepto; un presupuesto parecido puede ser uno de la
    app o uno del histórico importado, que viven en tablas distintas (ADR-017).
    Sin esto, ``reference_id`` no diría a qué tabla apunta.
    """

    CATALOG_ITEM = "catalog_item"
    QUOTE = "quote"
    HISTORICAL_QUOTE = "historical_quote"


_REFERENCE_KINDS: Final = {
    PriceSourceKind.CATALOG: frozenset({PriceReferenceKind.CATALOG_ITEM}),
    PriceSourceKind.SIMILAR_QUOTE: frozenset(
        {PriceReferenceKind.QUOTE, PriceReferenceKind.HISTORICAL_QUOTE}
    ),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class PriceSource:
    """De dónde sale un precio: catálogo, mediana del histórico, presupuesto parecido o a mano.

    - El catálogo y un presupuesto parecido citan el documento
      (``reference_id`` y ``reference_kind``). En el catálogo la clase es
      siempre la misma y se puede omitir.
    - La mediana lleva sus muestras y su rango, ya sin atípicos, y cuántas
      muestras se excluyeron por atípicas (RN-07): es lo que la línea enseña
      («mediana de 12 facturas, rango 38-52 €, 1 excluida»).
    """

    kind: PriceSourceKind
    sample_count: int | None = None
    minimum: Money | None = None
    maximum: Money | None = None
    excluded_count: int | None = None
    reference_id: UUID | None = None
    reference_kind: PriceReferenceKind | None = None

    def __post_init__(self) -> None:
        self._check_reference()
        self._check_median()

    def _check_reference(self) -> None:
        allowed = _REFERENCE_KINDS.get(self.kind, frozenset())
        if bool(allowed) != (self.reference_id is not None):
            msg = "Solo el catálogo y un presupuesto parecido, y siempre, se citan."
            raise InvalidQuoteError(msg)
        if self.kind is PriceSourceKind.CATALOG and self.reference_kind is None:
            object.__setattr__(self, "reference_kind", PriceReferenceKind.CATALOG_ITEM)
        if (self.reference_kind is not None) != bool(allowed) or (
            self.reference_kind is not None and self.reference_kind not in allowed
        ):
            raise InvalidQuoteError("La cita del precio no es de la clase de su origen.")

    def _check_median(self) -> None:
        median_fields = (self.sample_count, self.minimum, self.maximum, self.excluded_count)
        is_median = self.kind is PriceSourceKind.HISTORY_MEDIAN
        if any((value is not None) != is_median for value in median_fields):
            msg = "Solo la mediana del histórico, y siempre, lleva sus muestras y su rango."
            raise InvalidQuoteError(msg)
        if self.sample_count is not None and self.sample_count < MIN_SAMPLES:
            msg = f"Con menos de {MIN_SAMPLES} muestras no se propone precio (RN-07)."
            raise InvalidQuoteError(msg)
        low, high = self.minimum, self.maximum
        if low is not None and high is not None and (not low.is_positive() or low > high):
            raise InvalidQuoteError("El rango de la mediana va de un mínimo positivo al máximo.")
        if self.excluded_count is not None and self.excluded_count < 0:
            raise InvalidQuoteError("Las muestras excluidas se cuentan desde cero.")

    @classmethod
    def manual(cls) -> Self:
        return cls(kind=PriceSourceKind.MANUAL)

    @classmethod
    def none(cls) -> Self:
        return cls(kind=PriceSourceKind.NONE)

    @classmethod
    def catalog(cls, item_id: UUID) -> Self:
        return cls(kind=PriceSourceKind.CATALOG, reference_id=item_id)

    @classmethod
    def similar_quote(cls, kind: PriceReferenceKind, quote_id: UUID) -> Self:
        return cls(kind=PriceSourceKind.SIMILAR_QUOTE, reference_id=quote_id, reference_kind=kind)

    @classmethod
    def history_median(cls, usual: UsualPrice) -> Self:
        """La mediana como origen; lanza si no hay muestras suficientes (RN-07)."""
        return cls(
            kind=PriceSourceKind.HISTORY_MEDIAN,
            sample_count=usual.sample_count,
            minimum=usual.minimum,
            maximum=usual.maximum,
            excluded_count=usual.excluded_count,
        )


# Orígenes de un precio propuesto por la app: los que se pueden sustituir a mano
# dejando rastro (``ReplacedProposal``).
_PROPOSED_KINDS: Final = frozenset(
    {PriceSourceKind.CATALOG, PriceSourceKind.HISTORY_MEDIAN, PriceSourceKind.SIMILAR_QUOTE}
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ReplacedProposal:
    """El precio que se propuso para una línea, y su origen, antes de cambiarlo a mano.

    Con él la pantalla enseña «Cambiado por ti. Antes: …» (``docs/07`` §5.5).
    Solo lo lleva una línea con precio a mano, y solo guarda un precio
    propuesto (catálogo, mediana o presupuesto parecido): cambiar otra vez un
    precio a mano conserva la propuesta que había antes. El PDF no lo imprime.
    """

    unit_price: Money
    source: PriceSource

    def __post_init__(self) -> None:
        if self.source.kind not in _PROPOSED_KINDS:
            msg = "Solo se guarda un precio propuesto: catálogo, mediana o presupuesto parecido."
            raise InvalidQuoteError(msg)
        if self.unit_price.is_negative():
            raise InvalidQuoteError("Un precio propuesto no es negativo.")
        low, high = self.source.minimum, self.source.maximum
        if low is not None and high is not None and not low <= self.unit_price <= high:
            raise InvalidQuoteError("El precio de la mediana está dentro de su rango (RN-07).")


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteLine:
    """Línea de presupuesto. Puede quedar sin precio si no hay origen (RN-06).

    ``unit`` es la que se imprime («ud», «m2», «h») y la que filtra las
    muestras del precio habitual (``catalog.price_proposal``); puede faltar.
    """

    id: QuoteLineId
    description: str
    quantity: Quantity
    unit_price: Money | None
    price_source: PriceSource
    unit: str | None = None
    discount: Percentage | None = None
    is_material: bool = False
    outside_works: bool = False
    # La propuesta que sustituyó el usuario al poner el precio a mano (``reprice``).
    replaced_proposal: ReplacedProposal | None = None

    def __post_init__(self) -> None:
        if not is_trimmed_text(self.description, MAX_LINE_DESCRIPTION_LENGTH):
            raise InvalidQuoteError("Una línea necesita una descripción válida.")
        if self.unit is not None and not is_unit_text(self.unit):
            msg = f"La unidad no puede estar vacía ni pasar de {MAX_UNIT_LENGTH} caracteres."
            raise InvalidQuoteError(msg)
        if (self.unit_price is None) != (self.price_source.kind is PriceSourceKind.NONE):
            raise InvalidQuoteError("Una línea sin origen de precio queda sin precio (RN-06).")
        source = self.price_source
        if (
            self.unit_price is not None
            and source.minimum is not None
            and source.maximum is not None
            and not source.minimum <= self.unit_price <= source.maximum
        ):
            # Si el precio sale del rango, ya no es la mediana: es un precio a mano.
            raise InvalidQuoteError("El precio de la mediana está dentro de su rango (RN-07).")
        if self.is_material and self.outside_works:
            raise InvalidQuoteError("Una línea fuera de la obra no puede ser material de la obra.")
        if self.replaced_proposal is not None and source.kind is not PriceSourceKind.MANUAL:
            raise InvalidQuoteError("Solo un precio puesto a mano sustituye a uno propuesto.")
        # Una base que pasa del máximo de Money se rechaza al crear la línea.
        _ = self.priced_base

    def reprice(self, unit_price: Money | None) -> Self:
        """El usuario pone, cambia o quita el precio de la línea (RN-06, ``docs/07`` §5.5).

        El mismo precio no cambia nada, ni su origen. Otro precio es un precio
        a mano y, si el que había era propuesto, queda como ``replaced_proposal``.
        Sin precio, la línea queda sin origen y sin rastro.
        """
        if unit_price == self.unit_price:
            return self
        if unit_price is None:
            return replace(
                self, unit_price=None, price_source=PriceSource.none(), replaced_proposal=None
            )
        proposal = self.replaced_proposal
        if self.unit_price is not None and self.price_source.kind in _PROPOSED_KINDS:
            proposal = ReplacedProposal(unit_price=self.unit_price, source=self.price_source)
        return replace(
            self,
            unit_price=unit_price,
            price_source=PriceSource.manual(),
            replaced_proposal=proposal,
        )

    @property
    def is_priced(self) -> bool:
        return self.unit_price is not None

    @property
    def priced_base(self) -> Money | None:
        if self.unit_price is None:
            return None
        return line_base(self.quantity, self.unit_price, self.discount)

    @property
    def counts_for_works(self) -> bool:
        return not self.outside_works

    def to_invoice_line(self) -> LineItem:
        """Línea de factura que cita esta línea del presupuesto (RF-FA-03)."""
        if self.unit_price is None:
            raise InvalidQuoteError("Una línea sin precio no se puede facturar.")
        return LineItem(
            description=self.description,
            quantity=self.quantity,
            unit_price=self.unit_price,
            discount=self.discount,
            is_material=self.is_material,
            outside_works=self.outside_works,
            origin=LineOrigin.QUOTE,
            quote_line_id=self.id,
            unit=self.unit,
        )


def is_conditions_text(value: str) -> bool:
    """Condiciones del presupuesto: texto de varias líneas, sin otros caracteres de control.

    Se admiten saltos de línea («Forma de pago: …\\nGarantía: …») y nada más:
    un retorno de carro o un escape de terminal no se imprime en el PDF.
    """
    return is_trimmed_text(value, MAX_CONDITIONS_LENGTH) and not any(
        unicodedata.category(char) == "Cc" and char != "\n" for char in value
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteVersion:
    """Versión de un presupuesto, con los datos para decidir el IVA de la obra (RN-F-13).

    En borrador, ``recipient_type`` y ``dwelling_over_two_years`` pueden
    faltar, y la validez es un número de días (``validity_days``) sin fecha.
    Con ``sent_at`` la versión es la que vio el cliente: tiene que estar
    completa (``missing_send_data`` vacío), y ``valid_until`` es el día del
    envío en España más esos días (D1 de ``docs/07``).

    ``parties`` es la copia de las partes al enviarla (D11 del Bloque 8). Falta
    en las enviadas antes de la migración 0021: su PDF usa los datos de hoy.
    """

    id: QuoteVersionId
    version: int
    lines: tuple[QuoteLine, ...]
    recipient_type: RecipientType | None
    dwelling_over_two_years: bool | None
    valid_until: date | None
    created_at: datetime
    # El asunto y las condiciones son texto libre del profesional: pueden llevar
    # el nombre o el domicilio del cliente, así que no salen en el ``repr``.
    subject: str | None = field(default=None, repr=False)
    conditions: str | None = field(default=None, repr=False)
    validity_days: int = DEFAULT_VALIDITY_DAYS
    sent_at: datetime | None = None
    parties: SentParties | None = None

    def __post_init__(self) -> None:
        if self.version < 1:
            raise InvalidQuoteError("Las versiones se numeran desde 1.")
        if not 1 <= self.validity_days <= MAX_VALIDITY_DAYS:
            msg = f"La validez es de 1 a {MAX_VALIDITY_DAYS} días."
            raise InvalidQuoteError(msg)
        ids = [line.id for line in self.lines]
        if len(set(ids)) != len(ids):
            raise InvalidQuoteError("Las líneas de una versión no se repiten.")
        if self.created_at.tzinfo is None:
            raise InvalidQuoteError("La fecha de la versión debe llevar zona horaria.")
        if self.subject is not None and not is_subject_text(self.subject):
            raise InvalidQuoteError("El asunto es una línea de texto de 200 caracteres o menos.")
        if self.conditions is not None and not is_conditions_text(self.conditions):
            msg = f"Las condiciones no pueden pasar de {MAX_CONDITIONS_LENGTH} caracteres."
            raise InvalidQuoteError(msg)
        _ = self.base
        if self.sent_at is not None:
            self._check_sent(self.sent_at)
        elif self.valid_until is not None:
            raise InvalidQuoteError("La fecha de validez se fija al enviar (D1).")
        elif self.parties is not None:
            raise InvalidQuoteError("Las partes se copian al enviar.")

    def _check_sent(self, sent_at: datetime) -> None:
        if sent_at.tzinfo is None:
            raise InvalidQuoteError("La hora del envío debe llevar zona horaria.")
        if sent_at < self.created_at:
            raise InvalidQuoteError("Una versión no se envía antes de crearse.")
        missing = self.missing_send_data()
        if missing:
            raise QuoteNotReadyToSendError(missing)
        if self.valid_until != self.valid_until_if_sent_on(spain_date(sent_at)):
            raise InvalidQuoteError("La validez cuenta desde el día del envío (D1).")

    @property
    def is_sent(self) -> bool:
        return self.sent_at is not None

    @property
    def is_fully_priced(self) -> bool:
        return all(line.is_priced for line in self.lines)

    @property
    def base(self) -> Money:
        """Base presupuestada, con las líneas que tienen precio."""
        return sum_money(base for line in self.lines if (base := line.priced_base) is not None)

    @property
    def vat_pending(self) -> bool:
        """Faltan datos para decidir el tipo de IVA de la obra (RN-F-13)."""
        return self.recipient_type is None or (
            requires_dwelling_age(self.recipient_type) and self.dwelling_over_two_years is None
        )

    def valid_until_if_sent_on(self, day: date) -> date:
        """Hasta cuándo vale si se envía ``day``: la fecha provisional de la vista previa."""
        return day + timedelta(days=self.validity_days)

    def missing_send_data(self) -> tuple[MissingQuoteData, ...]:
        """Qué falta para enviar esta versión, con códigos estables para la pantalla (D5).

        Cada línea sin precio sale por separado, con su id, para que la
        pantalla lleve a esa línea. Un precio 0 es un precio: no falta.
        """
        missing: list[MissingQuoteData] = []
        if not self.lines:
            missing.append(MissingQuoteData(MissingQuoteData.LINES))
        missing.extend(
            MissingQuoteData(MissingQuoteData.LINE_PRICE, line.id)
            for line in self.lines
            if not line.is_priced
        )
        if self.recipient_type is None:
            missing.append(MissingQuoteData(MissingQuoteData.RECIPIENT_TYPE))
        elif self.vat_pending:
            missing.append(MissingQuoteData(MissingQuoteData.DWELLING))
        return tuple(missing)


class QuoteStatus(StrEnum):
    DRAFT = "draft"
    SENT = "sent"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"
    PARTIALLY_INVOICED = "partially_invoiced"
    INVOICED = "invoiced"


_ACCEPTED_STATES = frozenset({QuoteStatus.ACCEPTED, QuoteStatus.PARTIALLY_INVOICED})


@dataclass(frozen=True, slots=True, kw_only=True)
class Quote:
    """Presupuesto (``Quote``). Es una referencia, no un tope (RN-F-11).

    Las versiones anteriores a la actual se enviaron todas (solo se crea una
    versión nueva al modificar un enviado), y la actual está enviada salvo en
    borrador: el estado y las horas de envío no pueden contradecirse.

    ``lock_version`` es el bloqueo optimista (ADR-034): el valor que se leyó.
    El repositorio lo incrementa al guardar y rechaza el cambio si otro lo
    guardó antes; ``ensure_lock_version`` compara con el que trae la pantalla.
    """

    id: QuoteId
    tenant_id: TenantId
    customer_id: CustomerId
    number: DocumentNumber
    status: QuoteStatus
    versions: tuple[QuoteVersion, ...]
    created_at: datetime
    lock_version: int = 0

    def __post_init__(self) -> None:
        if not self.versions:
            raise InvalidQuoteError("Un presupuesto tiene al menos una versión.")
        if [v.version for v in self.versions] != list(range(1, len(self.versions) + 1)):
            raise InvalidQuoteError("Las versiones son consecutivas desde 1.")
        if self.created_at.tzinfo is None:
            raise InvalidQuoteError("La fecha del presupuesto debe llevar zona horaria.")
        if self.lock_version < 0:
            raise InvalidQuoteError("La versión de bloqueo empieza en 0.")
        self._check_sent_versions()

    def _check_sent_versions(self) -> None:
        *previous, current = self.versions
        if any(version.sent_at is None for version in previous):
            raise InvalidQuoteError("Solo se crea una versión nueva sobre una enviada.")
        if current.is_sent == (self.status is QuoteStatus.DRAFT):
            raise InvalidQuoteError("Solo la versión actual de un borrador está sin enviar.")
        for earlier, later in zip(self.versions, self.versions[1:], strict=False):
            if earlier.sent_at is not None and later.created_at < earlier.sent_at:
                raise InvalidQuoteError("Una versión se crea después de enviar la anterior.")

    @classmethod
    def create_draft(
        cls,
        *,
        id: QuoteId,  # noqa: A002 - el nombre del campo, como en el resto del dominio
        tenant_id: TenantId,
        customer_id: CustomerId,
        number: DocumentNumber,
        version: QuoteVersion,
        clock: Clock,
    ) -> Self:
        """Un presupuesto nuevo, en borrador y ya numerado (ADR-034, P3).

        El número lo da el repositorio con la numeración bloqueada (``MAX + 1``
        del año). Tiene que ser del año en curso en España.
        """
        now = clock.now()
        if number.year != spain_date(now).year:
            raise InvalidQuoteError("El número del presupuesto es del año en curso.")
        if version.version != 1 or version.is_sent:
            raise InvalidQuoteError("Un presupuesto nuevo empieza con la versión 1 sin enviar.")
        return cls(
            id=id,
            tenant_id=tenant_id,
            customer_id=customer_id,
            number=number,
            status=QuoteStatus.DRAFT,
            versions=(version,),
            created_at=now,
        )

    @property
    def current_version(self) -> QuoteVersion:
        return self.versions[-1]

    @property
    def is_billable(self) -> bool:
        """RF-PR-07: solo un presupuesto aceptado se factura."""
        return self.status in _ACCEPTED_STATES

    @property
    def has_unsent_version(self) -> bool:
        """Hay una versión nueva en borrador sobre una enviada (D4 de ``docs/07``)."""
        return self.status is QuoteStatus.DRAFT and len(self.versions) > 1

    @property
    def last_sent_version(self) -> QuoteVersion | None:
        """La última versión que vio el cliente, o None si nunca se envió."""
        return next((v for v in reversed(self.versions) if v.is_sent), None)

    @property
    def revision_number(self) -> int:
        """Número que debe llevar la versión que se pase a ``revise``."""
        current = self.current_version.version
        return current + 1 if self.status is QuoteStatus.SENT else current

    def ensure_lock_version(self, expected: int) -> None:
        """Rechaza un cambio hecho sobre una copia antigua (bloqueo optimista, ADR-034)."""
        if expected != self.lock_version:
            raise QuoteModifiedError("El presupuesto ha cambiado desde que lo abriste.")

    def revise(self, version: QuoteVersion) -> Self:
        """Cambia el contenido (RF-PR-04).

        Un borrador sustituye su versión actual. Un enviado añade una versión
        nueva y vuelve a borrador, porque esa versión aún no la ha visto el
        cliente. Aceptado, rechazado, caducado o facturado ya no se edita: los
        cambios de la obra van en la factura (RF-FA-12).
        """
        if self.status not in {QuoteStatus.DRAFT, QuoteStatus.SENT}:
            msg = "Este presupuesto ya no se edita; los cambios van en la factura."
            raise QuoteNotEditableError(msg)
        if version.version != self.revision_number:
            msg = f"La versión nueva debe ser la {self.revision_number}."
            raise InvalidQuoteError(msg)
        if version.is_sent:
            raise InvalidQuoteError("Una versión se edita sin enviar; se envía con send.")
        if self.status is QuoteStatus.DRAFT:
            return replace(self, versions=(*self.versions[:-1], version))
        return replace(self, versions=(*self.versions, version), status=QuoteStatus.DRAFT)

    def missing_to_send(self, *, has_issuer: bool) -> tuple[MissingQuoteData, ...]:
        """Qué falta para enviar la versión actual: lo suyo y, sin «Mis datos», el emisor.

        El emisor se copia al enviar (D11): sin «Mis datos», el PDF enviado se
        quedaría para siempre sin decir de quién es (``docs/07`` §6.2).
        """
        missing = self.current_version.missing_send_data()
        return missing if has_issuer else (*missing, MissingQuoteData(MissingQuoteData.ISSUER))

    def send(self, *, clock: Clock, parties: SentParties) -> Self:
        """El usuario lo comparte o lo descarga: pasa a enviado (RF-PR-08, P4).

        Fija la versión actual con la hora del envío, que es la fecha del
        presupuesto, y su validez desde ese día en España (D1). No se revierte
        (D2): para retocarlo se crea una versión nueva. ``parties`` es la copia
        con la que se imprimirá siempre esta versión, y debe llevar emisor.
        """
        self._require(QuoteStatus.DRAFT)
        now = clock.now()
        current = self.current_version
        missing = self.missing_to_send(has_issuer=parties.issuer is not None)
        if missing:
            raise QuoteNotReadyToSendError(missing)
        sent = replace(
            current,
            valid_until=current.valid_until_if_sent_on(spain_date(now)),
            sent_at=now,
            parties=parties,
        )
        return replace(self, versions=(*self.versions[:-1], sent), status=QuoteStatus.SENT)

    def discard_new_version(self) -> Self:
        """Descarta la versión nueva sin enviar y vuelve a la enviada (D4 de ``docs/07``).

        Solo la versión n+1 de un enviado: la versión 1 de un borrador no se
        descarta, porque eso sería borrar el presupuesto (P3).
        """
        if not self.has_unsent_version:
            msg = "Solo se descarta una versión nueva sin enviar sobre una enviada."
            raise InvalidQuoteTransitionError(msg)
        return replace(self, versions=self.versions[:-1], status=QuoteStatus.SENT)

    def accept(self) -> Self:
        """Solo desde el formulario, nunca por el agente (ADR-034)."""
        self._require_sent_without_new_version()
        return replace(self, status=QuoteStatus.ACCEPTED)

    def reject(self) -> Self:
        """Solo desde el formulario, nunca por el agente (ADR-034)."""
        self._require_sent_without_new_version()
        return replace(self, status=QuoteStatus.REJECTED)

    def _require_sent_without_new_version(self) -> None:
        if self.has_unsent_version:
            # D4: el cliente respondería a una versión que el profesional ya
            # está cambiando. Primero se envía o se descarta la nueva.
            msg = "Hay una versión nueva sin enviar: envíala o descártala primero."
            raise UnsentQuoteVersionError(msg)
        self._require(QuoteStatus.SENT)

    def is_expired_on(self, today: date) -> bool:
        """Si un enviado ya pasó su validez el día ``today`` (en España)."""
        valid_until = self.current_version.valid_until
        return self.status is QuoteStatus.SENT and valid_until is not None and today > valid_until

    def expire(self, *, clock: Clock) -> Self:
        """La tarea diaria caduca un enviado cuya validez ya pasó (actor ``system``)."""
        self._require(QuoteStatus.SENT)
        if not self.is_expired_on(spain_date(clock.now())):
            raise InvalidQuoteTransitionError("El presupuesto sigue en su plazo de validez.")
        return replace(self, status=QuoteStatus.EXPIRED)

    def mark_partially_invoiced(self) -> Self:
        """Tras emitir un anticipo o una certificación (RF-PR-04)."""
        self._require(*_ACCEPTED_STATES)
        return replace(self, status=QuoteStatus.PARTIALLY_INVOICED)

    def mark_invoiced(self) -> Self:
        """Tras emitir la factura completa o la fase final, aunque haya diferencia (RN-F-12)."""
        self._require(*_ACCEPTED_STATES)
        return replace(self, status=QuoteStatus.INVOICED)

    def duplicate(
        self,
        *,
        id: QuoteId,  # noqa: A002 - el nombre del campo, como en el resto del dominio
        number: DocumentNumber,
        customer_id: CustomerId,
        version_id: QuoteVersionId,
        new_line_id: Callable[[], QuoteLineId],
        clock: Clock,
    ) -> "Quote":
        """Un borrador nuevo con el contenido de la versión actual (ADR-034).

        Cada línea con precio cita este presupuesto como presupuesto parecido
        (RN-06): el precio ya no sale del catálogo ni de la mediana de ahora,
        sino de lo que se presupuestó aquí. El destinatario y la vivienda son
        de la obra, así que solo se copian para el mismo cliente. La validez
        se vuelve a calcular al enviar, con los mismos días.
        """
        source = self.current_version
        now = clock.now()
        cited = PriceSource.similar_quote(PriceReferenceKind.QUOTE, self.id)
        lines = tuple(
            replace(
                line,
                id=new_line_id(),
                price_source=cited if line.is_priced else PriceSource.none(),
                replaced_proposal=None,
            )
            for line in source.lines
        )
        same_customer = customer_id == self.customer_id
        version = QuoteVersion(
            id=version_id,
            version=1,
            lines=lines,
            recipient_type=source.recipient_type if same_customer else None,
            dwelling_over_two_years=source.dwelling_over_two_years if same_customer else None,
            valid_until=None,
            created_at=now,
            subject=source.subject,
            conditions=source.conditions,
            validity_days=source.validity_days,
        )
        return Quote.create_draft(
            id=id,
            tenant_id=self.tenant_id,
            customer_id=customer_id,
            number=number,
            version=version,
            clock=clock,
        )

    def _require(self, *allowed: QuoteStatus) -> None:
        if self.status not in allowed:
            msg = f"No se puede pasar desde el estado «{self.status}»."
            raise InvalidQuoteTransitionError(msg)


@dataclass(frozen=True, slots=True)
class QuoteTotals:
    """Importes de una versión, calculados por el dominio (RN-02, RN-03).

    - ``base``: la de las líneas con precio. Las que no lo tienen se cuentan
      en ``unpriced_lines`` y no suman (RN-06).
    - ``vat``: la decisión del tipo de la obra, o None si faltan el
      destinatario o la vivienda (``vat_pending``). Sin ella no hay cuota ni
      total: la pantalla enseña la base y pide el dato.
    - ``breakdown``: una fila por tipo, como las facturas que saldrían: la obra
      con su tipo y lo que va fuera de ella al 21 %, juntas si coinciden.

    Sin retención de IRPF (P9) ni inversión del sujeto pasivo, que se deciden
    al facturar (RF-FA-05): el presupuesto enseña el IVA que se repercutiría.
    """

    base: Money
    material: MaterialShare
    vat: WorksVatDecision | None
    breakdown: tuple[TaxBreakdown, ...]
    unpriced_lines: int

    @property
    def vat_pending(self) -> bool:
        return self.vat is None

    @property
    def tax(self) -> Money | None:
        if self.vat is None:
            return None
        return sum_money(row.tax for row in self.breakdown)

    @property
    def total(self) -> Money | None:
        tax = self.tax
        return None if tax is None else self.base + tax

    @property
    def is_complete(self) -> bool:
        return not self.vat_pending and self.unpriced_lines == 0


def quote_totals(version: QuoteVersion) -> QuoteTotals:
    """Totales de una versión: función pura, la misma para la pantalla, la tarjeta y el PDF."""
    priced = [line for line in version.lines if line.is_priced]
    material = material_share(version.lines)
    unpriced = len(version.lines) - len(priced)
    base = version.base
    recipient = version.recipient_type
    if recipient is None or version.vat_pending:
        return QuoteTotals(base, material, None, (), unpriced)
    decision = decide_works_vat(recipient, version.dwelling_over_two_years, material)
    works = VatTreatment.taxed(decision.rate)
    outside = VatTreatment.taxed(TaxRate.general())
    groups: dict[VatTreatment, list[Money]] = {}
    for line in priced:
        treatment = outside if line.outside_works else works
        groups.setdefault(treatment, []).append(_priced(line))
    # La obra primero, como en ``split_by_vat``; con el mismo tipo, una sola fila.
    order = sorted(groups, key=lambda treatment: treatment != works)
    breakdown = tuple(tax_breakdown(sum_money(groups[t]), t) for t in order)
    return QuoteTotals(base, material, decision, breakdown, unpriced)


def _priced(line: QuoteLine) -> Money:
    base = line.priced_base
    if base is None:  # pragma: no cover - solo se llama con líneas con precio
        raise InvalidQuoteError("Una línea sin precio no tiene base.")
    return base
