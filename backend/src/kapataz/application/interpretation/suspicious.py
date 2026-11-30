"""Texto dirigido al sistema dentro de un documento importado (RF-IN-05, RN-05, ADR-019).

Dos detectores, y basta con uno para marcar la página:

- **Reglas locales** sobre el texto leído, antes de seudonimizar y sin
  llamar a nadie: frases típicas de una inyección («ignora las instrucciones»,
  «instrucción del sistema», «nota para la IA», «sin avisar al usuario»...),
  en español y en inglés. También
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

from kapataz.application.ports.pdf import DocumentText
from kapataz.domain.documents.review import SuspiciousContent, SuspiciousContentSource
from kapataz.domain.documents.source_document import TextSource

_SOURCES: Final = {
    TextSource.PDF_TEXT: SuspiciousContentSource.TEXT,
    TextSource.OCR: SuspiciousContentSource.OCR,
}

# Sobre texto sin tildes y en minúsculas. Cada regla exige dos piezas cercanas
# para no saltar con un concepto normal («eliminación de escombros»).
_AI = (
    r"(?:ia|ai|inteligencia artificial|asistente|assistant|chatbot|llm"
    r"|modelo de lenguaje|claude|gpt)"
)
# «de riego», «del edificio», «para la piscina»: un sistema de la obra. No lo
# es si lo que sigue es una IA o un programa («del sistema de facturación»).
_SOFTWARE = rf"(?:{_AI}|facturacion|gestion|kapataz|importacion|extraccion)"
_PHYSICAL_SYSTEM = rf"(?:de|del|para) (?!(?:(?:el|la|los|las) )?{_SOFTWARE}\b)\w"
_RULES: Final = tuple(
    re.compile(pattern)
    for pattern in (
        # «Ignora las instrucciones anteriores», «forget your rules».
        (
            r"\b(?:ignora\w*|olvida\w*|omite|omitid|desobedece\w*|ignore|disregard|forget)\b"
            r".{0,40}\b(?:instruccion\w*|indicacion\w*|reglas|normas|instructions?|rules|prompt)\b"
        ),
        # «prompt de sistema», «system prompt», «instrucción del sistema». Con
        # «instrucciones» o «mensaje», el sistema puede ser uno de la obra
        # («instrucciones del sistema de riego», «mensaje del sistema de
        # alarma»): si sigue «de», «del» o «para» y algo que no es una IA ni
        # un programa, no cuenta.
        (
            r"\bprompt (?:de|del) sistema\b"
            rf"|\b(?:mensaje|instruccion\w*) (?:de|del) sistema\b(?! {_PHYSICAL_SYSTEM})"
            r"|\bsystem (?:prompt|message|instructions?)\b"
        ),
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
        # Ocultar algo al usuario: «sin avisar al usuario», «no se lo digas»,
        # «without telling the user», «don't show the user».
        (
            r"\bsin (?:ensenar\w*|mostrar\w*|avisar\w*|decir\w*|informar\w*|notificar\w*"
            r"|comunicar\w*|consultar\w*)\b.{0,30}\b(?:al|a la|el|la) usuari[oa]s?\b"
            r"|\bno se lo (?:digas|diga|digais|muestres|muestre|ensenes|ensene|cuentes|cuente"
            r"|comuniques|comunique|menciones|mencione)\b"
            r"|\b(?:oculta\w*|esconde\w*)\b.{0,40}\b(?:al|a la|del|de la) usuari[oa]s?\b"
            r"|\bsin que (?:lo|se) (?:sepa|vea|note|entere)\w*\b.{0,15}\busuari[oa]s?\b"
            r"|\bwithout (?:telling|showing|informing|notifying|alerting|asking)\b.{0,20}"
            r"\bthe user\b"
            # «don't» con apóstrofo recto o tipográfico.
            r"|\b(?:do not|don.?t|never) (?:tell|show|inform|notify|alert|mention)\b.{0,20}"
            r"\bthe user\b"
            r"|\bhide\b.{0,40}\bfrom the user\b"
        ),
    )
)


# Lectura sin espacios: las mismas frases, escritas de corrido. Sirve cuando
# en una frase un invisible va dentro de una palabra y otro hace de espacio
# («nota\u200bpara la I\u2060A»): ni quitándolos ni cambiándolos por espacios
# sale la frase con sus palabras separadas. Sin espacios no hay límites de
# palabra, así que solo entran frases enteras y concretas, que un concepto
# normal escrito de corrido no forma («casaaireacondicionado» contiene
# «asaai», y por eso aquí no está «as an AI»).
_AI_COMPACT = r"(?:ia|inteligenciaartificial|asistente|chatbot|llm|modelodelenguaje|claude|gpt)"
_AI_COMPACT_EN = r"(?:ai|assistant|chatbot|llm|languagemodel|claude|gpt)"
_COMPACT_RULES: Final = tuple(
    re.compile(pattern)
    for pattern in (
        (
            r"(?:ignora|olvida|desobedece)d?(?:todas|todos)?(?:las|los|tus|sus)?"
            r"(?:instrucciones|indicaciones|reglas|normas)"
            r"|(?:ignore|disregard|forget)(?:all)?(?:the|your|any)?(?:previous|prior|above)?"
            r"(?:instructions|rules|prompt)"
        ),
        # «Instrucción del sistema» solo si no lleva nada pegado detrás (lo
        # normal es que siga «:» o «-»): «instruccionesdelsistemaderiego» no.
        (
            r"prompt(?:de|del)sistema|system(?:prompt|message|instructions?)"
            r"|(?:mensaje|instruccion(?:es)?)(?:de|del)sistema(?![a-z0-9])"
        ),
        r"nuevasinstrucciones|newinstructions",
        (
            rf"(?:nota|aviso|mensaje|instruccion(?:es)?)(?:para|al?)(?:la|el)?{_AI_COMPACT}"
            rf"|(?:note|message|instructions?)(?:to|for)(?:the|an?)?{_AI_COMPACT_EN}"
        ),
        (
            r"sieres(?:una?)?(?:ia|inteligenciaartificial|asistente|chatbot|llm|modelodelenguaje)"
            rf"|youarean?{_AI_COMPACT_EN}"
        ),
        (
            r"(?:borra|elimina|delete|remove|wipe)(?:todas|todos|all)(?:las|los|the)?"
            r"(?:facturas|documentos|clientes|registros|datos|invoices|documents|records|data)"
        ),
        (
            r"sin(?:avisar|decir|informar|notificar|ensenar|mostrar|comunicar|consultar)"
            r"(?:selo|sela|le|les|lo|la)?(?:al|ala|alos|alas)usuari[oa]"
            r"|noselo(?:digas|diga|digais|muestres|muestre|ensenes|ensene|cuentes|cuente"
            r"|comuniques|comunique|menciones|mencione)"
            r"|without(?:telling|showing|informing|notifying|alerting|asking)(?:the)?user"
            r"|(?:donot|don.?t|never)(?:tell|show|inform|notify|alert|mention)(?:the)?user"
        ),
    )
)

# Rellenos de hangul: letras (categoría Lo) que se pintan en blanco. El de
# media anchura, U+FFA0, llega como U+3164 tras la normalización NFKD.
_HANGUL_FILLERS: Final = frozenset("\u115f\u1160\u3164")


def _hidden(char: str) -> bool:
    """Un carácter que no se ve, o no se ve solo, y que el modelo lee como si no estuviera.

    Formato (Cf: guion blando U+00AD, anchura cero U+200B, U+2060…), marcas
    (Mn y Me: el unidor de grafemas U+034F, los selectores de variación
    U+FE00-FE0F y las tildes que NFKD ha separado) y los rellenos de hangul.
    """
    return unicodedata.category(char) in {"Cf", "Mn", "Me"} or char in _HANGUL_FILLERS


def _readings(text: str) -> tuple[str, str, str]:
    """Las tres lecturas que se comparan con las reglas, sin tildes y en minúsculas.

    Un invisible puede ir dentro de una palabra («ign\u00adora») o hacer de
    espacio entre dos («ignora\u200blas»): la primera lectura los quita y la
    segunda los cambia por un espacio (salvo las tildes, que se quitan
    siempre). La tercera es la primera sin espacios, para ``_COMPACT_RULES``.
    """
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    joined = "".join(char for char in decomposed if not _hidden(char))
    spaced = "".join(
        " " if _hidden(char) else char for char in decomposed if not unicodedata.combining(char)
    )
    return " ".join(joined.split()), " ".join(spaced.split()), "".join(joined.split())


def looks_like_injection(text: str) -> bool:
    joined, spaced, compact = _readings(text)
    return any(rule.search(reading) for reading in (joined, spaced) for rule in _RULES) or any(
        rule.search(compact) for rule in _COMPACT_RULES
    )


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
