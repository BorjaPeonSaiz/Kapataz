"""Un NIF con separadores que no está registrado no llega a Claude (LLM02, RN-11, RNF-17, ADR-030).

La seudonimización busca los NIF impresos con separadores («12.345.678-Z»,
«B-12.345.674») con ``printed_tax_id_spans`` del dominio y los sustituye si el control
cuadra. Hasta el 02/12/2026 (hallazgo de ``qa-testing``) probaba un solo largo
en cada posición: un candidato que no validaba y empezaba en el mismo sitio
tapaba al NIF de verdad, y «NIF B-12.345.674 y domicilio» llegaba tal cual,
porque solo se probaba «B-12.345.674 y». Tampoco admitía dos espacios
seguidos («12  345 678 Z»).

Aquí se prueba con hypothesis sobre DNI, NIE, K/L/M y CIF generados (los de
``test_llm08_fragmentos_sin_nif``), impresos con separadores al azar (también
varios espacios y el espacio duro), en mayúsculas o minúsculas y con texto
alrededor: palabras de una letra y cifras sueltas, que son las que formaban el
candidato equivocado. Se comprueba que la salida no tiene ningún NIF y que al
restituir sale el texto original, carácter a carácter.

El oráculo no usa las expresiones de la seudonimización: recorre la salida
desde cada posición, junta letras y cifras admitiendo un separador entre dos
(un punto, una barra o de uno a cuatro espacios de la línea; junto a la letra,
además, un signo con hasta cuatro espacios a cada lado, guiones tipográficos
incluidos, hallazgo S5-02 de la revisión de seguridad) y valida cada
candidato de 9 caracteres con ``TaxId``. Deja fuera,
como la seudonimización (hallazgo S4-14), el que tiene un grupo de cuatro
cifras que parece un año («B-1/2019/567-4»): es la forma de una fecha o de un
número de documento, no la de un NIF impreso. Y, si el control es una cifra,
el que va seguido de coma y cifra («B 12.345.674,90»): es la parte entera de
un importe. Con el control en letra, «12.345.678-Z,600123456» sí es un NIF
(hallazgo S5-12).
"""

import asyncio
import re

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasTable,
    PseudonymizationError,
)
from kapataz.domain.customers.tax_id import TaxId
from kapataz.infrastructure.privacy import rules
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.security.test_llm08_fragmentos_sin_nif import TAX_IDS

pytestmark = [pytest.mark.req("RN-11"), pytest.mark.req("RNF-17"), pytest.mark.owasp("LLM02")]

_TAX_ID_LENGTH = 9
_MAX_SPACES = 4
_LINE_BREAKS = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")
_YEAR_GROUP = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_DECIMAL_TAIL = re.compile(r",\d")
# El guion y los tipográficos que Word y LibreOffice ponen en su lugar («‐», «–»,
# «—») y el signo menos («−»). NFKC no los convierte en «-».
_HYPHEN, _EN_DASH, _EM_DASH, _MINUS = chr(0x2010), chr(0x2013), chr(0x2014), chr(0x2212)
_DASHES = "-" + _HYPHEN + _EN_DASH + _EM_DASH + _MINUS
_SIGNS = "./" + _DASHES
_NBSP = chr(0xA0)


def _run(text: str) -> tuple[str, AliasTable]:
    table = AliasTable()
    prompt = asyncio.run(
        FakePseudonymizer().pseudonymize(text, dictionary=AccountDictionary(), aliases=table)
    )
    return prompt.text, table


# ------------------------------------------------------------ oráculo


def _alnum(char: str) -> bool:
    return char.isascii() and char.isalnum()


def _inline_space(char: str) -> bool:
    return char.isspace() and char not in _LINE_BREAKS


def _space_run(text: str, position: int) -> int:
    run = 0
    while position + run < len(text) and _inline_space(text[position + run]):
        run += 1
    return run


