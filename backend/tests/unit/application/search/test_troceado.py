"""Troceado del histórico aprobado en fragmentos para la búsqueda (ADR-007, RF-CO-04).

Un fragmento por documento (tipo, asunto, cliente y conceptos) y uno por línea
significativa, como mucho 50; sin NIF, con los metadatos del documento y el
importe en ``Money`` (Decimal). Los NIF de estas pruebas son sintéticos, con el
control correcto (ADR-020).
"""

import re
from decimal import Decimal
from uuid import uuid4

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kapataz.application.ports.search import ChunkKind
from kapataz.application.search.chunking import (
    MAX_DOCUMENT_CHUNK_LENGTH,
    MAX_LINE_CHUNKS,
    chunk_historical,
    is_significant_line_text,
)
from kapataz.domain.billing.money import Money
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.historical import HistoricalInvoice, HistoricalQuote, historical_from
from kapataz.domain.documents.ids import SourceDocumentId
from tests.unit.domain.document_factories import (
    CUSTOMER_ID,
    CUSTOMER_NIF,
    ISSUER_NIF,
    LATER,
    TENANT,
    ext_line,
    extraction,
    ok,
    party,
)

SOURCE = SourceDocumentId(uuid4())
# Cualquier cosa con forma de NIF (DNI, NIE, K/L/M o CIF), con o sin separadores.
_ANY_TAX_ID = re.compile(
    r"(?<![A-Za-z0-9])(?:\d{8}[A-Z]|[XYZKLM]\d{7}[A-Z]|[ABCDEFGHJNPQRSUVW]\d{7}[0-9A-J])"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)
# NIF de otras personas, con el control correcto, impresos de varias formas.
OTHER_TAX_IDS = ("48291537R", "Y7364019P", "B63927180", "12.345.678-Z", "Q-2817364-I")


def _historical(
    *,
    lines=None,
    subject: str | None = None,
    kind: DocumentKind = DocumentKind.INVOICE,
    customer_name: str = "Construcciones Ruiz",
) -> HistoricalInvoice | HistoricalQuote:
    changes: dict[str, object] = {"kind": kind, "customer": party(name=customer_name)}
    if lines is not None:
        changes["lines"] = tuple(lines)
    if subject is not None:
        changes["subject"] = ok(subject)
    return historical_from(
        extraction(**changes),  # type: ignore[arg-type]
        historical_id=uuid4(),
        tenant_id=TENANT,
        source_document_id=SOURCE,
        customer_id=CUSTOMER_ID,
        approved_at=LATER,
    )


def _line(concept: str, amount: str = "10.00"):
    return ext_line(concept, "1", amount, amount)


def _normalized(text: str) -> str:
    return re.sub(r"[\s./\-]", "", text).upper()


# ------------------------------------------------------------ fragmento del documento


@pytest.mark.req("RF-CO-04")
def test_fragmento_del_documento_con_tipo_asunto_cliente_y_conceptos() -> None:
    chunks = chunk_historical(_historical(subject="Reforma de baño completo"))

    document = chunks[0]
    assert document.line_position is None
    assert document.kind is ChunkKind.DOCUMENT
    assert document.text == (
        "Factura. Asunto: Reforma de baño completo. Cliente: Construcciones Ruiz. "
        "Conceptos: Cuadro eléctrico; Cableado."
    )


@pytest.mark.req("RF-CO-04")
def test_presupuesto_sin_asunto() -> None:
    chunks = chunk_historical(_historical(kind=DocumentKind.QUOTE))

    assert chunks[0].text == (
        "Presupuesto. Cliente: Construcciones Ruiz. Conceptos: Cuadro eléctrico; Cableado."
    )
    assert {chunk.document_kind for chunk in chunks} == {DocumentKind.QUOTE}


@pytest.mark.req("RF-CO-04")
def test_los_conceptos_que_no_caben_se_cortan_enteros_y_el_asunto_se_queda() -> None:
    lines = [_line(f"Concepto largo número {n} " + "x" * 300) for n in range(20)]

    document = chunk_historical(_historical(lines=lines, subject="Reforma integral"))[0]

    assert len(document.text) <= MAX_DOCUMENT_CHUNK_LENGTH
    assert document.text.startswith("Factura. Asunto: Reforma integral. Cliente:")
    assert document.text.endswith("x.")
    assert "Concepto largo número 0 " in document.text
    assert "Concepto largo número 19 " not in document.text


# ------------------------------------------------------------ fragmentos de las líneas


