"""Asunto del trabajo en la extracción y en el histórico (decisión 1 del Bloque 5, ADR-017).

«Trabajo:», «Obra:», «Asunto:» o «Descripción del trabajo:» en el papel. Es
opcional, va normalizado (un solo espacio entre palabras), acotado a 200
caracteres y sin caracteres de control, y pasa tal cual al histórico al aprobar.
"""

from dataclasses import replace
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.domain.documents.errors import InvalidExtractionError, InvalidHistoricalDocumentError
from kapataz.domain.documents.extraction import (
    MAX_SUBJECT_LENGTH,
    SUBJECT_PATH,
    Confidence,
    DocumentKind,
    Extracted,
    is_subject_text,
    normalize_subject,
)
from kapataz.domain.documents.historical import (
    HistoricalInvoice,
    HistoricalQuote,
    historical_from,
)
from kapataz.domain.documents.ids import SourceDocumentId
from tests.unit.domain.document_factories import (
    CUSTOMER_ID,
    LATER,
    TENANT,
    extraction,
    low,
    ok,
)

SUBJECT = "Reforma de baño"


def _approved(**changes: object) -> HistoricalInvoice | HistoricalQuote:
    return historical_from(
        extraction(**changes),  # type: ignore[arg-type]
        historical_id=uuid4(),
        tenant_id=TENANT,
        source_document_id=SourceDocumentId(uuid4()),
        customer_id=CUSTOMER_ID,
        approved_at=LATER,
    )


# ------------------------------------------------------------ forma del asunto


@pytest.mark.req("RF-IN-03")
@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        ("Reforma de baño", "Reforma de baño"),
        ("  Reforma   de baño  ", "Reforma de baño"),
        # Impreso en dos renglones: la misma frase.
        ("Reforma integral\nde local", "Reforma integral de local"),
        ("Obra\tnueva\r\n", "Obra nueva"),
        ("", None),
        (" \n\t ", None),
    ],
)
def test_normalizar_deja_un_solo_espacio_entre_palabras(printed: str, expected: str | None) -> None:
    assert normalize_subject(printed) == expected


@pytest.mark.req("RF-IN-03")
@pytest.mark.parametrize(
    "text",
    [
        "",
        " Reforma de baño",
        "Reforma de baño ",
        "Reforma  de baño",
        "Reforma\nde baño",
        "Reforma de baño\x00",
        "Reforma \x1b[31mde baño",
        "x" * (MAX_SUBJECT_LENGTH + 1),
    ],
    ids=[
        "vacio",
        "espacio-delante",
        "espacio-detras",
        "dos-espacios",
        "salto-de-linea",
        "nul",
        "escape-de-terminal",
        "demasiado-largo",
    ],
)
def test_no_vale_como_asunto(text: str) -> None:
    assert not is_subject_text(text)


@pytest.mark.req("RF-IN-03")
def test_vale_hasta_la_longitud_maxima() -> None:
    assert is_subject_text("Certificación n.º 3 de la obra «Nave en Maliaño»")
    assert is_subject_text("x" * MAX_SUBJECT_LENGTH)


@pytest.mark.req("RF-IN-03")
@given(st.text(max_size=300))
def test_normalizar_es_idempotente_y_da_un_asunto_valido_si_cabe(text: str) -> None:
    normalized = normalize_subject(text)
    if normalized is None:
        assert not text.strip()
        return
    assert normalize_subject(normalized) == normalized
    has_control = any(ord(char) < 0x20 or 0x7F <= ord(char) < 0xA0 for char in normalized)
    fits = len(normalized) <= MAX_SUBJECT_LENGTH
    # Normalizar solo toca espacios: lo largo y los controles que no son
    # espacio (un NUL) los rechaza la validación, no los esconde.
    assert is_subject_text(normalized) == (fits and not has_control)


# ------------------------------------------------------------ extracción


@pytest.mark.req("RF-IN-03")
def test_sin_leer_el_asunto_no_es_un_campo_de_la_extraccion() -> None:
    unread = extraction()

    assert unread.subject is None
    assert SUBJECT_PATH not in {field.path for field in unread.fields()}


@pytest.mark.req("RF-IN-03")
@pytest.mark.req("RF-IN-04")
def test_leido_es_un_campo_con_su_confianza_tras_las_fechas() -> None:
    read = extraction(subject=low(SUBJECT))
    paths = [field.path for field in read.fields()]
    subject = next(field for field in read.fields() if field.path == SUBJECT_PATH)

    assert paths.index(SUBJECT_PATH) == paths.index("due_date") + 1
    assert subject.label == "el asunto"
    assert subject.extracted == Extracted(SUBJECT, Confidence.LOW)


@pytest.mark.req("RF-IN-03")
def test_leido_y_ausente_tambien_es_un_campo() -> None:
    # «Seguro que no está impreso» no es lo mismo que «nadie lo ha leído».
    absent = extraction(subject=ok(None))

    assert SUBJECT_PATH in {field.path for field in absent.fields()}


@pytest.mark.req("RF-IN-03")
@pytest.mark.parametrize("text", [" Reforma", "Reforma  de baño", "Reforma\x00", "x" * 201])
def test_la_extraccion_rechaza_un_asunto_sin_normalizar_o_con_controles(text: str) -> None:
    with pytest.raises(InvalidExtractionError, match="asunto"):
        extraction(subject=ok(text))


# ------------------------------------------------------------ histórico


@pytest.mark.req("RF-IN-09")
@pytest.mark.parametrize("kind", [DocumentKind.INVOICE, DocumentKind.QUOTE])
def test_aprobar_copia_el_asunto_al_historico(kind: DocumentKind) -> None:
    historical = _approved(kind=kind, subject=ok(SUBJECT))

    assert historical.subject == SUBJECT


@pytest.mark.req("RF-IN-09")
@pytest.mark.parametrize("subject", [None, ok(None), low(None)])
def test_sin_asunto_el_historico_lo_deja_vacio(subject: Extracted[str] | None) -> None:
    assert _approved(subject=subject).subject is None


@pytest.mark.req("RF-IN-09")
@pytest.mark.parametrize("text", ["", " Reforma", "Reforma\x00", "x" * 201])
def test_el_historico_rechaza_un_asunto_que_no_vale(text: str) -> None:
    historical = _approved(subject=ok(SUBJECT))
    with pytest.raises(InvalidHistoricalDocumentError, match="asunto"):
        replace(historical, subject=text)
