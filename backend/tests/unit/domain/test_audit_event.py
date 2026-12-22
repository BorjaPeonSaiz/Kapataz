"""Registro de eventos de negocio: listas cerradas y sin datos personales (RF-FA-08, ADR-035)."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.audit.errors import InvalidAuditEventError
from kapataz.domain.audit.model import (
    AuditActor,
    AuditEvent,
    AuditEventId,
    AuditEventType,
    AuditSubjectKind,
    details_from_json,
)
from kapataz.domain.billing.codes import BillingPhase, CorrectionType
from kapataz.domain.billing.payment import PaymentMethod
from kapataz.infrastructure.clock import FrozenClock

pytestmark = pytest.mark.req("RF-FA-08")

NOW = datetime(2026, 12, 10, 10, tzinfo=UTC)
TENANT = TenantId(uuid4())
USER = UserId(uuid4())
QUOTE = uuid4()


def record(
    event_type: AuditEventType = AuditEventType.QUOTE_SENT,
    actor: AuditActor = AuditActor.USER,
    user_id: UserId | None = USER,
    details: dict[str, object] | None = None,
) -> AuditEvent:
    return AuditEvent.record(
        id=AuditEventId(uuid4()),
        tenant_id=TENANT,
        actor=actor,
        user_id=user_id,
        event_type=event_type,
        subject_id=QUOTE,
        details={"version": 1} if details is None else details,  # type: ignore[arg-type]
        clock=FrozenClock(NOW),
    )


def test_el_envio_queda_con_su_version_su_actor_y_su_hora():
    event = record()
    assert (event.occurred_at, event.actor, event.user_id) == (NOW, AuditActor.USER, USER)
    assert event.subject_kind is AuditSubjectKind.QUOTE
    assert dict(event.details) == {"version": 1}


@pytest.mark.req("RN-04")
def test_lo_creado_por_una_propuesta_confirmada_cita_la_propuesta():
    action = uuid4()
    event = record(
        AuditEventType.QUOTE_CREATED,
        AuditActor.AGENT_CONFIRMED,
        details={"pending_action_id": action},
    )
    assert event.details["pending_action_id"] == action
    with pytest.raises(InvalidAuditEventError):
        record(AuditEventType.QUOTE_CREATED, AuditActor.AGENT_CONFIRMED, details={})
    with pytest.raises(InvalidAuditEventError):
        record(AuditEventType.QUOTE_CREATED, details={"pending_action_id": action})


@pytest.mark.parametrize(
    ("event_type", "actor"),
    [
        # Aceptar y rechazar, solo desde el formulario (ADR-034).
        (AuditEventType.QUOTE_ACCEPTED, AuditActor.AGENT_CONFIRMED),
        (AuditEventType.QUOTE_REJECTED, AuditActor.SYSTEM),
        # Caducar, solo la tarea diaria.
        (AuditEventType.QUOTE_EXPIRED, AuditActor.USER),
        (AuditEventType.QUOTE_SENT, AuditActor.AGENT_CONFIRMED),
    ],
)
def test_cada_evento_tiene_sus_actores(event_type, actor):
    details: dict[str, object] = {"version": 1}
    if actor is AuditActor.AGENT_CONFIRMED:
        details["pending_action_id"] = uuid4()
    user = None if actor is AuditActor.SYSTEM else USER
    with pytest.raises(InvalidAuditEventError):
        record(event_type, actor, user, details)


def test_solo_el_sistema_actua_sin_usuario():
    assert record(AuditEventType.QUOTE_EXPIRED, AuditActor.SYSTEM, None).user_id is None
    with pytest.raises(InvalidAuditEventError):
        record(AuditEventType.QUOTE_EXPIRED, AuditActor.SYSTEM, USER)
    with pytest.raises(InvalidAuditEventError):
        record(user_id=None)


@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize(
    "details",
    [
        {},
        {"version": "1"},
        {"version": True},
        {"version": -1},
        {"version": 1, "cliente": "Ana Gil"},
        {"version": 1, "nota": 3},
    ],
)
def test_los_detalles_son_los_declarados_y_sin_texto_libre(details):
    with pytest.raises(InvalidAuditEventError):
        record(details=details)


def test_el_duplicado_cita_su_origen():
    source = uuid4()
    event = record(AuditEventType.QUOTE_CREATED, details={"source_quote_id": source})
    assert event.details_json() == {"source_quote_id": str(source)}
    with pytest.raises(InvalidAuditEventError):
        record(AuditEventType.QUOTE_CREATED, details={"source_quote_id": str(source)})


def test_los_detalles_van_y_vuelven_de_json_sin_cambiar():
    action = uuid4()
    event = record(
        AuditEventType.QUOTE_CREATED,
        AuditActor.AGENT_CONFIRMED,
        details={"pending_action_id": action},
    )
    stored = event.details_json()
    assert stored == {"pending_action_id": str(action)}
    parsed = details_from_json(event.event_type, event.actor, stored)
    assert parsed == {"pending_action_id": action}
    assert isinstance(parsed["pending_action_id"], UUID)
    for bad in ({"pending_action_id": "no-es-un-id"}, {"version": 1.5}, {"version": True}):
        with pytest.raises(InvalidAuditEventError):
            details_from_json(event.event_type, event.actor, bad)


def test_el_evento_es_inmutable_y_lleva_zona_horaria():
    event = record()
    with pytest.raises(TypeError):
        event.details["version"] = 2  # type: ignore[index]
    with pytest.raises(InvalidAuditEventError):
        AuditEvent(
            id=AuditEventId(uuid4()),
            tenant_id=TENANT,
            occurred_at=datetime(2026, 12, 10, 10),  # noqa: DTZ001
            actor=AuditActor.USER,
            user_id=USER,
            event_type=AuditEventType.QUOTE_SENT,
            subject_id=QUOTE,
            details={"version": 1},
        )


def test_las_listas_cerradas():
    assert {actor.value for actor in AuditActor} == {"user", "agent_confirmed", "system"}
    assert {event.value for event in AuditEventType} == {
        "quote_created",
        "quote_version_created",
        "quote_sent",
        "quote_accepted",
        "quote_rejected",
        "quote_expired",
        "quote_billing_closed",
        "invoice_issued",
        "corrective_issued",
        "invoice_draft_created",
        "invoice_draft_deleted",
        "payment_registered",
        "payment_voided",
        "refund_registered",
    }


# ------------------------------------------------------------------ facturación (Bloque 8)

PAYMENT = uuid4()


@pytest.mark.parametrize(
    ("event_type", "details"),
    [
        (AuditEventType.INVOICE_DRAFT_CREATED, {}),
        (AuditEventType.INVOICE_DRAFT_CREATED, {"source_quote_id": QUOTE}),
        (AuditEventType.INVOICE_DRAFT_DELETED, {}),
        (AuditEventType.INVOICE_ISSUED, {"phase_type": BillingPhase.ADVANCE}),
        (AuditEventType.CORRECTIVE_ISSUED, {"correction_type": CorrectionType.SUBSTITUTION}),
        (AuditEventType.PAYMENT_REGISTERED, {"payment_id": PAYMENT, "method": PaymentMethod.CASH}),
        (AuditEventType.REFUND_REGISTERED, {"payment_id": PAYMENT, "method": PaymentMethod.CASH}),
        (AuditEventType.PAYMENT_VOIDED, {"payment_id": PAYMENT}),
    ],
)
def test_los_eventos_de_la_factura_van_y_vuelven_de_json(event_type, details):
    event = record(event_type, details=details)
    assert event.subject_kind is AuditSubjectKind.INVOICE
    assert details_from_json(event_type, AuditActor.USER, event.details_json()) == details


@pytest.mark.req("RN-04")
@pytest.mark.parametrize(
    ("event_type", "details"),
    [
        (AuditEventType.INVOICE_ISSUED, {"phase_type": BillingPhase.FULL}),
        (AuditEventType.CORRECTIVE_ISSUED, {"correction_type": CorrectionType.DIFFERENCE}),
        (AuditEventType.INVOICE_DRAFT_DELETED, {}),
        (AuditEventType.PAYMENT_VOIDED, {"payment_id": PAYMENT}),
    ],
)
def test_el_agente_no_emite_ni_borra_ni_anula(event_type, details):
    with pytest.raises(InvalidAuditEventError):
        record(
            event_type,
            AuditActor.AGENT_CONFIRMED,
            details={**details, "pending_action_id": uuid4()},
        )


@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize(
    ("event_type", "details"),
    [
        (AuditEventType.INVOICE_ISSUED, {}),
        (AuditEventType.INVOICE_ISSUED, {"phase_type": "texto libre"}),
        (AuditEventType.PAYMENT_REGISTERED, {"payment_id": PAYMENT, "method": "Ana Gil"}),
        (AuditEventType.PAYMENT_VOIDED, {"payment_id": PAYMENT, "motivo": "se equivocó"}),
    ],
)
def test_los_detalles_de_la_factura_tampoco_llevan_texto_libre(event_type, details):
    with pytest.raises(InvalidAuditEventError):
        record(event_type, details=details)


def test_dar_por_facturada_la_obra_es_un_evento_del_presupuesto():
    event = record(AuditEventType.QUOTE_BILLING_CLOSED, details={"version": 2})
    assert event.subject_kind is AuditSubjectKind.QUOTE