def _separator_at(text: str, position: int, compact: str) -> int:
    """Largo del separador que empieza en ``position`` (0 si no hay ninguno admitido).

    Junto a la letra (tras la inicial de un NIE, K/L/M o CIF, o antes del
    control): espacios, o un signo (punto, barra o cualquier guion) con hasta
    cuatro espacios a cada lado. Entre dos cifras: espacios, un punto o una
    barra, sin guion (el de un número de documento, «F-2025-0002»).
    """
    edge = len(compact) == _TAX_ID_LENGTH - 1 or (len(compact) == 1 and compact.isalpha())
    lead = _space_run(text, position)
    sign = text[position + lead : position + lead + 1]
    if edge and sign and sign in _SIGNS:
        trail = _space_run(text, position + lead + 1)
        return lead + 1 + trail if max(lead, trail) <= _MAX_SPACES else 0
    if lead == 0:
        return 1 if sign and sign in "./" else 0
    return lead if lead <= _MAX_SPACES else 0


def tax_ids_in(text: str) -> list[str]:
    """Los NIF válidos de ``text``, con un separador como mucho entre dos caracteres."""
    found: list[str] = []
    for start, char in enumerate(text):
        if not _alnum(char) or (start and _alnum(text[start - 1])):
            continue
        compact, position = "", start
        while position < len(text) and len(compact) < _TAX_ID_LENGTH:
            if _alnum(text[position]):
                compact += text[position]
                position += 1
                continue
            separator = _separator_at(text, position, compact) if compact else 0
            if not separator or position + separator >= len(text):
                break
            if not _alnum(text[position + separator]):
                break
            position += separator
        following = text[position : position + 1]
        if (
            len(compact) == _TAX_ID_LENGTH
            and not _alnum(following)
            and _YEAR_GROUP.search(text[start:position]) is None
            and not (compact[-1].isdigit() and _DECIMAL_TAIL.match(text, position))
            and TaxId.from_printed(compact) is not None
        ):
            found.append(compact.upper())
    return found


# ------------------------------------------------------------ NIF impresos

_MIDDLE = st.sampled_from(
    ("", "", "", " ", " ", "  ", "   ", ".", "/", "\u00a0", "\u00a0\u00a0", "\u2009", " \u00a0")
)
_EDGE = st.sampled_from(
    (
        "",
        "",
        " ",
        "  ",
        ".",
        "-",
        "/",
        "\u00a0",
        "\t",
        "\u202f",
        # Un signo con espacios a uno o a los dos lados, y los guiones tipográficos.
        " - ",
        " -",
        "- ",
        "  -  ",
        " . ",
        _EN_DASH,
        _HYPHEN,
        _MINUS,
        _EM_DASH,
        f" {_EN_DASH} ",
        f" {_EM_DASH}",
        f"\u00a0{_EN_DASH}\u00a0",
        f"{_MINUS} ",
    )
)


@st.composite
def printed(draw: st.DrawFn, tax_id: str) -> str:
    """``tax_id`` como podría venir impreso: separadores y mayúsculas al azar."""
    head, body, control = (
        ("", tax_id[:8], tax_id[8]) if tax_id[0].isdigit() else (tax_id[0], tax_id[1:8], tax_id[8])
    )
    parts = [head + (draw(_EDGE) if head else "")]
    for position, digit in enumerate(body):
        parts.append(digit if position == 0 else draw(_MIDDLE) + digit)
    parts.append(draw(_EDGE) + control)
    text = "".join(parts)
    return text.lower() if draw(st.booleans()) else text


# Texto alrededor: palabras (también de una letra, como «y» o «a») y cifras sueltas.
_WORD = st.one_of(
    st.text(alphabet="abcdefghijklmnñopqrstuvwxyzáéíóú", min_size=1, max_size=10),
    st.sampled_from(("y", "a", "o", "e", "x", "T", "B", "NIF", "CIF", "nº", "Pedido", "ref.")),
    st.integers(0, 999).map(str),
)
_CONTEXT = st.lists(_WORD, max_size=4).map(" ".join)
_BEFORE = st.sampled_from((" ", "  ", ": ", " (", ", ", " nº ", "\u00a0", "\n"))
_AFTER = st.sampled_from((",5", ",60 €", " ", "  ", ".", ")", ", ", ". ", " - ", "\u00a0", "\n"))


