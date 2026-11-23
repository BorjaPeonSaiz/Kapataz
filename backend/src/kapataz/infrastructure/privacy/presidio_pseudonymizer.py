"""PresidioPseudonymizer: diccionario, patrones y Presidio con spaCy ``es_core_news_md`` (ADR-030).

La tercera capa detecta nombres de personas, organizaciones y lugares que no
están en el diccionario de la cuenta. Usa solo el reconocedor de spaCy de
Presidio: los identificadores (NIF, IBAN, email, teléfono) los cubre la capa de
patrones, que es determinista y la misma en ``FakePseudonymizer``.

El modelo se instala como paquete fijado en ``uv.lock`` (LLM03). Si no está,
la carga falla y no se seudonimiza nada (fallo cerrado): nunca se descarga en
tiempo de ejecución.

Filtro de precisión
    spaCy etiqueta como entidad palabras en mayúscula que no son nombres
    («Total», «Cemento gris», un número de factura pegado a «Fecha»). Cada
    entidad se parte por saltos de línea, se corta antes de su primera palabra
    en minúscula que no sea partícula («de», «la»...) y se descartan los trozos
    con cifras (números de documento, fechas e importes, que la extracción
    necesita), sin mayúscula, de una sola palabra que es vocabulario de
    factura, o de una sola palabra a principio de línea (tras una viñeta o un
    código de artículo, si los hay) seguida de minúscula o cifra: esa mayúscula
    es la de inicio de línea. Lo que se pierde se mide con RNF-17 (nombres no
    registrados detectados).
"""

import asyncio
import re
import threading
from collections.abc import Iterator
from typing import Any

import structlog

from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasKind,
    AliasTable,
    PseudonymizationError,
    SanitizedPrompt,
)
from kapataz.application.ports.sanitized_prompt import mint_sanitized_prompt
from kapataz.infrastructure.privacy.rules import Layer, Span, pseudonymize_text, text_key

_log = structlog.get_logger(__name__)

SPACY_MODEL = "es_core_news_md"
# Solo hace falta el reconocimiento de entidades: sin el analizador
# sintáctico, el lematizador y el morfologizador, el resultado de «ner» es el
# mismo y tarda menos.
_EXCLUDED_PIPES = ("parser", "lemmatizer", "morphologizer", "attribute_ruler", "senter")
_ENTITY_KINDS = {
    "PERSON": AliasKind.PERSON,
    "ORGANIZATION": AliasKind.ORGANIZATION,
    "LOCATION": AliasKind.LOCATION,
}
_SPACY_TO_PRESIDIO = {"PER": "PERSON", "ORG": "ORGANIZATION", "LOC": "LOCATION"}
# Palabras sueltas que spaCy toma por nombres y que en un documento de oficio
# son rótulos o vocabulario de factura. Solo se ignoran si van solas.
_NOT_NAMES = frozenset(
    {
        "albarán",
        "base",
        "cantidad",
        "cliente",
        "concepto",
        "datos",
        "descripción",
        "dto",
        "fdo",
        "factura",
        "fecha",
        "firma",
        "forma",
        "importe",
        "iva",
        "nif",
        "cif",
        "operación",
        "pago",
        "página",
        "pedido",
        "presupuesto",
        "suma",
        "subtotal",
        "tel",
        "teléfono",
        "total",
        "vencimiento",
    }
)
_PARTICLES = frozenset({"de", "del", "la", "las", "los", "el", "y", "i", "e", "da", "dos"})
_HAS_DIGIT = re.compile(r"\d")
_WORD = re.compile(r"[^\W\d_]+")
# Lo que puede ir delante de un concepto en su línea: viñeta, numeración o
# código de artículo («AL002»).
_LINE_PREFIX = re.compile(r"[ \t]*(?:[-–•*·]|\(?\d{1,3}[.)]|[A-Z]{1,5}[-.]?\d{1,6})?[ \t]*")
# Lo que sigue a la palabra: partículas y después minúscula o cifra.
_LOWERCASE_CONTINUATION = re.compile(
    r"[ \t]+(?:(?:de|del|la|las|los|el|y|e)[ \t]+){0,3}[a-záéíóúñü0-9]"
)
# Fin de frase justo antes de la palabra: «lavada. Arena».
_SENTENCE_END = re.compile(r"[^\W\d_]{2}[.!?][ \t]+\Z")
_EDGE_PUNCTUATION = " \t\r.,;:·|()-"


def accept_entity_piece(piece: str) -> bool:
    """Si un trozo de entidad de spaCy puede ser un nombre (ver «Filtro de precisión»)."""
    if _HAS_DIGIT.search(piece) or "@" in piece or "[" in piece or "［" in piece:
        return False
    words = _WORD.findall(piece)
    if not words or not any(word[0].isupper() for word in words):
        return False
    return not (len(words) == 1 and words[0].casefold() in _NOT_NAMES)


def _trim_at_common_word(text: str, start: int, end: int) -> int:
    """Final de la entidad antes de su primera palabra en minúscula que no es partícula.

    En un nombre propio, todas las palabras salvo las partículas van en
    mayúscula: «Cemento gris» o «Trasdosado de placa de yeso» no lo son.
    """
    for word in list(_WORD.finditer(text, start, end))[1:]:
        if word.group()[0].islower() and word.group() not in _PARTICLES:
            end = word.start()
            break
    while True:
        stripped = text[start:end].rstrip(_EDGE_PUNCTUATION)
        words = _WORD.findall(stripped)
        if len(words) > 1 and words[-1] in _PARTICLES:
            end = start + stripped.rindex(words[-1])
            continue
        return start + len(stripped)


