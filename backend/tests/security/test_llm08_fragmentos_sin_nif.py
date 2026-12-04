"""Ningún fragmento del índice de búsqueda guarda un NIF (LLM08, ADR-007, RNF-01).

Lo que se indexa se vectoriza y se devuelve al agente: un NIF en un fragmento
sería un dato personal dentro del índice y de lo que ve el modelo. El troceado
(``application.search.chunking``) quita los NIF impresos del documento y
cualquiera con forma de NIF. ``tests/unit/application/search/test_troceado.py``
lo prueba con una lista fija de NIF; aquí, con hypothesis, sobre NIF, NIE y
CIF generados (con el control correcto, como los sintéticos de ADR-020),
impresos con y sin separadores, en mayúsculas o minúsculas y con texto
alrededor (cifras sueltas y palabras de una letra incluidas), en un concepto,
en el asunto y en el nombre del cliente.

El oráculo no usa las expresiones del troceado: recorre el texto desde cada
posición, junta letras y cifras admitiendo un separador entre dos (un
espacio, o un signo con un espacio a cada lado o sin él; también los guiones
tipográficos, hallazgo S5-02), y valida cada candidato de 9 caracteres con
``TaxId``.

Dos casos que encontró esta prueba y que el troceado no quitaba (corregidos en
la fase 2.3 del Bloque 5) quedan fijos al final: un número delante del NIF
(«Pedido 3 12.345.678-Z») y un CIF seguido de una palabra de una letra
(«B-12.345.674 y otros»).

El troceado busca también en la vista compatible del texto (NFKC, sin
caracteres de formato), como la seudonimización: un guion blando, un
espacio de anchura cero o unas cifras de ancho completo no esconden un NIF
(hallazgo S5-11). Y una propiedad fija la invariante de R5-01: en un texto
con un solo espacio, lo que quita el troceado incluye lo que tapa la
seudonimización.
"""

import re
from uuid import uuid4

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kapataz.application.ports.pseudonymizer import AliasKind
from kapataz.application.search.chunking import chunk_historical, tax_id_spans
from kapataz.domain.customers.tax_id import TaxId, cif_control_digit, dni_letter
from kapataz.domain.documents.extraction import MAX_SUBJECT_LENGTH, normalize_subject
from kapataz.domain.documents.historical import historical_from
from kapataz.domain.documents.ids import SourceDocumentId
from kapataz.infrastructure.privacy import rules
from tests.unit.domain.document_factories import (
    CUSTOMER_ID,
    LATER,
    TENANT,
    ext_line,
    extraction,
    ok,
    party,
)

pytestmark = [pytest.mark.req("RF-CO-04"), pytest.mark.owasp("LLM08")]

_TAX_ID_LENGTH = 9
# El guion y los tipográficos que Word y LibreOffice ponen en su lugar («‐», «–»,
# «—») y el signo menos («−»). NFKC no los convierte en «-».
_HYPHEN, _EN_DASH, _EM_DASH, _MINUS = chr(0x2010), chr(0x2013), chr(0x2014), chr(0x2212)
_DASHES = "-" + _HYPHEN + _EN_DASH + _EM_DASH + _MINUS
_SEPARATOR = re.compile(rf"\s?[./{re.escape(_DASHES)}]\s?|\s")
_CIF_ENTITIES = "ABCDEFGHJNPQRSUVW"
_CIF_CONTROL_LETTERS = "JABCDEFGHI"
_SEVEN_DIGITS = st.integers(0, 9_999_999).map(lambda n: f"{n:07d}")


# ------------------------------------------------------------ NIF generados


@st.composite
def _dni(draw: st.DrawFn) -> str:
    digits = f"{draw(st.integers(0, 99_999_999)):08d}"
    return digits + dni_letter(digits)


@st.composite
def _nie(draw: st.DrawFn) -> str:
    prefix = draw(st.sampled_from("XYZ"))
    digits = draw(_SEVEN_DIGITS)
    return prefix + digits + dni_letter(str("XYZ".index(prefix)) + digits)


@st.composite
def _person_without_dni(draw: st.DrawFn) -> str:
    # K, L y M: personas sin DNI ni NIE; el control, como un DNI con un 0 delante.
    digits = draw(_SEVEN_DIGITS)
    return draw(st.sampled_from("KLM")) + digits + dni_letter("0" + digits)


