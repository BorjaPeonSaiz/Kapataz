"""Troceado de un documento en fragmentos para la búsqueda (ADR-007).

Qué se indexa (ADR-007, «Ajustes aprobados el 01/12/2026»; Borja, 01/12/2026):

- solo el histórico aprobado (``HistoricalInvoice`` y ``HistoricalQuote``):
  lo que no está aprobado no cuenta (RN-08), y por eso el troceado parte del
  histórico y no de la extracción;
- la última versión **enviada** de un presupuesto de la app (``chunk_quote``;
  Borja, 10/12/2026, D10 del Bloque 7): un borrador aún no es un trabajo
  ofrecido. Con los mismos criterios y el mismo texto que uno del histórico,
  para que compitan en igualdad en la búsqueda. Las condiciones no entran: se
  repiten en todos y no describen el trabajo;
- una factura **emitida** con la app (``chunk_invoice``; ADR-007, «Bloque 8»),
  con el mismo texto: de una final, solo los trabajos, sin las líneas que
  restan las fases anteriores. Qué facturas se indexan lo decide
  ``IndexInvoice``;
- **un fragmento por documento** (``line_position`` None): el tipo, el asunto, el cliente
  tal como figura en el papel y los textos de las líneas significativas, en
  ese orden, para que si el modelo de embeddings recorta el texto pierda las
  últimas líneas y no el asunto;
- **uno por línea significativa**, con la posición de la línea en el
  histórico (desde 0): el asunto del trabajo, si consta, y el texto de la línea
  («Reforma de baño. Alicatado de paredes»). Como mucho ``MAX_LINE_CHUNKS``,
  las primeras del documento.

Lo que **no** entra en el texto:

- ningún NIF: ni el del cliente ni el del emisor, que no se copian, ni uno que
  aparezca dentro del texto de una línea o del asunto, que se quita (también
  si lo esconden caracteres de compatibilidad o de formato; ``tax_id_spans``);
- el domicilio del cliente y los datos del emisor, que no describen el trabajo;
- importes, cantidades y precios: van como metadato ``amount``, en ``Money``
  (Decimal), y nunca en el texto que se vectoriza, donde solo meterían ruido.

Una **línea significativa** es una cuyo texto (la descripción de la línea)
tiene al menos una palabra de tres letras (no solo un código o una cifra) y
no repite el de otra línea anterior del mismo documento (sin distinguir
mayúsculas ni tildes). Estos criterios y el formato del texto se ajustaron
con las 60 consultas de desarrollo de ``evals/retrieval/``, nunca con las 40
de prueba, que ``qa-testing`` escribió a ciegas después (ADR-007,
«Precisiones de la fase 3», punto 4; docs/04 §4.3).

En el código, el texto de una línea es ``line_text``: «concepto», en el
glosario, es la partida del catálogo (``CatalogItem``). En el texto del
fragmento del documento sí se rotulan «Conceptos», que es como lo lee el
usuario y como se midió la búsqueda.

Son funciones puras: el mismo documento da siempre los mismos fragmentos.
"""

__all__ = [
    "MAX_DOCUMENT_CHUNK_LENGTH",
    "MAX_LINE_CHUNKS",
    "chunk_historical",
    "chunk_invoice",
    "chunk_quote",
    "is_significant_line_text",
    "tax_id_spans",
]

import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Final

from kapataz.application.ports.search import Chunk, ChunkKind
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.billing.money import sum_money
from kapataz.domain.billing.quote import Quote, QuoteVersion
from kapataz.domain.compatible_text import compatible_view, original_span
from kapataz.domain.customers.model import Customer
from kapataz.domain.customers.tax_id import (
    TAX_ID_SHAPE,
    merge_spans,
    printed_tax_id_spans,
    registered_tax_id_pattern,
)
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.historical import HistoricalInvoice, HistoricalQuote
from kapataz.domain.spain_time import spain_date

