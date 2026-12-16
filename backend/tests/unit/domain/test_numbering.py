"""Series y números de documento (RF-FA-02, RF-PR-05, RN-F-01, RN-F-04, RN-F-06)."""

from datetime import date

import pytest

from kapataz.domain.billing.errors import (
    InvalidDocumentNumberError,
    InvalidSeriesError,
    IssueDateBeforeLastError,
)
from kapataz.domain.billing.numbering import (
    DocumentNumber,
    Series,
    check_issue_date,
    free_series,
    next_number,
)


@pytest.mark.req("RF-FA-02")
def test_series_por_defecto():
    assert str(Series.invoices()) == "F"
    assert str(Series.correctives()) == "R"
    assert str(Series.quotes()) == "P"


@pytest.mark.req("RN-F-06")
@pytest.mark.parametrize("code", ["", "f", "1F", "F-1", "ABCDEFGHIJK", "Ñ"])
def test_series_no_validas(code):
    with pytest.raises(InvalidSeriesError, match=r"^Una serie son"):
        Series(code)


@pytest.mark.req("RF-FA-02")
@pytest.mark.req("RF-PR-05")
@pytest.mark.parametrize(
    ("series", "sequence", "text"),
    [("F", 1, "F-2026-0001"), ("P", 42, "P-2026-0042"), ("R", 12345, "R-2026-12345")],
)
def test_formato_del_numero(series, sequence, text):
    number = DocumentNumber(Series(series), 2026, sequence)
    assert str(number) == text
    assert DocumentNumber.parse(text) == number


@pytest.mark.req("RN-F-06")
def test_serie_y_numero_no_pasan_de_60_caracteres():
    long_series = Series("ABCDEFGHIJ")
    ok = DocumentNumber(long_series, 2026, 10**43)
    assert len(str(ok)) == 60
    with pytest.raises(InvalidDocumentNumberError, match=r"^La serie y el número juntos"):
        DocumentNumber(long_series, 2026, 10**44)


@pytest.mark.req("RF-FA-02")
@pytest.mark.parametrize(
    ("year", "sequence", "message"),
    [
        (1999, 1, "^Año fuera"),
        (10000, 1, "^Año fuera"),
        (2026, 0, "^La secuencia empieza"),
        (2026, -1, "^La secuencia empieza"),
    ],
)
def test_numeros_fuera_de_rango(year, sequence, message):
    with pytest.raises(InvalidDocumentNumberError, match=message):
        DocumentNumber(Series("F"), year, sequence)


@pytest.mark.req("RF-FA-02")
@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("F-2026-1", "^Número de documento no válido"),
        ("F-2026-00001", "^Número de documento no normalizado"),
        ("F2026-0001", "^Número de documento no válido"),
        ("f-2026-0001", "^Número de documento no válido"),
        ("", "^Número de documento no válido"),
    ],
)
def test_numeros_no_normalizados(raw, message):
    with pytest.raises(InvalidDocumentNumberError, match=message):
        DocumentNumber.parse(raw)


@pytest.mark.req("RN-F-01")
def test_siguiente_numero_sin_huecos():
    series = Series.invoices()
    first = next_number(series, 2026, None)
    assert str(first) == "F-2026-0001"
    assert str(next_number(series, 2026, first)) == "F-2026-0002"
    assert DocumentNumber.parse("F-2026-0007").next() == DocumentNumber.parse("F-2026-0008")


@pytest.mark.req("RN-F-01")
@pytest.mark.parametrize("last", ["R-2026-0003", "F-2025-0003"])
def test_el_contador_es_por_serie_y_anio(last):
    with pytest.raises(InvalidDocumentNumberError, match=r"^El último número"):
        next_number(Series.invoices(), 2026, DocumentNumber.parse(last))


@pytest.mark.req("RN-F-01")
def test_los_numeros_se_ordenan_dentro_de_la_serie():
    numbers = [DocumentNumber.parse(n) for n in ["F-2026-0010", "F-2026-0002", "F-2025-0099"]]
    assert [str(n) for n in sorted(numbers)] == ["F-2025-0099", "F-2026-0002", "F-2026-0010"]


@pytest.mark.req("RN-F-04")
def test_fecha_igual_o_posterior_a_la_ultima():
    check_issue_date(date(2026, 3, 1), None)
    check_issue_date(date(2026, 3, 1), date(2026, 3, 1))
    check_issue_date(date(2026, 3, 2), date(2026, 3, 1))


@pytest.mark.req("RN-F-04")
def test_fecha_anterior_a_la_ultima_se_rechaza():
    with pytest.raises(IssueDateBeforeLastError, match="2026-02-28"):
        check_issue_date(date(2026, 2, 28), date(2026, 3, 1))


@pytest.mark.req("RF-FA-02")
@pytest.mark.parametrize("year", [2000, 9999])
def test_anios_en_el_borde_del_rango(year):
    number = DocumentNumber(Series.invoices(), year, 1)
    assert DocumentNumber.parse(str(number)) == number


# ------------------------------------------------------------------ la serie y el histórico (D4)


@pytest.mark.req("RF-CF-01")
@pytest.mark.req("RN-F-01")
@pytest.mark.parametrize(
    ("code", "printed", "clashes"),
    [
        ("F", "F-2026/12", True),
        ("F", "F2026-12", True),
        ("F", " f 12", True),
        ("F", "F", True),
        ("F", "FK-12", False),
        ("F", "2026/12", False),
        ("F", "A-12", False),
        ("FK", "FK-2026-0001", True),
        ("FK", "F-12", False),
    ],
)
def test_un_numero_impreso_parece_de_una_serie(code, printed, clashes):
    assert Series(code).clashes_with(printed) is clashes


@pytest.mark.req("RF-CF-01")
def test_se_propone_la_primera_serie_libre_y_nunca_una_reservada():
    assert free_series([]) == Series("F")
    assert free_series(["F-1", "2026/4"]) == Series("FK")
    assert free_series(["F-1", "FK-1", "K1"]) == Series("KF")
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    every = ["F-1", "K-1", *(f"{first}{second}-1" for first in "FK" for second in letters)]
    assert free_series(every) is None


@pytest.mark.req("RF-CF-01")
def test_solo_r_y_p_estan_reservadas():
    assert [s.is_reserved for s in (Series("R"), Series("P"), Series("F"), Series("RP"))] == [
        True,
        True,
        False,
        False,
    ]
