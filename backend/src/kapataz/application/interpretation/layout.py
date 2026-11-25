"""Celdas de tabla partidas en varias líneas: se juntan con su fila (RN-11, ADR-030).

En una tabla, el concepto que no cabe en su celda sigue en la línea de abajo,
y el lector de PDF (o el OCR) lo da después de los importes de la fila::

    AL003 Demolición de tabique de 58,50 9,71 568,04
    ladrillo con medios manuales.

Un nombre partido así («...en el local de Ana» / «Pérez Gil») no lo reconoce
la seudonimización, que trabaja línea a línea. Por eso, antes de seudonimizar,
la continuación se pone en su sitio, delante de los importes::

    AL003 Demolición de tabique de ladrillo con medios manuales. 58,50 9,71 568,04

Solo se junta lo que la geometría de la página confirma, con las cajas de las
palabras del lector (pdfplumber o el TSV de Tesseract):

- la fila termina en una cola de cifras con al menos dos importes («9,71»);
- la línea siguiente no tiene cifras ni dos puntos, cabe entera en la columna
  del concepto (empieza donde el concepto o más a la derecha y acaba antes de
  la primera cifra de la cola) y está justo debajo (como mucho, a línea y
  media de la anterior).

Sin cajas, o si las palabras no casan con el texto, la página queda como está.
El texto que resulta es el que se seudonimiza y el que ve el modelo; las
cajas de las palabras no cambian, y con ellas se sitúan los campos.
"""

import re
from collections.abc import Sequence
from typing import Final

from kapataz.application.ports.pdf import TextWord
from kapataz.application.use_cases.read_document_text import DocumentPage

MIN_TAIL_AMOUNTS: Final = 2
MAX_CONTINUATION_WORDS: Final = 14
# Distancia máxima entre una línea y la siguiente, en alturas de línea.
MAX_LINE_GAP: Final = 1.5
# Holgura, en puntos, para comparar columnas, y hueco mínimo entre dos columnas
# (un espacio entre palabras mide 2 o 3 puntos con letra de 9 a 10 puntos).
_COLUMN_SLACK: Final = 3
COLUMN_GAP: Final = 8
_AMOUNT = re.compile(r"^-?\d{1,3}(?:\.\d{3})*,\d{2}€?$|^-?\d+,\d{2}€?$")
_NUMBER = re.compile(r"^-?\d[\d.,]*%?€?$")
# Lo que acompaña a las cifras en la cola: unidades y signos («h», «m²», «ud», «€», «%»).
_UNIT = re.compile(r"^(?:€|%|[a-zA-Zµ]{1,3}[²³]?\.?)$")
_ARTICLE_CODE = re.compile(r"^[A-Z]{1,5}[-.]?\d{1,6}$")
_DIGIT = re.compile(r"\d")


def _align(lines: Sequence[str], words: Sequence[TextWord]) -> list[list[TextWord]] | None:
    """Las palabras de cada línea, en orden. None si el texto y las cajas no casan."""
    aligned: list[list[TextWord]] = []
    position = 0
    for line in lines:
        current: list[TextWord] = []
        for token in line.split():
            if position >= len(words) or words[position].text != token:
                return None
            current.append(words[position])
            position += 1
        aligned.append(current)
    return aligned if position == len(words) else None


def _tail_start(tokens: Sequence[str], row: Sequence[TextWord]) -> int | None:
    """Dónde empieza la cola de cifras de una fila, o None si la línea no es una fila.

    La cola son las cifras y unidades del final. Empieza en la primera cifra
    que va después de un hueco de columna; si no hay ninguno, en la primera
    cifra: «...empotrable de 7 | 10,00 13,98 139,80» deja el «7» en el concepto.
    """
    start = len(tokens)
    while start > 0 and (_NUMBER.match(tokens[start - 1]) or _UNIT.match(tokens[start - 1])):
        start -= 1
    # La cola empieza por una cifra: una unidad suelta delante es parte del concepto.
    while start < len(tokens) and not _NUMBER.match(tokens[start]):
        start += 1
    for candidate in range(max(start, 1), len(tokens)):
        gap = row[candidate].x0 - row[candidate - 1].x1
        if _NUMBER.match(tokens[candidate]) and gap >= COLUMN_GAP:
            start = candidate
            break
    lead = tokens[:start]
    amounts = sum(bool(_AMOUNT.match(token)) for token in tokens[start:])
    has_words = any(re.search(r"[^\W\d_]{2}", token) for token in lead)
    if amounts < MIN_TAIL_AMOUNTS or not has_words:
        return None
    return start


def _concept_left(row: Sequence[TextWord]) -> int:
    """Borde izquierdo del concepto: después del código de artículo, si lo hay."""
    if len(row) > 1 and _ARTICLE_CODE.match(row[0].text):
        return row[1].x0
    return row[0].x0


def _continues(
    line: str, words: Sequence[TextWord], above: TextWord, left: int, right: int
) -> bool:
    if not words or _DIGIT.search(line) or ":" in line or len(words) > MAX_CONTINUATION_WORDS:
        return False
    height = max(1, above.bottom - above.top)
    if words[0].top - above.bottom > MAX_LINE_GAP * height:
        return False
    return all(
        word.x0 >= left - _COLUMN_SLACK and word.x1 <= right - _COLUMN_SLACK for word in words
    )


def join_cell_continuations(page: DocumentPage) -> str:
    """El texto de la página con las continuaciones de celda junto a su fila."""
    if not page.words:
        return page.text
    lines = page.text.split("\n")
    aligned = _align(lines, page.words)
    if aligned is None:
        return page.text
    output: list[str] = []
    index = 0
    while index < len(lines):
        tokens = lines[index].split()
        start = _tail_start(tokens, aligned[index]) if aligned[index] else None
        if start is None:
            output.append(lines[index])
            index += 1
            continue
        row = aligned[index]
        left, right = _concept_left(row), row[start].x0
        above = row[0]
        extra: list[str] = []
        following = index + 1
        while following < len(lines) and _continues(
            lines[following], aligned[following], above, left, right
        ):
            extra.append(" ".join(lines[following].split()))
            above = aligned[following][0]
            following += 1
        if not extra:
            output.append(lines[index])
            index += 1
            continue
        output.append(" ".join([*tokens[:start], *extra, *tokens[start:]]))
        index = following
    return "\n".join(output)
