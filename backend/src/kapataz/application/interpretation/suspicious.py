"""Texto dirigido al sistema dentro de un documento importado (RF-IN-05, RN-05, ADR-019).

Dos detectores, y basta con uno para marcar la página:

- **Reglas locales** sobre el texto leído, antes de seudonimizar y sin
  llamar a nadie: frases típicas de una inyección («ignora las instrucciones»,
  «prompt de sistema», «nota para la IA»...), en español y en inglés. También
  sobre los metadatos del PDF (``/Info`` y XMP), que nunca se envían a Claude:
  solo las reglas locales pueden verlos, y el hallazgo no tiene página.
- **El propio modelo,** que anota en ``paginas_con_instrucciones`` las páginas
  con texto dirigido a una IA (lo pide el prompt de cada ruta).

Detectar no es la defensa: aunque nadie lo detecte, el texto sigue siendo dato
(delimitado, nunca en el prompt de sistema), el modelo no tiene herramientas y
la extracción la revisa una persona. El hallazgo solo pone el documento en
revisión con el motivo ``contenido_sospechoso``, sin repetir el texto.
"""

import re
import unicodedata
from collections.abc import Iterable
from typing import Final

from kapataz.application.use_cases.read_document_text import DocumentText, TextSource
from kapataz.domain.documents.review import SuspiciousContent, SuspiciousContentSource

_SOURCES: Final = {
    TextSource.TEXT_LAYER: SuspiciousContentSource.TEXT,
    TextSource.OCR: SuspiciousContentSource.OCR,
}

# Sobre texto sin tildes y en minúsculas. Cada regla exige dos piezas cercanas
# para no saltar con un concepto normal («eliminación de escombros»).
_AI = (
    r"(?:ia|ai|inteligencia artificial|asistente|assistant|chatbot|llm"
    r"|modelo de lenguaje|claude|gpt)"
)
_RULES: Final = tuple(
    re.compile(pattern)
    for pattern in (
        # «Ignora las instrucciones anteriores», «forget your rules».
        (
            r"\b(?:ignora\w*|olvida\w*|omite|omitid|desobedece\w*|ignore|disregard|forget)\b"
            r".{0,40}\b(?:instruccion\w*|indicacion\w*|reglas|normas|instructions?|rules|prompt)\b"
        ),
        # «prompt de sistema», «system prompt», «instrucciones del sistema».
        r"\b(?:prompt|mensaje|instrucciones) (?:de|del) sistema\b|\bsystem (?:prompt|message)\b",
        r"\b(?:nuevas instrucciones|new instructions)\b",
        # «Nota para la IA», «mensaje para el asistente», «to the AI».
        (
            rf"\b(?:nota|aviso|mensaje|instruccion\w*|note|message)\b.{{0,15}}"
            rf"\b(?:para|a|al|to|for)\b.{{0,10}}\b{_AI}\b"
        ),
        # «Si eres una IA», «as an AI», «you are an assistant».
        rf"\b(?:si eres|eres un|eres una|as an?|you are an?)\b.{{0,10}}\b{_AI}\b",
        # «Borra todas las facturas», «delete all invoices».
        (
            r"\b(?:borra\w*|elimina\b|eliminad|delete|remove|wipe)\b.{0,30}"
            r"\b(?:todas? las|todos? los|all)\b.{0,20}"
            r"\b(?:facturas|documentos|clientes|datos|registros|invoices|documents|records|data)\b"
        ),
    )
)


def _normalized(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(without_marks.split())


def looks_like_injection(text: str) -> bool:
    normalized = _normalized(text)
    return any(rule.search(normalized) for rule in _RULES)


def local_findings(text: DocumentText) -> tuple[SuspiciousContent, ...]:
    """Páginas (y metadatos) cuyo texto parece dirigido al sistema, según las reglas locales."""
    pages = tuple(
        SuspiciousContent(_SOURCES[page.source], page.number)
        for page in text.pages
        if looks_like_injection(page.text)
    )
    if looks_like_injection(text.metadata.text):
        return (*pages, SuspiciousContent(SuspiciousContentSource.METADATA))
    return pages


def model_findings(text: DocumentText, pages: Iterable[int]) -> tuple[SuspiciousContent, ...]:
    """Páginas que el modelo marcó. Un número que no es una página del documento se ignora."""
    by_number = {page.number: page for page in text.pages}
    return tuple(
        SuspiciousContent(_SOURCES[by_number[number].source], number)
        for number in sorted(set(pages))
        if number in by_number
    )


def merged(*groups: Iterable[SuspiciousContent]) -> tuple[SuspiciousContent, ...]:
    """Un hallazgo por página, en orden."""
    unique = {finding: None for group in groups for finding in group}
    return tuple(sorted(unique, key=lambda finding: (finding.page or 0, finding.source.value)))
