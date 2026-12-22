"""Evento de negocio del registro ``audit_events`` (RF-FA-08, ADR-018, ADR-035).

Un evento dice quién (``AuditActor``), qué (``AuditEventType``), sobre qué
(``subject_id``) y cuándo (``occurred_at``, del ``Clock``). Todo sale de
listas cerradas que fija este módulo, así que el registro no puede guardar
texto libre:

- **Actor:** el usuario desde un formulario (``user``), una propuesta del
  agente que el usuario confirmó (``agent_confirmed``, ADR-018) o una tarea
  del sistema (``system``, la caducidad diaria). Con ``agent_confirmed`` el
  evento cita la propuesta (``pending_action_id``); con los otros dos, no.
- **Qué actores puede tener cada evento:** aceptar o rechazar un presupuesto
  solo desde el formulario; caducar, solo el sistema; crearlo, el usuario o
  el agente con confirmación (ADR-034). Emitir una factura, solo el usuario:
  el agente nunca emite (ADR-018).
- **Detalles:** cada evento declara qué claves admite y de qué tipo: un
  identificador, un entero o un valor de una enumeración. Ni nombres, ni
  conceptos, ni importes con texto: el registro se conserva y se exporta, y
  no puede llevar datos personales (ADR-015, RN-09).

El sujeto de los eventos de la facturación (RF-FA-08) es la factura, también en
los cobros, que van en los detalles: así su historia se lee de una vez.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final, NewType, Self
from uuid import UUID

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.errors import InvalidAuditEventError
from kapataz.domain.billing.codes import BillingPhase, CorrectionType
from kapataz.domain.billing.payment import PaymentMethod
from kapataz.domain.clock import Clock

AuditEventId = NewType("AuditEventId", UUID)

# Valor de un detalle: un id, un entero o el valor de una enumeración.
type AuditDetail = UUID | int | str
# Lo mismo en JSON (``audit_events.details``): el id va como texto.
type AuditDetailJson = int | str


class AuditActor(StrEnum):
    USER = "user"
    AGENT_CONFIRMED = "agent_confirmed"
    SYSTEM = "system"


class AuditSubjectKind(StrEnum):
    """De qué es el id del evento."""

    QUOTE = "quote"
    INVOICE = "invoice"


class AuditEventType(StrEnum):
    """Eventos del registro. Los valores se guardan: renombrar un miembro no toca datos."""

    QUOTE_CREATED = "quote_created"
    QUOTE_VERSION_CREATED = "quote_version_created"
    QUOTE_SENT = "quote_sent"
    QUOTE_ACCEPTED = "quote_accepted"
    QUOTE_REJECTED = "quote_rejected"
    QUOTE_EXPIRED = "quote_expired"
    INVOICE_DRAFT_CREATED = "invoice_draft_created"
    INVOICE_DRAFT_DELETED = "invoice_draft_deleted"
    INVOICE_ISSUED = "invoice_issued"
    CORRECTIVE_ISSUED = "corrective_issued"
    PAYMENT_REGISTERED = "payment_registered"
    REFUND_REGISTERED = "refund_registered"
    PAYMENT_VOIDED = "payment_voided"
    # La obra se da por facturada a mano, sin otra factura (ADR-033).
    QUOTE_BILLING_CLOSED = "quote_billing_closed"


class _DetailKind(StrEnum):
    ID = "id"
    COUNT = "count"


# Tipo de un detalle: un id, un entero positivo o una enumeración cerrada.
type _DetailType = _DetailKind | type[StrEnum]


@dataclass(frozen=True, slots=True)
class _EventSpec:
    subject_kind: AuditSubjectKind
    actors: frozenset[AuditActor]
    required: Mapping[str, _DetailType] = field(default_factory=dict)
    optional: Mapping[str, _DetailType] = field(default_factory=dict)


_PENDING_ACTION_KEY: Final = "pending_action_id"
_VERSION = {"version": _DetailKind.COUNT}
_PAYMENT: Final[Mapping[str, _DetailType]] = {
    "payment_id": _DetailKind.ID,
    "method": PaymentMethod,
}
_FORM_ONLY = frozenset({AuditActor.USER})
_FORM_OR_AGENT = frozenset({AuditActor.USER, AuditActor.AGENT_CONFIRMED})

_SPECS: Final[Mapping[AuditEventType, _EventSpec]] = MappingProxyType(
    {
        # ``source_quote_id``: el presupuesto del que sale al duplicarlo.
        AuditEventType.QUOTE_CREATED: _EventSpec(
            AuditSubjectKind.QUOTE,
            _FORM_OR_AGENT,
            optional={"source_quote_id": _DetailKind.ID},
        ),
        AuditEventType.QUOTE_VERSION_CREATED: _EventSpec(
            AuditSubjectKind.QUOTE, _FORM_ONLY, required=_VERSION
        ),
        AuditEventType.QUOTE_SENT: _EventSpec(
            AuditSubjectKind.QUOTE, _FORM_ONLY, required=_VERSION
        ),
        AuditEventType.QUOTE_ACCEPTED: _EventSpec(
            AuditSubjectKind.QUOTE, _FORM_ONLY, required=_VERSION
        ),
        AuditEventType.QUOTE_REJECTED: _EventSpec(
            AuditSubjectKind.QUOTE, _FORM_ONLY, required=_VERSION
        ),
        AuditEventType.QUOTE_EXPIRED: _EventSpec(
            AuditSubjectKind.QUOTE, frozenset({AuditActor.SYSTEM}), required=_VERSION
        ),
        # ``source_quote_id``: el presupuesto que se factura.
        AuditEventType.INVOICE_DRAFT_CREATED: _EventSpec(
            AuditSubjectKind.INVOICE,
            _FORM_OR_AGENT,
            optional={"source_quote_id": _DetailKind.ID},
        ),
        AuditEventType.INVOICE_DRAFT_DELETED: _EventSpec(AuditSubjectKind.INVOICE, _FORM_ONLY),
        AuditEventType.INVOICE_ISSUED: _EventSpec(
            AuditSubjectKind.INVOICE,
            _FORM_ONLY,
            required={"phase_type": BillingPhase},
            optional={"source_quote_id": _DetailKind.ID},
        ),
        AuditEventType.CORRECTIVE_ISSUED: _EventSpec(
            AuditSubjectKind.INVOICE, _FORM_ONLY, required={"correction_type": CorrectionType}
        ),
        AuditEventType.PAYMENT_REGISTERED: _EventSpec(
            AuditSubjectKind.INVOICE, _FORM_OR_AGENT, required=_PAYMENT
        ),
        AuditEventType.REFUND_REGISTERED: _EventSpec(
            AuditSubjectKind.INVOICE, _FORM_ONLY, required=_PAYMENT
        ),
        # ``payment_id``: el cobro o la devolución que se anula.
        AuditEventType.PAYMENT_VOIDED: _EventSpec(
            AuditSubjectKind.INVOICE, _FORM_ONLY, required={"payment_id": _DetailKind.ID}
        ),
        AuditEventType.QUOTE_BILLING_CLOSED: _EventSpec(
            AuditSubjectKind.QUOTE, _FORM_ONLY, required=_VERSION
        ),
    }
)


def _accepts(expected: _DetailType, value: object) -> bool:
    match expected:
        case _DetailKind.ID:
            return isinstance(value, UUID)
        case _DetailKind.COUNT:
            # ``bool`` es un ``int`` en Python, pero un sí o no no es un contador.
            return type(value) is int and value >= 0
        case _:
            return isinstance(value, str) and value in {member.value for member in expected}


def _check_details(
    event_type: AuditEventType, actor: AuditActor, details: Mapping[str, object]
) -> None:
    spec = _SPECS[event_type]
    allowed = dict(spec.optional) | dict(spec.required)
    if actor is AuditActor.AGENT_CONFIRMED:
        allowed[_PENDING_ACTION_KEY] = _DetailKind.ID
        required = set(spec.required) | {_PENDING_ACTION_KEY}
    else:
        required = set(spec.required)
    if not required <= details.keys() <= allowed.keys():
        msg = f"El evento {event_type.value} no lleva esos detalles."
        raise InvalidAuditEventError(msg)
    for key, value in details.items():
        if not _accepts(allowed[key], value):
            msg = f"El detalle {key} del evento {event_type.value} no es del tipo que admite."
            raise InvalidAuditEventError(msg)


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditEvent:
    """Un evento del registro, inmutable desde que se crea (la tabla solo admite INSERT)."""

    id: AuditEventId
    tenant_id: TenantId
    occurred_at: datetime
    actor: AuditActor
    user_id: UserId | None
    event_type: AuditEventType
    subject_id: UUID
    # Solo ids, enteros y valores de enumeración; ``hash=False`` porque una
    # vista de diccionario no se puede hashear.
    details: Mapping[str, AuditDetail] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        if self.occurred_at.tzinfo is None:
            raise InvalidAuditEventError("La hora del evento lleva zona horaria.")
        if (self.actor is AuditActor.SYSTEM) != (self.user_id is None):
            raise InvalidAuditEventError("Solo una tarea del sistema actúa sin usuario.")
        if self.actor not in _SPECS[self.event_type].actors:
            msg = f"El evento {self.event_type.value} no lo puede hacer {self.actor.value}."
            raise InvalidAuditEventError(msg)
        _check_details(self.event_type, self.actor, self.details)
        object.__setattr__(self, "details", MappingProxyType(dict(sorted(self.details.items()))))

    @classmethod
    def record(
        cls,
        *,
        id: AuditEventId,  # noqa: A002 - el nombre del campo, como en el resto del dominio
        tenant_id: TenantId,
        actor: AuditActor,
        user_id: UserId | None,
        event_type: AuditEventType,
        subject_id: UUID,
        details: Mapping[str, AuditDetail] | None = None,
        clock: Clock,
    ) -> Self:
        """Crea el evento con la hora del ``Clock``."""
        return cls(
            id=id,
            tenant_id=tenant_id,
            occurred_at=clock.now(),
            actor=actor,
            user_id=user_id,
            event_type=event_type,
            subject_id=subject_id,
            details=details or {},
        )

    @property
    def subject_kind(self) -> AuditSubjectKind:
        return _SPECS[self.event_type].subject_kind

    def details_json(self) -> dict[str, AuditDetailJson]:
        """Los detalles como se guardan en ``audit_events.details`` (jsonb)."""
        return {
            key: str(value) if isinstance(value, UUID) else value
            for key, value in self.details.items()
        }


def details_from_json(
    event_type: AuditEventType, actor: AuditActor, raw: Mapping[str, object]
) -> dict[str, AuditDetail]:
    """Los detalles leídos de la base de datos, con los ids otra vez como ``UUID``.

    El repositorio la usa al leer; después el constructor los vuelve a validar.
    """
    spec = _SPECS[event_type]
    kinds = dict(spec.optional) | dict(spec.required)
    if actor is AuditActor.AGENT_CONFIRMED:
        kinds[_PENDING_ACTION_KEY] = _DetailKind.ID
    parsed: dict[str, AuditDetail] = {}
    for key, value in raw.items():
        if kinds.get(key) is _DetailKind.ID and isinstance(value, str):
            try:
                parsed[key] = UUID(value)
            except ValueError as error:
                msg = f"El detalle {key} no es un id."
                raise InvalidAuditEventError(msg) from error
        elif isinstance(value, int | str) and not isinstance(value, bool):
            parsed[key] = value
        else:
            msg = f"El detalle {key} no es del tipo que admite."
            raise InvalidAuditEventError(msg)
    return parsed