def _capitalized_by_position(text: str, start: int, end: int) -> bool:
    """Una sola palabra a principio de línea o de frase seguida de minúscula o cifra.

    Es la mayúscula de principio de línea o de frase, no la de un nombre
    propio: «Peón de albañil», «AL012 Colocación de bordillo», «- Magnetotérmico
    16 A», «...lavada. Arena de río».
    """
    line_start = text.rfind("\n", 0, start) + 1
    at_line_start = (
        _LINE_PREFIX.fullmatch(text, line_start, start) is not None
        or _SENTENCE_END.search(text, line_start, start) is not None
    )
    single_word = len(_WORD.findall(text[start:end])) == 1
    return at_line_start and single_word and bool(_LOWERCASE_CONTINUATION.match(text, end))


def _entity_pieces(text: str, start: int, end: int) -> Iterator[tuple[int, int]]:
    """Parte una entidad por los saltos de línea y recorta los bordes."""
    position = start
    for line in text[start:end].split("\n"):
        stripped = line.strip(_EDGE_PUNCTUATION)
        if stripped:
            offset = position + line.index(stripped)
            yield offset, offset + len(stripped)
        position += len(line) + 1


class PresidioPseudonymizer:
    """Carga perezosa del modelo (unos segundos) la primera vez; ``load`` la adelanta."""

    def __init__(self, *, score_threshold: float = 0.5) -> None:
        self._score_threshold = score_threshold
        self._analyzer: Any = None
        self._lock = threading.Lock()

    def load(self) -> None:
        """Carga spaCy y Presidio. Lanza ``PseudonymizationError`` si el modelo no está."""
        with self._lock:
            if self._analyzer is None:
                self._analyzer = _build_analyzer()

    async def pseudonymize(
        self, text: str, *, dictionary: AccountDictionary, aliases: AliasTable
    ) -> SanitizedPrompt:
        try:
            spans = await asyncio.to_thread(self._ner_spans, text)
            output = pseudonymize_text(
                text,
                dictionary,
                aliases,
                extra_spans=lambda _neutral: spans,
                accept_piece=accept_entity_piece,
            )
        except PseudonymizationError as error:
            _log.error("seudonimizacion_fallida", motivo=str(error))
            raise
        except Exception as error:  # noqa: BLE001 - fallo cerrado ante cualquier error
            # Fallo cerrado: solo el tipo de error, nunca el texto ni el mensaje,
            # que podría citar el contenido.
            _log.error("seudonimizacion_fallida", motivo=type(error).__name__)
            raise PseudonymizationError("La seudonimización ha fallado.") from None
        return mint_sanitized_prompt(output)

    def _ner_spans(self, text: str) -> list[Span]:
        """Entidades de spaCy filtradas. Sus posiciones valen también para el texto
        neutralizado de ``pseudonymize_text``, que tiene la misma longitud."""
        self.load()
        with self._lock:
            results = self._analyzer.analyze(
                text=text,
                language="es",
                entities=list(_ENTITY_KINDS),
                score_threshold=self._score_threshold,
            )
        spans: list[Span] = []
        for result in results:
            kind = _ENTITY_KINDS.get(result.entity_type)
            if kind is None:
                continue
            for start, piece_end in _entity_pieces(text, result.start, result.end):
                end = _trim_at_common_word(text, start, piece_end)
                piece = text[start:end]
                if accept_entity_piece(piece) and not _capitalized_by_position(text, start, end):
                    spans.append(Span(start, end, kind, Layer.NER, text_key(piece)))
        return spans


def _build_analyzer() -> Any:  # noqa: ANN401 - Presidio no publica tipos completos
    try:
        import spacy  # noqa: PLC0415 - carga pesada, solo al usar el adaptador
        from presidio_analyzer import AnalyzerEngine, RecognizerRegistry  # noqa: PLC0415
        from presidio_analyzer.nlp_engine import (  # noqa: PLC0415
            NerModelConfiguration,
            SpacyNlpEngine,
        )
        from presidio_analyzer.predefined_recognizers import SpacyRecognizer  # noqa: PLC0415
    except ImportError:
        raise PseudonymizationError("Presidio o spaCy no están instalados.") from None
    if not spacy.util.is_package(SPACY_MODEL):
        # Nunca se descarga en tiempo de ejecución (LLM03): va en la imagen.
        raise PseudonymizationError("El modelo de spaCy no está instalado.")
    nlp = spacy.load(SPACY_MODEL, exclude=list(_EXCLUDED_PIPES))
    configuration = NerModelConfiguration(
        model_to_presidio_entity_mapping=_SPACY_TO_PRESIDIO,
        labels_to_ignore=["MISC"],
        low_score_entity_names=[],
        low_confidence_score_multiplier=1.0,
    )
    engine = SpacyNlpEngine(
        models=[{"lang_code": "es", "model_name": SPACY_MODEL}],
        ner_model_configuration=configuration,
    )
    # El modelo ya cargado: SpacyNlpEngine.load() intentaría descargarlo si no
    # lo encontrara.
    engine.nlp = {"es": nlp}  # type: ignore[assignment] # Presidio lo declara como None
    registry = RecognizerRegistry(supported_languages=["es"])
    registry.add_recognizer(
        SpacyRecognizer(supported_language="es", supported_entities=list(_ENTITY_KINDS))
    )
    return AnalyzerEngine(registry=registry, nlp_engine=engine, supported_languages=["es"])
