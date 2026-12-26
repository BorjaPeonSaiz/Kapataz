"""NIF impresos dentro de un texto: ``TAX_ID_SHAPE`` y ``printed_tax_id_spans`` (R5-01).

Es la única detección de la app: la usan la seudonimización (lo que llega a
Claude) y el troceado de la búsqueda (lo que se indexa). El hueco entre dos
caracteres lo fija el dominio (hallazgo S5-10): de uno a cuatro espacios de la
misma línea.
"""

import itertools
import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.customers.tax_id import (
    TAX_ID_SHAPE,
    TaxId,
    dni_letter,
    normalize_printed_tax_id,
    printed_tax_id_spans,
)

pytestmark = [pytest.mark.req("RF-IN-08"), pytest.mark.req("RN-F-06")]

_EN_DASH = "\N{EN DASH}"
_MINUS = "\N{MINUS SIGN}"


def _found(text: str) -> list[str]:
    return [text[start:end] for start, end in printed_tax_id_spans(text)]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("NIF 12.345.678-Z fin", ["12.345.678-Z"]),
        ("CIF B-39.145.198.", ["B-39.145.198"]),
        ("NIE x 1234567 l", ["x 1234567 l"]),
        ("12345678/Z", ["12345678/Z"]),
        ("de corrido 12345678Z", ["12345678Z"]),
        (f"CIF B {_EN_DASH} 12345674", [f"B {_EN_DASH} 12345674"]),
        (f"DNI 12345678{_MINUS}Z", [f"12345678{_MINUS}Z"]),
        ("12.345.678 - Z y B/12345674", ["12.345.678 - Z", "B/12345674"]),
    ],
)
def test_encuentra_los_nif_validos_con_separadores(text: str, found: list[str]) -> None:
    assert _found(text) == found


@pytest.mark.parametrize(
    "text",
    [
        # El control no cuadra: un número de pedido, no un NIF.
        "Pedido 12.345.678-A de material",
        # Un guion entre cifras es el de un número de documento.
        "Factura 1234-5678-Z",
        # Pegado a otra letra o cifra no empieza ni acaba un NIF.
        "x12345678Z",
        "12345678Z9",
        # Más de cuatro espacios es el hueco de una columna.
        "12     345 678 Z",
        # Un salto de línea separa datos distintos.
        "12 345\n678 Z",
    ],
)
def test_no_encuentra_lo_que_no_es_un_nif_impreso(text: str) -> None:
    assert _found(text) == []


def test_el_hueco_es_de_uno_a_cuatro_espacios_de_la_linea() -> None:
    assert _found("Ref 12  345\t678 Z fin") == ["12  345\t678 Z"]
    assert _found("Ref 12    345 678 Z fin") == ["12    345 678 Z"]
    # Más de cuatro es el hueco de una columna.
    assert _found("Ref 12     345 678 Z") == []


def test_un_candidato_que_no_valida_no_tapa_al_nif() -> None:
    # «B-12.345.674 y» no valida y empieza en el mismo sitio; «3 12.345.678»
    # no valida y el NIF empieza dentro.
    assert _found("NIF B-12.345.674 y domicilio") == ["B-12.345.674"]
    assert _found("Pedido 3 12.345.678-Z") == ["12.345.678-Z"]


def test_los_que_se_solapan_salen_juntos() -> None:
    # «a 10000008» es un CIF válido (A10000008) y «10000008 E», un DNI válido.
    text = "Entregar a 10000008 E mañana"

    assert printed_tax_id_spans(text) == [(9, 21)]


def test_accept_descarta_con_el_texto_y_el_tramo() -> None:
    seen: list[tuple[int, int]] = []

    def not_before_decimal_comma(text: str, start: int, end: int) -> bool:
        seen.append((start, end))
        return not text.startswith(",", end)

    # «B 12.345.674» es un CIF válido, pero aquí es la parte entera de un importe.
    text = "Total B 12.345.674,90 y 12.345.678-Z"
    spans = printed_tax_id_spans(text, accept=not_before_decimal_comma)

    assert [text[start:end] for start, end in spans] == ["12.345.678-Z"]
    # Solo se le pregunta por los candidatos que validan.
    assert all(TaxId.from_printed(text[start:end]) is not None for start, end in seen)
    assert len(seen) == 2