MAX_LINE_CHUNKS: Final = 50
# El fragmento del documento: unas 300 palabras. Los modelos candidatos
# recortan antes (MiniLM, a 128 tokens), pero la búsqueda de texto lo usa
# entero. Con 50 líneas de hasta 1000 caracteres no cabría todo: se cortan
# las últimas enteras, nunca a mitad.
MAX_DOCUMENT_CHUNK_LENGTH: Final = 2000

_KIND_LABEL: Final = {DocumentKind.INVOICE: "Factura", DocumentKind.QUOTE: "Presupuesto"}
_WORD_OF_THREE_LETTERS = re.compile(r"[^\W\d_]{3,}")
_SPACE_BEFORE_PUNCTUATION = re.compile(r" ([.,;:])")

type Historical = HistoricalInvoice | HistoricalQuote


def chunk_historical(historical: Historical) -> tuple[Chunk, ...]:
    """Los fragmentos de un documento del histórico: el del documento y uno por línea."""
    document_kind = (
        DocumentKind.INVOICE if isinstance(historical, HistoricalInvoice) else DocumentKind.QUOTE
    )
    pieces = _pieces(
        document_kind,
        subject=historical.subject,
        customer=historical.customer.name,
        descriptions=[line.description for line in historical.lines],
        scrub=_tax_id_scrubber(historical),
    )
    return tuple(
        Chunk(
            tenant_id=historical.tenant_id,
            source_document_id=historical.source_document_id,
            historical_id=historical.id,
            line_position=piece.line_position,
            kind=piece.kind,
            text=piece.text,
            document_kind=document_kind,
            customer_id=historical.customer_id,
            issue_date=historical.issue_date,
            amount=historical.base
            if piece.line_position is None
            else historical.lines[piece.line_position].amount,
        )
        for piece in pieces
    )


def chunk_quote(quote: Quote, version: QuoteVersion, customer: Customer) -> tuple[Chunk, ...]:
    """Los fragmentos de una versión enviada de un presupuesto de la app.

    La fecha es la del envío en España, que es la del presupuesto (D1 de
    ``docs/07``), y los importes, los que calcula el dominio. Una versión sin
    enviar no se trocea: lanza ``ValueError``.
    """
    if version.sent_at is None:
        msg = "Solo se indexa una versión enviada."
        raise ValueError(msg)
    pieces = _pieces(
        DocumentKind.QUOTE,
        subject=version.subject,
        customer=customer.name,
        descriptions=[line.description for line in version.lines],
        scrub=_Scrubber([] if customer.tax_id is None else [customer.tax_id.value]),
    )
    chunks: list[Chunk] = []
    for piece in pieces:
        position = piece.line_position
        amount = version.base if position is None else version.lines[position].priced_base
        if amount is None:  # pragma: no cover - una versión enviada tiene todos sus precios
            continue
        chunks.append(
            Chunk(
                tenant_id=quote.tenant_id,
                quote_version_id=version.id,
                line_position=position,
                kind=piece.kind,
                text=piece.text,
                document_kind=DocumentKind.QUOTE,
                customer_id=quote.customer_id,
                issue_date=spain_date(version.sent_at),
                amount=amount,
            )
        )
    return tuple(chunks)


def chunk_invoice(invoice: Invoice, customer: Customer) -> tuple[Chunk, ...]:
    """Los fragmentos de una factura emitida con la app.

    Solo sus trabajos: las líneas que restan una fase anterior
    (``prior_invoice_id``) no describen nada nuevo. La fecha es la de
    expedición y la base del documento, la suma de las líneas troceadas, que
    calcula el dominio: en una final, lo que vale la obra y no lo que queda por
    cobrar. El texto lleva el nombre de ahora del cliente, como un presupuesto,
    y no el copiado en la factura: cambiar el nombre reindexa sus documentos.
    Un borrador no se trocea: lanza ``ValueError``.
    """
    if not invoice.is_issued or invoice.issue_date is None:
        msg = "Solo se indexa una factura emitida."
        raise ValueError(msg)
    works = [
        (position, line)
        for position, line in enumerate(invoice.lines)
        if line.prior_invoice_id is None
    ]
    tax_ids = {
        tax_id.value
        for tax_id in (
            customer.tax_id,
            None if invoice.recipient is None else invoice.recipient.tax_id,
        )
        if tax_id is not None
    }
    pieces = _pieces(
        DocumentKind.INVOICE,
        subject=invoice.description,
        customer=customer.name,
        descriptions=[line.description for _, line in works],
        scrub=_Scrubber(sorted(tax_ids)),
    )
    return tuple(
        Chunk(
            tenant_id=invoice.tenant_id,
            invoice_id=invoice.id,
            # La posición de la línea en la factura, no entre los trabajos.
            line_position=None if piece.line_position is None else works[piece.line_position][0],
            kind=piece.kind,
            text=piece.text,
            document_kind=DocumentKind.INVOICE,
            customer_id=invoice.customer_id,
            issue_date=invoice.issue_date,
            amount=sum_money(line.base for _, line in works)
            if piece.line_position is None
            else works[piece.line_position][1].base,
        )
        for piece in pieces
    )