@pytest.mark.req("RF-CO-04")
def test_un_fragmento_por_linea_significativa_con_su_importe() -> None:
    lines = [
        _line("Magnetotérmico 16 A", "25.50"),
        _line("123-45", "1.00"),  # solo un código: no describe nada
        _line("MAGNETOTÉRMICO   16 a", "30.00"),  # repite concepto: no suma
        _line("Diferencial\n40 A", "60.00"),
    ]

    chunks = chunk_historical(_historical(lines=lines))[1:]

    assert [chunk.text for chunk in chunks] == ["Magnetotérmico 16 A", "Diferencial 40 A"]
    # La posición es la de la línea en el histórico: la 1.ª y la 4.ª.
    assert [chunk.line_position for chunk in chunks] == [0, 3]
    assert {chunk.kind for chunk in chunks} == {ChunkKind.LINE}
    assert [chunk.amount for chunk in chunks] == [Money(Decimal("25.50")), Money(Decimal("60.00"))]


@pytest.mark.req("RF-CO-04")
def test_como_mucho_50_lineas_las_primeras() -> None:
    lines = [_line(f"Partida número {n}") for n in range(MAX_LINE_CHUNKS + 30)]

    chunks = chunk_historical(_historical(lines=lines))

    assert len(chunks) == 1 + MAX_LINE_CHUNKS
    assert chunks[-1].text == f"Partida número {MAX_LINE_CHUNKS - 1}"
    assert [chunk.line_position for chunk in chunks] == [None, *range(MAX_LINE_CHUNKS)]


@pytest.mark.req("RF-CO-04")
@pytest.mark.parametrize(
    ("line_text", "significant"),
    [
        ("Cableado", True),
        ("Tubo PVC 20", True),
        ("Mo", False),
        ("12 x 3", False),
        ("A-12/B", False),
    ],
)
def test_linea_significativa(line_text: str, significant: bool) -> None:
    assert is_significant_line_text(line_text) is significant


# ------------------------------------------------------------ metadatos


@pytest.mark.req("RF-CO-04")
def test_metadatos_del_documento_en_cada_fragmento_e_importe_en_decimal() -> None:
    historical = _historical()

    chunks = chunk_historical(historical)

    for chunk in chunks:
        assert chunk.tenant_id == TENANT
        assert chunk.source_document_id == SOURCE
        assert chunk.historical_id == historical.id
        assert chunk.customer_id == CUSTOMER_ID
        assert chunk.issue_date == historical.issue_date
        assert chunk.document_kind is DocumentKind.INVOICE
        assert type(chunk.amount) is Money
        assert type(chunk.amount.amount) is Decimal
    # El del documento lleva la base imponible: la suma del desglose, no el total.
    assert chunks[0].amount == historical.base == Money(Decimal("1000.00"))


@pytest.mark.req("RF-CO-04")
def test_el_troceado_es_determinista() -> None:
    historical = _historical(subject="Cuadro eléctrico comunidad")

    assert chunk_historical(historical) == chunk_historical(historical)


@pytest.mark.req("RF-CO-04")
def test_el_texto_no_sale_en_el_repr() -> None:
    chunk = chunk_historical(_historical(subject="Reforma en Calle Alta 3"))[0]

    assert "Calle Alta" not in repr(chunk)
    assert "Construcciones Ruiz" not in repr(chunk)


# ------------------------------------------------------------ sin NIF (LLM08)


@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("LLM08")
def test_sin_nif_del_cliente_ni_del_emisor() -> None:
    chunks = chunk_historical(_historical(subject="Obra de Construcciones Ruiz"))

    for chunk in chunks:
        assert CUSTOMER_NIF not in _normalized(chunk.text)
        assert ISSUER_NIF not in _normalized(chunk.text)
        assert "Calle Alta" not in chunk.text  # tampoco el domicilio del cliente


@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("LLM08")
@pytest.mark.parametrize("tax_id", OTHER_TAX_IDS)
def test_un_nif_dentro_de_un_concepto_o_del_asunto_se_quita(tax_id: str) -> None:
    printed = "b-12345674"  # el del cliente, en otra forma
    lines = [_line(f"Instalación según pedido de {tax_id}"), _line(f"Revisión {printed}")]

    chunks = chunk_historical(_historical(lines=lines, subject=f"Obra para {tax_id}."))

    for chunk in chunks:
        assert _normalized(tax_id) not in _normalized(chunk.text)
        assert CUSTOMER_NIF not in _normalized(chunk.text)
    assert chunks[0].text.startswith("Factura. Asunto: Obra para. Cliente:")
    # Cada línea lleva delante el asunto, también sin el NIF.
    assert [chunk.text for chunk in chunks[1:]] == [
        "Obra para. Instalación según pedido de",
        "Obra para. Revisión",
    ]


