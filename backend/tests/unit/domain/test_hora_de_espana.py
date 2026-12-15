"""Fecha de España a partir de un instante del Clock (R6-06)."""

from datetime import UTC, date, datetime

import pytest

from kapataz.domain.spain_time import SPAIN_TIMEZONE, spain_date


@pytest.mark.req("RN-F-04")
@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(2026, 7, 1, 21, 59, tzinfo=UTC), date(2026, 7, 1)),
        (datetime(2026, 7, 1, 22, 0, tzinfo=UTC), date(2026, 7, 2)),
        (datetime(2026, 12, 31, 22, 59, tzinfo=UTC), date(2026, 12, 31)),
        (datetime(2026, 12, 31, 23, 0, tzinfo=UTC), date(2027, 1, 1)),
    ],
)
def test_la_fecha_es_la_de_madrid(moment, expected):
    assert spain_date(moment) == expected
    assert str(SPAIN_TIMEZONE) == "Europe/Madrid"


@pytest.mark.req("RN-F-04")
def test_sin_zona_horaria_no_hay_fecha():
    with pytest.raises(ValueError, match="zona horaria"):
        spain_date(datetime(2026, 7, 1, 12))  # noqa: DTZ001
