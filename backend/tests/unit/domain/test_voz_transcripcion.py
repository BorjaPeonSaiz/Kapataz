"""Ciclo de vida de una transcripción y tope diario de audio (D4, D7, RF-VO-03, ADR-011)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.speech.errors import TranscriptionStateError, VoiceDailyLimitReachedError
from kapataz.domain.speech.ids import TranscriptionId
from kapataz.domain.speech.quota import VoiceDailyQuota, voice_day_end, voice_day_start
from kapataz.domain.speech.transcription import (
    TEXT_LIFETIME,
    Transcription,
    TranscriptionFailure,
    TranscriptionStatus,
)

pytestmark = [pytest.mark.req("RF-VO-03")]

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)


def _queued(**changes: Any) -> Transcription:
    base = Transcription.queue(
        TranscriptionId(UUID(int=1)), TenantId(UUID(int=2)), UserId(UUID(int=3)), 3000, NOW
    )
    return replace(base, **changes)


@pytest.mark.req("RF-VO-03")
def test_terminada_se_entrega_una_vez_y_pierde_el_texto():
    done = _queued().start().complete("Alicatar el baño.", NOW)
    assert done.text == "Alicatar el baño."
    assert done.is_visible(NOW)

    delivered = done.deliver(NOW + timedelta(seconds=1))

    assert delivered.text is None
    assert not delivered.is_visible(NOW + timedelta(seconds=1))
    with pytest.raises(TranscriptionStateError):
        delivered.deliver(NOW + timedelta(seconds=2))


@pytest.mark.req("RF-VO-03")
def test_a_los_15_minutos_ya_no_se_ve():
    done = _queued().start().complete("Solera.", NOW)

    assert done.is_visible(NOW + TEXT_LIFETIME - timedelta(seconds=1))
    assert not done.is_visible(NOW + TEXT_LIFETIME)


@pytest.mark.req("RF-VO-03")
def test_el_repr_no_lleva_el_texto():
    assert "Rozas" not in repr(_queued().start().complete("Rozas en la cocina.", NOW))


@pytest.mark.req("RF-VO-01")
def test_cancelar_en_cola_o_en_curso_libera_el_hueco_y_no_se_ve():
    for active in (_queued(), _queued().start()):
        cancelled = active.cancel(NOW)
        assert cancelled.status is TranscriptionStatus.CANCELLED
        assert not cancelled.is_active
        assert not cancelled.is_visible(NOW)


def test_fallida_lleva_su_motivo_y_se_entrega():
    failed = _queued().start().fail(TranscriptionFailure.NOT_UNDERSTOOD, NOW)

    assert failed.failure is TranscriptionFailure.NOT_UNDERSTOOD
    assert failed.deliver(NOW).delivered_at == NOW


@pytest.mark.parametrize(
    "change",
    [
        lambda t: t.complete("x", NOW),  # sin empezar
        lambda t: t.start().start(),
        lambda t: t.cancel(NOW).cancel(NOW),
        lambda t: t.deliver(NOW),  # sin terminar
        lambda t: t.cancel(NOW).deliver(NOW),
    ],
    ids=[
        "completar-en-cola",
        "empezar-dos-veces",
        "cancelar-dos-veces",
        "entregar-en-cola",
        "entregar-cancelada",
    ],
)
def test_los_cambios_de_estado_no_permitidos_se_rechazan(change):
    with pytest.raises(TranscriptionStateError):
        change(_queued())


@pytest.mark.parametrize(
    "changes",
    [
        {"duration_ms": 499},
        {"duration_ms": 60_001},
        {"text": "texto en cola"},
        {"failure": TranscriptionFailure.FAILED},
        {"created_at": datetime(2026, 12, 22, 10, 0)},  # noqa: DTZ001 - sin zona a propósito
        {"delivered_at": NOW},
    ],
    ids=[
        "corta",
        "larga",
        "texto-sin-terminar",
        "motivo-sin-fallo",
        "sin-zona",
        "entregada-en-cola",
    ],
)
def test_una_transcripcion_incoherente_no_se_construye(changes):
    with pytest.raises(TranscriptionStateError):
        _queued(**changes)


# ---------------------------------------------------------------- tope diario


@pytest.mark.req("RF-VO-01")
def test_el_dia_es_el_de_espana():
    # 23:30 UTC del 22 es ya el 23 en Madrid (UTC+1 en invierno).
    late = datetime(2026, 12, 22, 23, 30, tzinfo=UTC)

    assert voice_day_start(late) == datetime(2026, 12, 22, 23, 0, tzinfo=UTC)
    assert voice_day_end(late) == datetime(2026, 12, 23, 23, 0, tzinfo=UTC)


def test_el_cambio_de_hora_no_mueve_la_renovacion():
    # 29/03/2026: el día dura 23 horas en Madrid.
    assert voice_day_end(datetime(2026, 3, 29, 12, 0, tzinfo=UTC)) == datetime(
        2026, 3, 29, 22, 0, tzinfo=UTC
    )


@pytest.mark.req("RF-VO-01")
@pytest.mark.owasp("LLM10")
def test_el_tope_diario_admite_hasta_el_limite_y_dice_cuando_se_renueva():
    quota = VoiceDailyQuota(seconds=1800)
    quota.check(used_ms=1_740_000, incoming_ms=60_000, now=NOW)

    with pytest.raises(VoiceDailyLimitReachedError) as raised:
        quota.check(used_ms=1_740_001, incoming_ms=60_000, now=NOW)

    assert raised.value.resets_at == datetime(2026, 12, 22, 23, 0, tzinfo=UTC)


def test_el_tope_diario_es_positivo():
    with pytest.raises(ValueError, match="positivo"):
        VoiceDailyQuota(seconds=0)
