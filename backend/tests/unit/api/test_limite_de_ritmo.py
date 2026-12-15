"""Límite de ritmo por usuario (P10, S6-15)."""

from uuid import UUID

import pytest
from fastapi import HTTPException

from kapataz.api.rate_limit import UserRateLimit
from kapataz.domain.accounts.model import UserId

pytestmark = [pytest.mark.req("RN-04"), pytest.mark.owasp("A06")]

ANA, LUIS = UserId(UUID(int=1)), UserId(UUID(int=2))


class _Time:
    now = 100.0

    def __call__(self) -> float:
        return self.now


def test_la_ventana_se_desliza_y_dice_cuanto_hay_que_esperar():
    time = _Time()
    limit = UserRateLimit(2, window_seconds=60, monotonic=time)
    limit.take(ANA)
    time.now += 20
    limit.take(ANA)
    time.now += 10.5

    with pytest.raises(HTTPException) as caught:
        limit.take(ANA)

    assert caught.value.status_code == 429
    # La primera sale de la ventana a los 60 s: quedan 29,5 s, hacia arriba.
    assert caught.value.headers == {"Retry-After": "30"}
    limit.take(LUIS)
    time.now += 29.5
    limit.take(ANA)
    with pytest.raises(HTTPException):
        limit.take(ANA)


def test_un_intento_rechazado_no_alarga_la_espera():
    time = _Time()
    limit = UserRateLimit(1, window_seconds=60, monotonic=time)
    limit.take(ANA)
    for _ in range(5):
        with pytest.raises(HTTPException):
            limit.take(ANA)
    time.now += 60
    limit.take(ANA)


@pytest.mark.parametrize(("rate", "window"), [(0, 60), (1, 0)])
def test_un_limite_sin_sentido_no_arranca(rate, window):
    with pytest.raises(ValueError, match="positivo"):
        UserRateLimit(rate, window_seconds=window)