@dataclass(frozen=True, slots=True)
class _Piece:
    """Un fragmento sin los metadatos de su documento. ``line_position``, desde 0."""

    line_position: int | None
    kind: ChunkKind
    text: str = field(repr=False)


def _pieces(
    document_kind: DocumentKind,
    *,
    subject: str | None,
    customer: str,
    descriptions: Iterable[str],
    scrub: "_Scrubber",
) -> tuple[_Piece, ...]:
    """El fragmento del documento y los de sus líneas, iguales para cualquier origen."""
    selected = _significant_line_texts(scrub(text) for text in descriptions)[:MAX_LINE_CHUNKS]
    subject = None if subject is None else scrub(subject)
    document_text = _document_text(
        document_kind,
        subject=subject,
        customer=scrub(customer),
        line_texts=[text for _, text in selected],
    )
    return (
        _Piece(None, ChunkKind.DOCUMENT, document_text),
        *(
            _Piece(position, ChunkKind.LINE, _line_text(subject, text))
            for position, text in selected
        ),
    )


def is_significant_line_text(text: str) -> bool:
    """Si el texto de una línea describe algo: al menos una palabra de tres letras."""
    return _WORD_OF_THREE_LETTERS.search(text) is not None


def _significant_line_texts(texts: Iterable[str]) -> list[tuple[int, str]]:
    """(índice de la línea, texto) de las significativas, sin repetir texto.

    Los textos llegan ya sin NIF y con un solo espacio (``_Scrubber``).
    """
    seen: set[str] = set()
    result: list[tuple[int, str]] = []
    for index, text in enumerate(texts):
        key = _comparison_key(text)
        if not is_significant_line_text(text) or key in seen:
            continue
        seen.add(key)
        result.append((index, text))
    return result


def _line_text(subject: str | None, line_text: str) -> str:
    """El fragmento de una línea: el asunto del trabajo y, detrás, el texto de la línea.

    Sin el asunto, «Alicatado de paredes» era el mismo texto, y el mismo
    vector, en todas las facturas que lo llevan: empataban, y una consulta
    como «manchas de humedad en la pared» caía en cualquiera de ellas. Con el
    asunto delante, la línea dice de qué trabajo es (fase 3 del Bloque 5,
    docs/04 §4.3, «Troceado con contexto»).
    """
    if not subject:
        return line_text
    return f"{subject if subject.endswith('.') else f'{subject}.'} {line_text}"


def _document_text(
    kind: DocumentKind, *, subject: str | None, customer: str, line_texts: list[str]
) -> str:
    # El asunto y el cliente ya llegan con un solo espacio (``_Scrubber``); uno
    # que solo era un NIF llega vacío y no se rotula.
    parts = [_KIND_LABEL[kind]]
    if subject:
        parts.append(f"Asunto: {subject}")
    if customer:
        parts.append(f"Cliente: {customer}")
    # El tipo, un asunto de 200 caracteres y un nombre de 1000 caben siempre.
    head = " ".join(part if part.endswith(".") else f"{part}." for part in parts)
    included = list(_fitting(line_texts, budget=MAX_DOCUMENT_CHUNK_LENGTH - len(head)))
    if not included:
        return head
    return f"{head} Conceptos: {'; '.join(included)}."