@st.composite
def _cif(draw: st.DrawFn) -> str:
    entity = draw(st.sampled_from(_CIF_ENTITIES))
    digits = draw(_SEVEN_DIGITS)
    check = cif_control_digit(digits)
    if entity in "NPQRSW" or digits.startswith("00"):
        control = _CIF_CONTROL_LETTERS[check]
    elif entity in "ABEH":
        control = str(check)
    else:
        control = draw(st.sampled_from((str(check), _CIF_CONTROL_LETTERS[check])))
    return entity + digits + control


TAX_IDS = st.one_of(_dni(), _nie(), _person_without_dni(), _cif())

# Separadores con los que se imprime un NIF: entre dos cifras, espacio (también
# el duro de un PDF), punto o barra; junto a la letra, además, guion.
_MIDDLE = st.sampled_from(("", "", "", " ", ".", "/", " "))
_EDGE = st.sampled_from(
    (
        "",
        "",
        " ",
        ".",
        "-",
        "/",
        "\u00a0",
        # Un signo con espacios a uno o a los dos lados y los guiones tipográficos (S5-02).
        " - ",
        " -",
        "- ",
        " . ",
        _EN_DASH,
        _HYPHEN,
        _MINUS,
        _EM_DASH,
        f" {_EN_DASH} ",
        f"{_EM_DASH} ",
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
    st.sampled_from(("y", "a", "o", "e", "NIF", "CIF", "nº", "Pedido", "ref.")),
    st.integers(0, 999).map(str),
)
_CONTEXT = st.lists(_WORD, max_size=4).map(" ".join)
_BEFORE = st.sampled_from((" ", ": ", " (", ", ", " nº "))
_AFTER = st.sampled_from((" ", ".", ")", ", ", ". ", " - "))


@st.composite
def _sentence(draw: st.DrawFn, tax_id: str) -> str:
    text = draw(_CONTEXT) + draw(_BEFORE) + draw(printed(tax_id)) + draw(_AFTER) + draw(_CONTEXT)
    return text.strip()


# ------------------------------------------------------------ oráculo


def tax_ids_in(text: str) -> list[str]:
    """Los NIF válidos que hay en ``text``, con un separador como mucho entre dos caracteres."""
    found: list[str] = []
    for start, char in enumerate(text):
        if not char.isascii() or not char.isalnum():
            continue
        if start and text[start - 1].isascii() and text[start - 1].isalnum():
            continue
        compact, position = "", start
        while position < len(text) and len(compact) < _TAX_ID_LENGTH:
            current = text[position]
            if current.isascii() and current.isalnum():
                compact += current
                position += 1
                continue
            separator = _SEPARATOR.match(text, position) if compact else None
            after = text[separator.end() : separator.end() + 1] if separator else ""
            if not (after.isascii() and after.isalnum()):
                break
            position = separator.end() if separator else position
        following = text[position : position + 1]
        if (
            len(compact) == _TAX_ID_LENGTH
            and not (following.isascii() and following.isalnum())
            and TaxId.from_printed(compact) is not None
        ):
            found.append(compact.upper())
    return found


def _historical(
    *, concept: str, subject: str | None, customer_name: str, customer_tax_id: str | None
):
    lines = (
        ext_line(concept, "1", "10.00", "10.00"),
        ext_line("Mano de obra", "1", "5.00", "5.00"),
    )
    changes: dict[str, object] = {
        "lines": lines,
        "customer": party(name=customer_name, tax_id=customer_tax_id),
    }
    if subject is not None:
        changes["subject"] = ok(subject)
    return historical_from(
        extraction(**changes),  # type: ignore[arg-type]
        historical_id=uuid4(),
        tenant_id=TENANT,
        source_document_id=SourceDocumentId(uuid4()),
        customer_id=CUSTOMER_ID,
        approved_at=LATER,
    )


# ------------------------------------------------------------ pruebas


def test_el_oraculo_encuentra_lo_que_debe():
    assert tax_ids_in("Pedido 3 12.345.678-Z y B-12.345.674 y") == ["12345678Z", "B12345674"]
    assert tax_ids_in("x1234567l") == ["X1234567L"]
    assert tax_ids_in(f"48.291.537 - R y B {_EN_DASH} 63927180") == ["48291537R", "B63927180"]
    # Ni una referencia que no valida ni un NIF pegado a otras letras o cifras.
    assert tax_ids_in("Pedido 12.345.678-A, A12345678Z y 012345678Z") == []


@given(data=st.data(), tax_id=TAX_IDS)
@settings(max_examples=300, deadline=None)
def test_ningun_fragmento_guarda_un_nif_en_ninguna_forma(data: st.DataObject, tax_id: str):
    assert TaxId.from_printed(tax_id) is not None, tax_id
    concept = data.draw(_sentence(tax_id), label="concepto")
    raw_subject = normalize_subject(data.draw(_sentence(tax_id), label="asunto"))
    subject = raw_subject if raw_subject and len(raw_subject) <= MAX_SUBJECT_LENGTH else None
    name = data.draw(_sentence(tax_id), label="cliente")
    customer_tax_id = data.draw(TAX_IDS, label="NIF del cliente")
    # El NIF del propio cliente, impreso de otra forma dentro del concepto.
    concept = f"{concept} {data.draw(printed(customer_tax_id), label='NIF del cliente impreso')}"

    chunks = chunk_historical(
        _historical(
            concept=concept, subject=subject, customer_name=name, customer_tax_id=customer_tax_id
        )
    )

    for chunk in chunks:
        assert tax_ids_in(chunk.text) == [], chunk.text


@pytest.mark.parametrize(
    ("concept", "kept"),
    [
        ("Pedido 3 48.291.537-R", "Pedido 3"),
        ("Portal 2 X 48.291.537-R", "Portal 2 X"),
        ("Material de B-63.927.180 y otros", "Material de y otros"),
        ("Revisión Y-7364019-P a domicilio", "Revisión a domicilio"),
        ("Obra 48  291 537 R fin", "Obra fin"),
        # S5-02: un signo con espacios junto a la letra y los guiones tipográficos.
        ("Obra 48.291.537 - R fin", "Obra fin"),
        ("Obra 48291537 -R fin", "Obra fin"),
        (f"Material de B {_EN_DASH} 63927180 y otros", "Material de y otros"),
        (f"Revisión Y{_HYPHEN}7364019{_MINUS}P a domicilio", "Revisión a domicilio"),
        (f"Obra X {_EM_DASH} 1234567 {_EN_DASH} L fin", "Obra fin"),
        # Una referencia que no valida se queda: no es un dato personal.
        ("Pedido 12.345.678-A de material", "Pedido 12.345.678-A de material"),
        # Un guion entre cifras es de un número de documento, no de un NIF.
        (f"Pedido 4829{_EN_DASH}1537 R", f"Pedido 4829{_EN_DASH}1537 R"),
    ],
)
def test_casos_que_se_escapaban(concept: str, kept: str):
    chunks = chunk_historical(
        _historical(
            concept=concept, subject=None, customer_name="Comunidad Sol", customer_tax_id=None
        )
    )

    assert chunks[1].text == kept


# ------------------------------------------------------------ S5-11: vista compatible

_SOFT_HYPHEN, _ZERO_WIDTH_SPACE = chr(0xAD), chr(0x200B)
_FULLWIDTH = str.maketrans({str(digit): chr(0xFF10 + digit) for digit in range(10)})
_HIDDEN_TAX_IDS = [
    f"48291537{_SOFT_HYPHEN}R",
    f"48291537{_ZERO_WIDTH_SPACE}R",
    "48.291.537-R".translate(_FULLWIDTH),
    f"B-63.927{_SOFT_HYPHEN}.180",
]


@pytest.mark.parametrize("hidden", _HIDDEN_TAX_IDS)
def test_s5_11_un_nif_con_caracteres_de_compatibilidad_no_entra_en_el_fragmento(hidden: str):
    # Hallazgo S5-11 de la revisión de seguridad: el troceado no miraba la
    # vista compatible y guardaba estos NIF en ``chunks``.
    chunks = chunk_historical(
        _historical(
            concept=f"Obra {hidden} fin",
            subject=f"Reforma de baño {hidden}",
            customer_name="Comunidad Sol",
            customer_tax_id=None,
        )
    )

    assert chunks[1].text == "Reforma de baño. Obra fin"
    assert "Asunto: Reforma de baño." in chunks[0].text
    for chunk in chunks:
        assert hidden not in chunk.text


# ------------------------------------------------------------ R5-01: misma detección


@given(data=st.data(), tax_id=TAX_IDS)
@settings(max_examples=300, deadline=None)
def test_el_troceado_quita_al_menos_lo_que_tapa_la_seudonimizacion(
    data: st.DataObject, tax_id: str
):
    text = " ".join(data.draw(_sentence(tax_id), label="texto").split())

    dropped = tax_id_spans(text)
    tapped = [
        (span.start, span.end)
        for span in rules.pattern_spans(text)
        if span.kind is AliasKind.TAX_ID
    ]

    for start, end in tapped:
        assert any(s <= start and end <= e for s, e in dropped), (text, start, end)
