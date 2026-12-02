"""Troceado de un documento aprobado del histórico en fragmentos (ADR-007).

Qué se indexa (ADR-007, «Ajustes aprobados el 01/12/2026»; Borja, 01/12/2026):

- solo el histórico aprobado (``HistoricalInvoice`` y ``HistoricalQuote``):
  lo que no está aprobado no cuenta (RN-08), y por eso el troceado parte del
  histórico y no de la extracción;
- **un fragmento por documento** (``line_position`` None): el tipo, el asunto, el cliente
  tal como figura en el papel y los conceptos de las líneas significativas, en
  ese orden, para que si el modelo de embeddings recorta el texto pierda los
  últimos conceptos y no el asunto;
- **uno por línea significativa**, con la posición de la línea en el
  histórico (desde 0): el concepto. Como mucho ``MAX_LINE_CHUNKS``, las
  primeras del documento.

Lo que **no** entra en el texto:

- ningún NIF: ni el del cliente ni el del emisor, que no se copian, ni uno que
  aparezca dentro de un concepto o del asunto, que se quita;
- el domicilio del cliente y los datos del emisor, que no describen el trabajo;
- importes, cantidades y precios: van como metadato ``amount``, en ``Money``
  (Decimal), y nunca en el texto que se vectoriza, donde solo meterían ruido.

Una **línea significativa** es una cuyo concepto tiene al menos una palabra
de tres letras (no solo un código o una cifra) y que no repite el concepto de
otra línea anterior del mismo documento (sin distinguir mayúsculas ni
tildes). Estos criterios y el formato del texto se ajustan con las 20
consultas de desarrollo de ``evals/retrieval/`` (docs/04 §4.3), nunca con las
40 de prueba.

Es una función pura: el mismo histórico da siempre los mismos fragmentos.
"""

__all__ = [
    "MAX_DOCUMENT_CHUNK_LENGTH",
    "MAX_LINE_CHUNKS",
    "chunk_historical",
    "is_significant_concept",
]

import re
import unicodedata
from collections.abc import Iterable, Iterator
from typing import Final

from kapataz.application.ports.search import Chunk, ChunkKind
from kapataz.domain.billing.money import Money
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.historical import HistoricalInvoice, HistoricalQuote

MAX_LINE_CHUNKS: Final = 50
# El fragmento del documento: unas 300 palabras. Los modelos candidatos
# recortan antes (MiniLM, a 128 tokens), pero la búsqueda de texto lo usa
# entero. Con 50 conceptos de hasta 1000 caracteres no cabría todo: se cortan
# los últimos conceptos enteros, nunca a mitad.
MAX_DOCUMENT_CHUNK_LENGTH: Final = 2000

_KIND_LABEL: Final = {DocumentKind.INVOICE: "Factura", DocumentKind.QUOTE: "Presupuesto"}
_WORD_OF_THREE_LETTERS = re.compile(r"[^\W\d_]{3,}")
# NIF con su forma exacta (DNI, NIE, K/L/M y CIF), aunque el control no cuadre:
# uno mal escrito sigue identificando a alguien. El mismo criterio que la
# seudonimización (``STRICT_TAX_ID_PATTERN``), que vive en infrastructure.
_TAX_ID = re.compile(
    r"(?<![A-Za-z0-9])(?:\d{8}[A-Z]|[XYZKLM]\d{7}[A-Z]|[ABCDEFGHJNPQRSUVW]\d{7}[0-9A-J])"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)
# Lo que puede separar los caracteres de un NIF impreso: «B-12.345.674».
_TAX_ID_SEPARATOR: Final = r"[\s./\-]?"
# NIF con separadores de cualquiera («12.345.678-Z», «B-39.145.198»): solo si
# el control cuadra, como en la seudonimización, para no comerse un número de
# pedido o una referencia que se le parezca. Se busca desde cada posición
# (dentro de un «lookahead») y con cada largo por separado (letra y 7 cifras,
# u 8 cifras, más el control): un candidato que no valida no tapa a un NIF que
# empieza dentro («3 12.345.678», de «Pedido 3 12.345.678-Z») ni al más corto
# que empieza en el mismo sitio («B-12.345.674 y», de «B-12.345.674 y otros»).
_SEPARATED_TAX_IDS: Final = tuple(
    re.compile(
        r"(?<![A-Za-z0-9])"
        rf"(?=((?:[A-Z][\s./\-]?)?\d(?:[\s./]?\d){{{digits - 1}}}[\s./\-]?[A-Z0-9])"
        r"(?![A-Za-z0-9]))",
        re.IGNORECASE,
    )
    for digits in (7, 8)
)
_SPACE_BEFORE_PUNCTUATION = re.compile(r" ([.,;:])")