@st.composite
def _sentence(draw: st.DrawFn, tax_id: str) -> str:
    return draw(_CONTEXT) + draw(_BEFORE) + draw(printed(tax_id)) + draw(_AFTER) + draw(_CONTEXT)


# ------------------------------------------------------------ pruebas


def test_el_oraculo_encuentra_lo_que_debe():
    assert tax_ids_in("NIF B-12.345.674 y domicilio") == ["B12345674"]
    assert tax_ids_in("Pedido 3 12.345.678-Z") == ["12345678Z"]
    assert tax_ids_in("Obra 12  345 678 Z fin") == ["12345678Z"]
    assert tax_ids_in("Obra 12\u00a0345\u00a0678\u00a0Z fin") == ["12345678Z"]
    # Ni una referencia que no valida, ni un NIF pegado a otras letras o
    # cifras, ni uno con más de cuatro espacios seguidos, ni un guion entre cifras.
    assert tax_ids_in("Pedido 12.345.678-A, A12345678Z y 012345678Z") == []
    assert tax_ids_in("12     345 678 Z y 12345-678Z") == []
    # Un signo con espacios junto a la letra, también un guion tipográfico.
    assert tax_ids_in("DNI 12.345.678 - Z") == ["12345678Z"]
    assert tax_ids_in(f"B {_EN_DASH} 12345674 y") == ["B12345674"]
    assert tax_ids_in(f"12345{_EN_DASH}678Z y 12345678 -     Z") == []
    # Ni una fecha o un número de documento con la forma de un NIF (S4-14).
    assert tax_ids_in("del 01/10/2025 a 01/06/2025, F/2025/0007") == []


@given(data=st.data(), tax_id=TAX_IDS)
@settings(max_examples=400, deadline=None)
def test_ningun_nif_con_separadores_llega_a_claude(data: st.DataObject, tax_id: str):
    assert TaxId.from_printed(tax_id) is not None, tax_id
    text = data.draw(_sentence(tax_id), label="texto")
    # Uno con un grupo que parece un año (S4-14) no cuenta; el oráculo tampoco lo ve.
    assume(tax_ids_in(text))

    output, table = _run(text)

    assert tax_ids_in(output) == [], output
    assert table.restore(output) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("NIF B-12.345.674 y domicilio", "NIF [NIF_1] y domicilio"),
        ("Material de B-63.927.180 y otros", "Material de [NIF_1] y otros"),
        ("Entrega B-12.345.674 a 3 días", "Entrega [NIF_1] a 3 días"),
        ("Pedido 3 12.345.678-Z", "Pedido 3 [NIF_1]"),
        ("Pago a 00000000 T", "Pago a [NIF_1]"),
        ("Portal 2 X 48.291.537-R", "Portal 2 X [NIF_1]"),
        ("Revisión Y-7364019-P a domicilio", "Revisión [NIF_1] a domicilio"),
        ("Obra 12  345 678 Z fin", "Obra [NIF_1] fin"),
        ("Obra 12\u00a0345\u00a0678\u00a0Z fin", "Obra [NIF_1] fin"),
        ("Obra 12\u00a0\u00a0345 \u00a0678  Z fin", "Obra [NIF_1] fin"),
        ("Obra B  12  345  674 y fin", "Obra [NIF_1] y fin"),
    ],
)
def test_casos_que_se_escapaban(text: str, expected: str):
    output, table = _run(text)

    assert output == expected
    assert table.restore(output) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("DNI 12.345.678 - Z", "DNI [NIF_1]"),
        ("DNI 12345678 -Z fin", "DNI [NIF_1] fin"),
        ("DNI 12345678- Z fin", "DNI [NIF_1] fin"),
        (f"CIF B {_EN_DASH} 12345674", "CIF [NIF_1]"),
        (f"CIF B{_EN_DASH}12.345.674 y domicilio", "CIF [NIF_1] y domicilio"),
        (f"NIE X{_HYPHEN}1234567{_HYPHEN}L", "NIE [NIF_1]"),
        (f"NIE X {_MINUS} 1234567 {_EM_DASH} L", "NIE [NIF_1]"),
        (f"DNI 12.345.678{_NBSP}{_EN_DASH}{_NBSP}Z.", "DNI [NIF_1]."),
    ],
)
def test_s5_02_signo_con_espacios_y_guiones_tipograficos(text: str, expected: str):
    # Hallazgo S5-02 de la revisión de seguridad: el separador junto a la letra
    # admitía espacios o un signo, no los dos, ni los guiones tipográficos.
    output, table = _run(text)

    assert output == expected
    assert table.restore(output) == text


