"""Continuaciones de celda junto a su fila antes de seudonimizar (RN-11, RNF-17).

Las palabras se colocan a mano, como las daría pdfplumber: el concepto empieza
en x = 60, la columna de importes en x = 300 y cada línea baja 12 puntos.
"""

import pytest

from kapataz.application.interpretation.layout import join_cell_continuations
from kapataz.application.ports.pdf import TextWord
from kapataz.application.use_cases.read_document_text import DocumentPage, TextSource

pytestmark = [pytest.mark.req("RNF-17"), pytest.mark.req("RN-11")]

CHAR = 5


def _line(parts: list[tuple[int, str]], top: int) -> list[TextWord]:
    """Palabras de una línea: cada parte empieza en su x y sus palabras van seguidas."""
    words = []
    for start, text in parts:
        x = start
        for token in text.split():
            words.append(TextWord(token, x, top, x + CHAR * len(token), top + 9))
            x += CHAR * len(token) + 3
    return words


def _page(lines: list[list[tuple[int, str]]], *, source: TextSource = TextSource.TEXT_LAYER):
    words = [word for index, parts in enumerate(lines) for word in _line(parts, 100 + 12 * index)]
    text = "\n".join(" ".join(part for _, part in parts) for parts in lines)
    return DocumentPage(1, text, source, tuple(words))


ROW = [(20, "AL003"), (60, "Reparación en el local de Ruperta"), (300, "1,00 480,00 480,00")]


def test_la_continuacion_va_delante_de_los_importes():
    page = _page([ROW, [(60, "Villasante Ocaña")], [(20, "Base imponible 480,00")]])

    assert join_cell_continuations(page) == (
        "AL003 Reparación en el local de Ruperta Villasante Ocaña 1,00 480,00 480,00\n"
        "Base imponible 480,00"
    )


def test_varias_lineas_de_continuacion():
    page = _page([ROW, [(60, "Villasante Ocaña,")], [(60, "portal tres.")]])

    assert join_cell_continuations(page).startswith(
        "AL003 Reparación en el local de Ruperta Villasante Ocaña, portal tres. 1,00"
    )


def test_tambien_en_el_ocr():
    page = _page([ROW, [(60, "Villasante Ocaña")]], source=TextSource.OCR)

    assert "Ruperta Villasante Ocaña 1,00" in join_cell_continuations(page)


@pytest.mark.parametrize(
    "following",
    [
        # Fuera de la columna del concepto: empieza a la izquierda o invade los importes.
        [(10, "Observaciones generales")],
        [(60, "Texto largo que llega hasta la columna de los importes y la pisa")],
        # Con cifras o con dos puntos: es otra cosa (un total, un rótulo).
        [(60, "Suma 480,00")],
        [(60, "Forma de pago: transferencia")],
    ],
)
def test_lo_que_no_es_continuacion_se_queda_como_esta(following):
    page = _page([ROW, following])

    assert join_cell_continuations(page) == page.text


def test_una_linea_lejos_no_es_continuacion():
    words = _line(ROW, 100) + _line([(60, "Gracias por su confianza")], 160)
    text = "AL003 Reparación en el local de Ruperta 1,00 480,00 480,00\nGracias por su confianza"
    page = DocumentPage(1, text, TextSource.TEXT_LAYER, tuple(words))

    assert join_cell_continuations(page) == text


def test_una_fila_sin_dos_importes_no_es_una_fila():
    page = _page([[(20, "Tel."), (60, "612 34 56 78")], [(60, "Villasante Ocaña")]])

    assert join_cell_continuations(page) == page.text


def test_la_cola_empieza_en_el_hueco_de_columna():
    # «de 7» es del concepto: el «7» va pegado al texto, no tras el hueco de columna.
    row = [(60, "Foco empotrable de 7"), (300, "10,00 13,98 139,80")]
    page = _page([row, [(60, "W, luz neutra.")]])

    assert join_cell_continuations(page) == (
        "Foco empotrable de 7 W, luz neutra. 10,00 13,98 139,80"
    )


def test_sin_cajas_o_si_no_casan_no_se_toca():
    text = "AL003 Reparación de Ruperta 1,00 480,00 480,00\nVillasante Ocaña"
    assert join_cell_continuations(DocumentPage(1, text, TextSource.TEXT_LAYER)) == text
    page = _page([ROW, [(60, "Villasante Ocaña")]])
    mismatched = DocumentPage(1, page.text.replace("Ocaña", "Ocana"), page.source, page.words)

    assert join_cell_continuations(mismatched) == mismatched.text