type Historical = HistoricalInvoice | HistoricalQuote


def chunk_historical(historical: Historical) -> tuple[Chunk, ...]:
    """Los fragmentos de un documento del histórico: el del documento y uno por línea."""
    document_kind = (
        DocumentKind.INVOICE if isinstance(historical, HistoricalInvoice) else DocumentKind.QUOTE
    )
    scrub = _tax_id_scrubber(historical)
    selected = _significant_concepts(scrub(line.description) for line in historical.lines)[
        :MAX_LINE_CHUNKS
    ]

    def chunk(line_position: int | None, kind: ChunkKind, text: str, amount: Money) -> Chunk:
        return Chunk(
            tenant_id=historical.tenant_id,
            source_document_id=historical.source_document_id,
            historical_id=historical.id,
            line_position=line_position,
            kind=kind,
            text=text,
            document_kind=document_kind,
            customer_id=historical.customer_id,
            issue_date=historical.issue_date,
            amount=amount,
        )

    document_text = _document_text(
        document_kind,
        subject=None if historical.subject is None else scrub(historical.subject),
        customer=scrub(historical.customer.name),
        concepts=[text for _, text in selected],
    )
    return (
        chunk(None, ChunkKind.DOCUMENT, document_text, historical.base),
        *(
            chunk(position, ChunkKind.LINE, text, historical.lines[position].amount)
            for position, text in selected
        ),
    )


def is_significant_concept(text: str) -> bool:
    """Si un concepto describe algo: al menos una palabra de tres letras."""
    return _WORD_OF_THREE_LETTERS.search(text) is not None


def _significant_concepts(descriptions: Iterable[str]) -> list[tuple[int, str]]:
    """(índice de la línea, concepto) de las significativas, sin repetir concepto."""
    seen: set[str] = set()
    result: list[tuple[int, str]] = []
    for index, description in enumerate(descriptions):
        text = _single_spaced(description)
        key = _comparison_key(text)
        if not is_significant_concept(text) or key in seen:
            continue
        seen.add(key)
        result.append((index, text))
    return result


def _document_text(
    kind: DocumentKind, *, subject: str | None, customer: str, concepts: list[str]
) -> str:
    parts = [_KIND_LABEL[kind]]
    if subject is not None and (subject := _single_spaced(subject)):
        parts.append(f"Asunto: {subject}")
    if customer := _single_spaced(customer):
        parts.append(f"Cliente: {customer}")
    # El tipo, un asunto de 200 caracteres y un nombre de 1000 caben siempre.
    head = " ".join(part if part.endswith(".") else f"{part}." for part in parts)
    included = list(_fitting(concepts, budget=MAX_DOCUMENT_CHUNK_LENGTH - len(head)))
    if not included:
        return head
    return f"{head} Conceptos: {'; '.join(included)}."


def _fitting(concepts: list[str], *, budget: int) -> Iterator[str]:
    """Los primeros conceptos enteros que caben, con « Conceptos: », «; » y el punto final."""
    used = len(" Conceptos: .")
    for position, concept in enumerate(concepts):
        cost = len(concept) + (len("; ") if position else 0)
        if used + cost > budget:
            return
        used += cost
        yield concept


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
        patterns = [
            _TAX_ID_SEPARATOR.join(re.escape(char) for char in tax_id)
            for tax_id in sorted(set(printed_tax_ids), key=len, reverse=True)
            if tax_id
        ]
        self._known = (
            re.compile(rf"(?<![A-Za-z0-9])(?:{'|'.join(patterns)})(?![A-Za-z0-9])", re.IGNORECASE)
            if patterns
            else None
        )

    def __call__(self, text: str) -> str:
        # Primero, un solo espacio: el fragmento se guarda así, y «12  345 678 Z»
        # (dos espacios, que no casan con un separador) quedaría como un NIF.
        text = _single_spaced(text)
        if self._known is not None:
            text = self._known.sub(" ", text)
        text = _drop_separated_tax_ids(text)
        # Sin el NIF, «ref. 12345678Z.» queda «ref. .»: el signo vuelve a su palabra.
        return _SPACE_BEFORE_PUNCTUATION.sub(r"\1", _single_spaced(_TAX_ID.sub(" ", text)))


def _drop_separated_tax_ids(text: str) -> str:
    """Cambia por un espacio cada NIF con separadores que valida; los que se solapan, juntos."""
    spans = sorted(
        match.span(1)
        for pattern in _SEPARATED_TAX_IDS
        for match in pattern.finditer(text)
        if TaxId.from_printed(match.group(1)) is not None
    )
    kept: list[str] = []
    position = 0
    for start, end in spans:
        if end <= position:
            continue
        if start >= position:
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