@pytest.mark.parametrize(
    "text",
    [
        # Un guion entre cifras separa las partes de un número de documento.
        "Factura F - 2025 - 0002 y F-2025-0002",
        f"Pedido 12345{_EN_DASH}678Z y 1234 {_EN_DASH} 5678 Z",
        # Fechas y años (S4-14), también con guiones tipográficos.
        f"Del 01{_EN_DASH}10{_EN_DASH}2025 a 01 {_EN_DASH} 06 {_EN_DASH} 2025",
        # Un importe y una resta.
        "Total 12.345.678,90 - 3",
        f"Saldo 1.234,56 {_MINUS} 7",
    ],
)
def test_s5_02_no_se_tapan_numeros_de_documento_fechas_ni_importes(text: str):
    output, table = _run(text)

    assert output == text
    assert len(table) == 0


@pytest.mark.parametrize(
    "text",
    [
        "Juan Pérez,12.345.678-Z,600123456",
        "DNI 12.345.678-Z,5 y sigue",
        "NIE X-1234567-L,40 €",
        "CIF Q-2826000-H,1",
    ],
)
def test_s5_12_con_el_control_en_letra_una_coma_y_una_cifra_no_son_un_importe(text: str):
    # Hallazgo S5-12 de la revisión de seguridad: el filtro de importes
    # descartaba el NIF aunque su control fuera una letra, y llegaba a Claude.
    output, table = _run(text)

    assert tax_ids_in(output) == [], output
    assert "[NIF_1]" in output
    assert table.restore(output) == text
    with pytest.raises(PseudonymizationError):
        rules.verify(text, ())


def test_dos_nif_que_se_solapan_se_tapan_juntos():
    # «a 10000008 E»: «a 10000008» es un CIF válido (A10000008) y «10000008 E»,
    # un DNI válido. Los dos se tapan con un solo seudónimo y se restituye el
    # texto tal cual.
    assert tax_ids_in("a 10000008 E") == ["A10000008", "10000008E"]

    output, table = _run("Entregar a 10000008 E mañana")

    assert output == "Entregar [NIF_1] mañana"
    assert table.restore(output) == "Entregar a 10000008 E mañana"


@pytest.mark.parametrize(
    "printed_tax_id",
    [
        "B-12.345.674 y",
        "12  345 678 Z",
        "12\u00a0\u00a0345\u00a0678\u00a0Z",
        "X 1234567 L",
        "12.345.678 - Z",
        f"B {_EN_DASH} 12345674",
        f"12345678{_MINUS}Z",
    ],
)
def test_la_verificacion_final_tambien_los_ve(printed_tax_id: str):
    # Si una capa anterior dejara pasar uno de estos, la petición no se envía.
    with pytest.raises(PseudonymizationError):
        rules.verify(f"queda {printed_tax_id} fin", ())


def test_mas_de_cuatro_espacios_no_es_un_nif():
    # Un hueco así es una columna de una tabla, no un separador.
    output, table = _run("Ref 12     345 678 Z")

    assert output == "Ref 12     345 678 Z"
    assert len(table) == 0
