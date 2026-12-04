"""Un solo criterio para el NIF impreso: ``normalize_printed_tax_id`` y ``TaxId.from_printed``.

El NIF enlaza el documento con el cliente (RF-IN-08): si lo que lee el modelo
y lo que corrige el usuario se limpiaran distinto, el mismo NIF no casaría.
"""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.customers.tax_id import TaxId, normalize_printed_tax_id
from kapataz.domain.documents.extraction import MAX_TAX_ID_LENGTH, is_printed_tax_id

_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
# Separadores que aparecen en un NIF impreso o tecleado: espacio, tabulador,
# saltos de línea, espacio duro y fino de un PDF, punto, guion y barra.
_SEPARATORS = (" ", "\t", "\n", "\r\n", " ", " ", ".", "-", "/")


@pytest.mark.req("RF-IN-08")
@pytest.mark.req("RN-F-06")
@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("12345678Z", "12345678Z"),
        ("12345678-z", "12345678Z"),
        (" 12.345.678 Z ", "12345678Z"),
        ("12345678\tZ", "12345678Z"),
        ("12345678\nZ", "12345678Z"),
        ("12 345\r\n678 Z", "12345678Z"),
        ("12 345 678Z", "12345678Z"),
        ("b/1234567/4", "B12345674"),
        ("B-39.145/198", "B39145198"),
        ("x-1234567-l", "X1234567L"),
        # No valida: un NIF extranjero o mal leído se normaliza igual.
        ("fr 123 456 789 01", "FR12345678901"),
        ("12345678a", "12345678A"),
        (" \t.-/", ""),
    ],
)
def test_normalizacion_del_nif_impreso(raw: str, normalized: str) -> None:
    assert normalize_printed_tax_id(raw) == normalized


@pytest.mark.req("RF-IN-08")
@pytest.mark.req("RN-F-06")
@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        ("12345678Z", "12345678Z"),
        ("12.345.678-z", "12345678Z"),
        ("B/12345674", "B12345674"),
        ("X1234567L", "X1234567L"),
    ],
)
def test_from_printed_da_el_nif_si_es_valido(printed: str, expected: str) -> None:
    assert TaxId.from_printed(printed) == TaxId(expected)


@pytest.mark.req("RF-IN-08")
@pytest.mark.req("RN-F-06")
@pytest.mark.parametrize("printed", ["12345678A", "B12345675", "FR12345678901", "", "--"])
def test_from_printed_da_none_si_no_es_un_nif_espanol_valido(printed: str) -> None:
    assert TaxId.from_printed(printed) is None


# Guiones tipográficos que Word y LibreOffice ponen en lugar de «-» (S5-02):
# guion, guion sin salto, guion de cifra, semirraya, raya, barra horizontal y
# signo menos. NFKC no los convierte en «-».
_TYPOGRAPHIC_DASHES = tuple(map(chr, (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212)))


@pytest.mark.req("RF-IN-08")
@pytest.mark.req("RN-F-06")
@pytest.mark.parametrize("dash", _TYPOGRAPHIC_DASHES)
def test_un_guion_tipografico_es_un_separador(dash: str) -> None:
    assert normalize_printed_tax_id(f"B {dash} 12.345.674") == "B12345674"
    assert normalize_printed_tax_id(f"12345678{dash}z") == "12345678Z"
    assert TaxId.from_printed(f"X{dash}1234567{dash}L") == TaxId("X1234567L")
    assert is_printed_tax_id(normalize_printed_tax_id(f"12.345.678 {dash} Z"))


def _dni(number: int) -> str:
    return f"{number:08d}{_DNI_LETTERS[number % 23]}"


_VALID_TAX_IDS = st.one_of(
    st.integers(0, 99_999_999).map(_dni),
    st.sampled_from(["X1234567L", "Y1234567X", "K1234567L", "B12345674", "Q2826000H"]),
)


@st.composite
def _printed_noisy(draw: st.DrawFn) -> tuple[str, str]:
    """Un NIF válido con separadores entre sus caracteres y mayúsculas al azar."""
    value = draw(_VALID_TAX_IDS)
    chars: list[str] = []
    for char in value:
        chars.append(draw(st.sampled_from(["", *_SEPARATORS])))
        chars.append(char.lower() if draw(st.booleans()) else char)
    chars.append(draw(st.sampled_from(["", *_SEPARATORS])))
    return value, "".join(chars)


@pytest.mark.req("RF-IN-08")
@pytest.mark.req("RN-F-06")
@given(_printed_noisy())
def test_el_mismo_nif_con_cualquier_separador_da_el_mismo_taxid(case: tuple[str, str]) -> None:
    value, printed = case
    assert normalize_printed_tax_id(printed) == value
    assert TaxId.from_printed(printed) == TaxId(value)
    assert TaxId.parse(printed) == TaxId(value)
    assert is_printed_tax_id(normalize_printed_tax_id(printed))


@pytest.mark.req("RF-IN-08")
@given(st.text(max_size=40))
def test_la_normalizacion_es_idempotente_y_no_deja_separadores(raw: str) -> None:
    normalized = normalize_printed_tax_id(raw)
    assert normalize_printed_tax_id(normalized) == normalized
    assert not any(char.isspace() or char in "./-" for char in normalized)
    assert normalized == normalized.upper()


@pytest.mark.req("RF-IN-03")
@pytest.mark.parametrize(
    ("value", "printed"),
    [
        ("B12345674", True),
        ("FR12345678901", True),
        ("1" * MAX_TAX_ID_LENGTH, True),
        ("1" * (MAX_TAX_ID_LENGTH + 1), False),
        ("b12345674", False),
        ("B-12345674", False),
        ("B/12345674", False),
        ("B\t12345674", False),
        ("Ñ1234567", False),
        ("", False),
    ],
)
def test_forma_del_nif_impreso_normalizado(value: str, printed: bool) -> None:
    assert is_printed_tax_id(value) is printed
