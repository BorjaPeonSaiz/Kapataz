"""Reglas del límite de intentos: cuándo se bloquea y hasta cuándo (ADR-025, RF-AC-01)."""

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.accounts.throttling import (
    THROTTLE_RETENTION,
    Attempts,
    AuthLimits,
    BackoffRule,
    QuotaRule,
)

pytestmark = [pytest.mark.req("RF-AC-01"), pytest.mark.owasp("A07")]

NOW = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
LIMITS = AuthLimits()


def _minutes(value: float) -> timedelta:
    return timedelta(minutes=value)


def _fail(rule: BackoffRule, times: int, at: datetime = NOW) -> Attempts:
    attempts: Attempts = ()
    for _ in range(times):
        attempts = rule.add(attempts, at)
    return attempts


def _wait(rule: BackoffRule, attempts: Attempts, now: datetime) -> timedelta | None:
    until = rule.blocked_until(attempts, now)
    return None if until is None else until - now


@pytest.mark.parametrize(
    ("failures", "minutes"),
    [(0, None), (4, None), (5, 1), (6, 2), (7, 4), (8, 8), (9, 15), (10, 15), (40, 15)],
)
def test_email_e_ip_cada_fallo_a_partir_del_quinto_espera_mas_hasta_quince_minutos(
    failures, minutes
):
    rule = LIMITS.login_email_ip
    expected = None if minutes is None else _minutes(minutes)

    assert _wait(rule, _fail(rule, failures), NOW) == expected


@pytest.mark.parametrize(
    ("rule", "limit", "window"),
    [(LIMITS.login_email, 20, _minutes(60)), (LIMITS.login_ip, 30, _minutes(15))],
    ids=["email", "ip"],
)
def test_por_email_y_por_ip_se_espera_siempre_un_cuarto_de_hora(rule, limit, window):
    assert _wait(rule, _fail(rule, limit - 1), NOW) is None
    assert _wait(rule, _fail(rule, limit), NOW) == _minutes(15)
    assert _wait(rule, _fail(rule, limit + 7), NOW) == _minutes(15)
    # Los de fuera de la ventana dejan de contar.
    old = _fail(rule, limit - 1, NOW - window)
    assert rule.add(old, NOW) == (NOW,)


def test_la_espera_acaba_en_su_instante_exacto():
    rule = LIMITS.login_email_ip
    attempts = _fail(rule, 5)

    assert rule.blocked_until(attempts, NOW + _minutes(1) - timedelta(microseconds=1))
    assert rule.blocked_until(attempts, NOW + _minutes(1)) is None


def test_los_fallos_seguidos_de_un_email_desde_una_ip_se_olvidan_al_dia():
    rule = LIMITS.login_email_ip
    yesterday = _fail(rule, 9)

    assert len(rule.add(yesterday, NOW + THROTTLE_RETENTION - timedelta(seconds=1))) == 9
    assert rule.add(yesterday, NOW + THROTTLE_RETENTION) == (NOW + THROTTLE_RETENTION,)


@pytest.mark.parametrize(
    ("rule", "limit"), [(LIMITS.request_ip, 10), (LIMITS.request_email, 3)], ids=["ip", "email"]
)
def test_las_peticiones_de_email_esperan_a_que_salga_la_mas_antigua(rule, limit):
    attempts: Attempts = ()
    for minute in range(limit):
        assert rule.blocked_until(attempts, NOW + _minutes(minute)) is None
        attempts = rule.add(attempts, NOW + _minutes(minute))

    assert rule.blocked_until(attempts, NOW + _minutes(limit)) == NOW + _minutes(60)
    assert rule.blocked_until(attempts, NOW + _minutes(60)) is None


_STEPS = st.lists(st.integers(min_value=0, max_value=5000), max_size=80)


@given(_STEPS)
def test_nunca_se_espera_mas_de_quince_minutos_ni_se_guarda_de_mas(steps):
    """Nadie puede dejar fuera a otro para siempre, ni hacer crecer el contador."""
    for rule in (LIMITS.login_email_ip, LIMITS.login_email, LIMITS.login_ip):
        attempts: Attempts = ()
        now = NOW
        for step in steps:
            now += timedelta(seconds=step)
            attempts = rule.add(attempts, now)
            wait = _wait(rule, attempts, now)
            assert wait is None or timedelta(0) < wait <= _minutes(15)
            assert 1 <= len(attempts) <= rule.limit + len(rule.waits) - 1


@given(_STEPS)
def test_el_cupo_no_deja_pasar_mas_peticiones_que_su_limite_en_ninguna_ventana(steps):
    rule = QuotaRule(3, _minutes(60))
    attempts: Attempts = ()
    allowed: list[datetime] = []
    now = NOW
    for step in steps:
        now += timedelta(seconds=step)
        if rule.blocked_until(attempts, now) is None:
            attempts = rule.add(attempts, now)
            allowed.append(now)

    for first, fourth in zip(allowed, allowed[3:], strict=False):
        assert fourth - first >= rule.window