def _fitting(line_texts: list[str], *, budget: int) -> Iterator[str]:
    """Los primeros textos enteros que caben, con « Conceptos: », «; » y el punto final."""
    used = len(" Conceptos: .")
    for position, line_text in enumerate(line_texts):
        cost = len(line_text) + (len("; ") if position else 0)
        if used + cost > budget:
            return
        used += cost
        yield line_text


def _tax_id_scrubber(historical: Historical) -> "_Scrubber":
    printed = [
        party.tax_id
        for party in (historical.customer, historical.issuer)
        if party is not None and party.tax_id is not None
    ]
    return _Scrubber(printed)


class _Scrubber:
    """Quita de un texto los NIF: los impresos del documento y cualquiera con forma de NIF."""

    def __init__(self, printed_tax_ids: list[str]) -> None:
        # Los del documento, con cualquier separador (también un guion entre
        # cifras): el mismo criterio que el diccionario de la seudonimización.
        patterns = [
            registered_tax_id_pattern(tax_id)
            for tax_id in sorted(set(printed_tax_ids), key=len, reverse=True)
            if any(char.isalnum() for char in tax_id)
        ]
        self._known = re.compile("|".join(patterns), re.IGNORECASE) if patterns else None

    def __call__(self, text: str) -> str:
        # Primero, un solo espacio: el fragmento se guarda así, y «12  345 678 Z»
        # quedaría como un NIF al juntar los espacios después.
        text = _single_spaced(text)
        if self._known is not None:
            known = self._known
            text = _blanked(text, _in_text_and_view(text, lambda t: _match_spans(known, t)))
        text = _blanked(text, tax_id_spans(text))
        # Sin el NIF, «ref. 12345678Z.» queda «ref. .»: el signo vuelve a su palabra.
        return _SPACE_BEFORE_PUNCTUATION.sub(r"\1", _single_spaced(text))


def tax_id_spans(text: str) -> list[tuple[int, int]]:
    """Tramos de ``text`` con un NIF que el troceado quita, ordenados y sin solapes.

    Los impresos con separadores solo si validan (un número de pedido
    parecido se conserva) y cualquiera escrito de corrido con la forma de un
    NIF, aunque no valide. Con la misma detección que la seudonimización
    (``printed_tax_id_spans`` y ``TAX_ID_SHAPE``, del dominio), pero sin sus
    filtros de fechas e importes: en un texto con un solo espacio, lo que se
    quita aquí incluye lo que se tapa antes de llamar a Claude (R5-01).

    Se busca también en la vista compatible (``compatible_view``): un guion
    blando o un espacio de anchura cero dentro del NIF, o unas cifras de ancho
    completo, no lo esconden (hallazgo S5-11).
    """
    return _in_text_and_view(text, _tax_id_spans_in)


def _tax_id_spans_in(text: str) -> list[tuple[int, int]]:
    return [*printed_tax_id_spans(text), *_match_spans(TAX_ID_SHAPE, text)]


def _match_spans(pattern: re.Pattern[str], text: str) -> list[tuple[int, int]]:
    return [match.span() for match in pattern.finditer(text) if match.end() > match.start()]


def _in_text_and_view(
    text: str, find: Callable[[str], list[tuple[int, int]]]
) -> list[tuple[int, int]]:
    """Lo que encuentra ``find`` en el texto y en su vista compatible, en posiciones del texto."""
    spans = find(text)
    view, positions = compatible_view(text)
    if view != text:
        spans = [*spans, *(original_span(positions, start, end) for start, end in find(view))]
    return merge_spans(spans)


def _blanked(text: str, spans: list[tuple[int, int]]) -> str:
    """Cambia por un espacio cada tramo (ordenados y sin solapes)."""
    kept: list[str] = []
    position = 0
    for start, end in spans:
        kept.append(text[position:start])
        kept.append(" ")
        position = end
    kept.append(text[position:])
    return "".join(kept)


def _single_spaced(text: str) -> str:
    return " ".join(text.split())


def _comparison_key(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))