@pytest.mark.parametrize(
    "printed",
    [
        "ESB-12345674",
        "ESB 12345674",
        "ESB12.345.674",
        "ES12345678-Z",
        "ES-12.345.678-Z",
        "esb-12345674",
    ],
)
def test_un_nif_iva_espanol_con_separadores_se_encuentra_entero(printed: str) -> None:
    # S9b-20: el prefijo pegado dejaba el NIF fuera de las dos búsquedas.
    text = f"NIF {printed} del emisor"
    assert [text[a:b] for a, b in printed_tax_id_spans(text)] == [printed]


def test_la_palabra_es_no_es_el_prefijo_de_un_nif_iva() -> None:
    text = "su DNI es 12345678-Z"
    assert [text[a:b] for a, b in printed_tax_id_spans(text)] == ["12345678-Z"]


@pytest.mark.parametrize(
    ("text", "shape"),
    [
        ("12345678A", True),  # el control no cuadra, pero tiene la forma
        ("x1234567l", True),
        ("B1234567J", True),
        ("I1234567J", False),  # I no es letra de entidad
        ("B1234567K", False),  # K no es control de CIF
        ("123456789Z", False),
        ("A12345678Z", False),
        # NIF-IVA: el español con su prefijo y los de otros países de la UE.
        ("ESB12345674", True),
        ("ES12345678Z", True),
        ("DE205204761", True),
        ("de205204761", True),
        ("PT 511408944", True),
        ("IT-12345678901", True),
        ("NL123456789B01", True),
        ("ATU12345678", True),
        # Con separador, solo con el prefijo en mayúsculas: «de 123456789» es una frase.
        ("de 205204761", False),
        ("RO25", False),  # una referencia: el formato rumano admite dos cifras
        ("DE20520476", False),
        ("XX205204761", False),
        ("ESB1234567", False),
    ],
)
def test_forma_del_nif_de_corrido(text: str, shape: bool) -> None:
    assert (TAX_ID_SHAPE.search(f"ref {text} fin") is not None) is shape


def test_sin_retroceso_catastrofico() -> None:
    # Muchas cifras con separadores y sin control: si una repetición no
    # estuviera acotada, esto no acabaría.
    hostile = "1." * 20_000 + "-" + " 1" * 20_000

    assert printed_tax_id_spans(hostile) == []


# ------------------------------------------------------------ propiedades

_SEPARATORS = ("", "", "", " ", ".", "/")
_EDGE_SEPARATORS = (*_SEPARATORS, "-", " - ", _EN_DASH, f" {_MINUS} ")
_WORDS = st.sampled_from(["", "NIF", "del cliente", "y", "Pedido 3", "ref."])


@st.composite
def _dni_in_text(draw: st.DrawFn) -> tuple[str, str, str]:
    """(NIF, texto, impreso): un DNI válido impreso con separadores entre palabras."""
    number = f"{draw(st.integers(0, 99_999_999)):08d}"
    value = number + dni_letter(number)
    printed = value[0]
    for char in value[1:-1]:
        printed += draw(st.sampled_from(_SEPARATORS)) + char
    printed += draw(st.sampled_from(_EDGE_SEPARATORS)) + value[-1]
    if draw(st.booleans()):
        printed = printed.lower()
    text = f"{draw(_WORDS)} {printed} {draw(_WORDS)}".strip()
    return value, text, printed


@given(_dni_in_text())
def test_un_nif_impreso_se_encuentra_entero(case: tuple[str, str, str]) -> None:
    value, text, printed = case

    spans = printed_tax_id_spans(text)

    # El NIF entero está dentro de un tramo (solo o junto a otro que se solapa).
    start = text.index(printed)
    assert any(s <= start and start + len(printed) <= e for s, e in spans)
    assert spans == sorted(spans)
    assert all(e1 <= s2 for (_, e1), (s2, _) in itertools.pairwise(spans))
    assert any(value in normalize_printed_tax_id(text[s:e]) for s, e in spans)


@given(st.text(alphabet=st.sampled_from("0123456789ABZXabz .-/,\n"), max_size=60))
def test_todo_tramo_contiene_un_nif_valido(text: str) -> None:
    spans = printed_tax_id_spans(text)

    assert spans == sorted(spans)
    for start, end in spans:
        piece = text[start:end]
        # Un tramo empieza y acaba en letra o cifra, nunca a mitad de palabra.
        assert re.fullmatch(r"[A-Za-z0-9].*[A-Za-z0-9]", piece, re.DOTALL)
        assert not text[start - 1 : start].isalnum() or start == 0
        assert not text[end : end + 1].isalnum()