@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("LLM08")
def test_una_referencia_que_parece_nif_pero_no_valida_se_conserva() -> None:
    # Con separadores solo se quita si el control cuadra: un número de pedido
    # no es un dato personal y puede ser lo que se busca.
    chunks = chunk_historical(_historical(lines=[_line("Pedido 12.345.678-A de material")]))

    assert chunks[1].text == "Pedido 12.345.678-A de material"


_WORDS = st.text(
    alphabet=st.sampled_from("abcdefghijklmnñopqrstuvwxyzáéíóúABCDEÑ0123456789 .,-/"),
    min_size=1,
    max_size=40,
)
_CONCEPT = (
    st.one_of(
        _WORDS,
        st.tuples(_WORDS, st.sampled_from((*OTHER_TAX_IDS, CUSTOMER_NIF, ISSUER_NIF)), _WORDS).map(
            " ".join
        ),
    )
    .map(str.strip)
    .filter(bool)
)


@pytest.mark.req("RF-CO-04")
@pytest.mark.owasp("LLM08")
@settings(max_examples=150, deadline=None)
@given(
    concepts=st.lists(_CONCEPT, min_size=1, max_size=70),
    subject=st.one_of(st.none(), _CONCEPT.map(lambda text: text[:200].strip()).filter(bool)),
)
def test_propiedades_del_troceado(concepts: list[str], subject: str | None) -> None:
    lines = [_line(concept, f"{n + 1}.00") for n, concept in enumerate(concepts)]
    historical = _historical(lines=lines, subject=" ".join(subject.split()) if subject else None)

    chunks = chunk_historical(historical)

    # Uno del documento, primero, y como mucho 50 de líneas, en orden y sin repetir.
    assert chunks[0].kind is ChunkKind.DOCUMENT
    assert 1 <= len(chunks) <= 1 + MAX_LINE_CHUNKS
    assert chunks[0].line_position is None
    positions = [chunk.line_position for chunk in chunks[1:] if chunk.line_position is not None]
    assert len(positions) == len(chunks) - 1
    assert positions == sorted(set(positions))
    assert all(0 <= position < len(lines) for position in positions)
    assert all(chunk.kind is ChunkKind.LINE for chunk in chunks[1:])
    assert len(chunks[0].text) <= MAX_DOCUMENT_CHUNK_LENGTH
    for chunk in chunks:
        # Ningún NIF: ni con su forma exacta ni los insertados, tal como se imprimieron.
        assert _ANY_TAX_ID.search(chunk.text) is None
        for tax_id in (*OTHER_TAX_IDS, CUSTOMER_NIF, ISSUER_NIF):
            assert tax_id.casefold() not in chunk.text.casefold()
        assert chunk.text == chunk.text.strip()
        assert type(chunk.amount.amount) is Decimal
    # Cada línea lleva el importe de su línea del histórico, tal cual.
    for chunk in chunks[1:]:
        assert chunk.line_position is not None
        assert chunk.amount == historical.lines[chunk.line_position].amount
    assert "Construcciones Ruiz" in chunks[0].text


@pytest.mark.req("RF-CO-04")
def test_el_asunto_va_en_el_documento_y_delante_de_cada_linea() -> None:
    # Con el asunto delante, la misma línea («Alicatado de paredes») deja de ser
    # idéntica en facturas de trabajos distintos (fase 3 del Bloque 5).
    subject = "Certificación n.º 3 de la obra «Reforma integral de local»"
    lines = [_line("Alicatado de paredes"), _line("Solado de gres porcelánico")]

    chunks = chunk_historical(_historical(lines=lines, subject=subject))

    assert f"Asunto: {subject}." in chunks[0].text
    assert [chunk.text for chunk in chunks[1:]] == [
        f"{subject}. Alicatado de paredes",
        f"{subject}. Solado de gres porcelánico",
    ]


@pytest.mark.req("RF-CO-04")
def test_sin_asunto_la_linea_es_solo_el_concepto() -> None:
    chunks = chunk_historical(_historical(lines=[_line("Alicatado de paredes")]))

    assert chunks[1].text == "Alicatado de paredes"
