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
    es la de inicio de línea. También se descartan los trozos en los que
    todas las palabras (salvo partículas) son rótulos o vocabulario de factura
    («Emisor Facturar», «Número Fecha Cód», «la Ley») y las siglas sueltas de
    hasta cuatro letras («EUR», «CIE»). Lo que se pierde se mide con RNF-17
    (nombres no registrados detectados).

Nombres en mayúsculas
    spaCy apenas reconoce un nombre escrito todo en mayúsculas («IRIS RUBIO
    HOZ»). Si el texto tiene palabras en mayúsculas, se pasa otra vez por spaCy
    con esas palabras en minúscula salvo la inicial (misma longitud, mismas
    posiciones), y de esa pasada solo se toman personas de dos palabras o más
    que en el original estaban enteras en mayúsculas.

Vecinos de una entidad
    spaCy a veces reconoce solo una parte de un nombre («SERAFINA [ORG]
    FUENTES»). Una persona u organización de menos de tres palabras se
    extiende a las palabras vecinas de la misma línea que parecen parte del
    nombre (mayúscula inicial, del mismo estilo de mayúsculas, sin cifras, sin
    dos puntos detrás y que no son vocabulario de factura), hasta tres
    palabras.

Fuera del bucle de eventos y con tiempo máximo (S6-04)
    Todo el cálculo (spaCy, el diccionario y los patrones) va en un hilo
    solo de este seudonimizador (``ThreadPoolExecutor`` de 1 hilo): spaCy ya
    va de uno en uno (``_lock``), así que más hilos solo esperarían, y así
    no ocupa los del ejecutor por defecto de ``asyncio``, que usan otras
    partes de la api. Con ``timeout`` (el chat), cada llamada espera como
    mucho ese tiempo, contando la cola; la primera, que carga el modelo,
    ``first_timeout``. Si se agota, ``PseudonymizationError`` (fallo
    cerrado: no se envía nada) y el turno acaba en «no disponible». El hilo
    no se puede parar: termina el texto que tenía y, si la llamada aún no
    había empezado, se descarta. La tabla de equivalencias de ese turno ya
    no se usa. Sin ``timeout`` (la ingesta del worker), espera lo que haga
    falta: la tarea tiene su propio tiempo máximo.
"""

import asyncio
import re
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, Final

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
# Tiempo máximo de cada seudonimización del chat, con la espera de su turno
# (S6-04). Un mensaje de 4.000 caracteres tarda décimas de segundo, y una
# respuesta guardada del historial (hasta 20.000), unos pocos segundos con 1
# CPU. La primera llamada carga el modelo (unos segundos más).
CHAT_PSEUDONYMIZATION_TIMEOUT_SECONDS: Final = 10.0
FIRST_PSEUDONYMIZATION_TIMEOUT_SECONDS: Final = 60.0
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
# Rótulos y vocabulario de oficio que spaCy confunde con nombres cuando van en
# mayúscula y juntos («Emisor Facturar», «Número Fecha Cód», «Asunto: Reforma»).
# Un trozo cuyas palabras son todas de esta lista (o partículas) no es un nombre.
_INVOICE_WORDS = frozenset(
    {
        *_NOT_NAMES,
        "abono",
        "adecuación",
        "albarán",
        "ampliación",
        "artículo",
        "asistente",
        "asunto",
        "atentamente",
        "calle",
        "cant",
        "certificación",
        "cód",
        "código",
        "cuadro",
        "cuota",
        "descuento",
        "destinatario",
        "dirección",
        "emisor",
        "entrega",
        "entregar",
        "eur",
        "euros",
        "facturar",
        "garantía",
        "general",
        "hoja",
        "imponible",
        "industria",
        "inversión",
        "irpf",
        "ley",
        "líquido",
        "luminaria",
        "número",
        "obra",
        "observaciones",
        "pág",
        "pasivo",
        "percibir",
        "precio",
        "precios",
        "ref",
        "referencia",
        "reforma",
        "reparación",
        "retención",
        "solados",
        "sujeto",
        "sustitución",
        "tabiquería",
        "tarifa",
        "transferencia",
        "ud",
        "uds",
        "urbanización",
        "validez",
    }
)
_PARTICLES = frozenset({"de", "del", "la", "las", "los", "el", "y", "i", "e", "da", "dos"})
# Siglas sueltas («EUR», «CIE», «IVA»): no se toman por nombres.
_MAX_ACRONYM = 4
# Palabras de un nombre: hasta aquí se extiende una entidad incompleta.
MAX_NAME_WORDS = 3
_MIN_NAME_WORDS = 2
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


def _vocabulary(word: str) -> bool:
    return word.casefold() in _INVOICE_WORDS


def accept_entity_piece(piece: str) -> bool:
    """Si un trozo de entidad de spaCy puede ser un nombre (ver «Filtro de precisión»)."""
    if _HAS_DIGIT.search(piece) or "@" in piece or "[" in piece or "［" in piece:
        return False
    words = _WORD.findall(piece)
    if not words or not any(word[0].isupper() for word in words):
        return False
    if len(words) == 1 and words[0].casefold() in _NOT_NAMES:
        return False
    if len(words) == 1 and words[0].isupper() and len(words[0]) <= _MAX_ACRONYM:
        return False
    # Las letras sueltas («N.º», «ENTREGAR A») no cuentan; en un trozo que no va
    # todo en mayúsculas, una sigla («Luminaria LED») cuenta como vocabulario.
    content = [word for word in words if len(word) > 1 and word.casefold() not in _PARTICLES]
    mixed = not all(word.isupper() for word in content)
    return bool(content) and not all(
        _vocabulary(word) or (mixed and word.isupper() and len(word) <= _MAX_ACRONYM)
        for word in content
    )


def title_caps(text: str) -> str:
    """Las palabras en mayúsculas, con minúscula salvo la inicial; misma longitud."""

    def title(match: re.Match[str]) -> str:
        word = match.group()
        if len(word) < 2 or not word.isupper():  # noqa: PLR2004 - una letra no es una palabra
            return word
        titled = word[0] + word[1:].lower()
        return titled if len(titled) == len(word) else word

    return _WORD.sub(title, text)


# Una palabra vecina de un nombre: mayúscula inicial, letras (con apóstrofo o
# guion), sin dos puntos detrás. Entre la entidad y ella, espacios y como mucho
# dos partículas.
_NAME_LIKE = r"[A-ZÁÉÍÓÚÑÜ][^\W\d_]*(?:['’\-][^\W\d_]+)?"
_GAP = r"[ \t]+(?:(?:de|del|la|las|los|y)[ \t]+){0,2}"
_NEIGHBOUR_RIGHT = re.compile(rf"{_GAP}(?P<word>{_NAME_LIKE})(?![\w:'’\-])")
_NEIGHBOUR_LEFT = re.compile(rf"(?<![\w'’\-])(?P<word>{_NAME_LIKE}){_GAP}\Z")


def _same_case_style(word: str, *, uppercase: bool) -> bool:
    return word.isupper() if uppercase else not word.isupper()


def _neighbour_ok(word: str, *, uppercase: bool) -> bool:
    return not _vocabulary(word) and _same_case_style(word, uppercase=uppercase)


_CLAUSE_END = re.compile(r"[.!?:;][ \t]*\Z")


def _starts_sentence(text: str, line_start: int, word_start: int) -> bool:
    before = text[line_start:word_start]
    return _LINE_PREFIX.fullmatch(before) is not None or _CLAUSE_END.search(before) is not None


def extend_to_neighbours(text: str, start: int, end: int) -> tuple[int, int]:
    """Amplía una entidad incompleta a las palabras vecinas que parecen de su nombre."""
    words = [word for word in _WORD.findall(text, start, end) if word not in _PARTICLES]
    if not words or len(words) >= MAX_NAME_WORDS:
        return start, end
    uppercase = all(word.isupper() for word in words)
    line_start = text.rfind("\n", 0, start) + 1
    while len(words) < MAX_NAME_WORDS:
        left = _NEIGHBOUR_LEFT.search(text[line_start:start])
        if left is None or not _neighbour_ok(left.group("word"), uppercase=uppercase):
            break
        word_start = line_start + left.start("word")
        if not uppercase and _starts_sentence(text, line_start, word_start):
            # «Visita de Gumersindo»: la mayúscula es la de principio de frase.
            break
        start = word_start
        words.insert(0, left.group("word"))
    line_end = text.find("\n", end)
    line_end = len(text) if line_end == -1 else line_end
    while len(words) < MAX_NAME_WORDS:
        right = _NEIGHBOUR_RIGHT.match(text, end, line_end)
        if right is None or not _neighbour_ok(right.group("word"), uppercase=uppercase):
            break
        end = right.end("word")
        words.append(right.group("word"))
    return start, end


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
    """Carga perezosa del modelo (unos segundos) la primera vez; ``load`` la adelanta.

    ``timeout`` y ``first_timeout``: ver «Fuera del bucle de eventos y con
    tiempo máximo» en el docstring del módulo.
    """

    def __init__(
        self,
        *,
        score_threshold: float = 0.5,
        timeout: float | None = None,
        first_timeout: float = FIRST_PSEUDONYMIZATION_TIMEOUT_SECONDS,
    ) -> None:
        if (timeout is not None and timeout <= 0) or first_timeout <= 0:
            msg = "Los tiempos máximos de la seudonimización son positivos."
            raise ValueError(msg)
        self._score_threshold = score_threshold
        self._analyzer: Any = None
        self._lock = threading.Lock()
        self._timeout = timeout
        self._first_timeout = max(first_timeout, timeout or 0.0)
        # Un hilo solo para este seudonimizador; se crea al usarlo.
        self._executor: ThreadPoolExecutor | None = None
        self._executor_lock = threading.Lock()

    def load(self) -> None:
        """Carga spaCy y Presidio. Lanza ``PseudonymizationError`` si el modelo no está."""
        with self._lock:
            if self._analyzer is None:
                self._analyzer = _build_analyzer()

    async def pseudonymize(
        self,
        text: str,
        *,
        dictionary: AccountDictionary,
        aliases: AliasTable,
        ocr: bool = False,
        reuse_aliases: bool = False,
    ) -> SanitizedPrompt:
        try:
            output = await self._off_loop(
                text, dictionary, aliases, ocr=ocr, reuse_aliases=reuse_aliases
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

    async def _off_loop(
        self,
        text: str,
        dictionary: AccountDictionary,
        aliases: AliasTable,
        *,
        ocr: bool,
        reuse_aliases: bool,
    ) -> str:
        """``_pseudonymize`` en el hilo propio, con el tiempo máximo si lo hay."""
        timeout = self._timeout if self._analyzer is not None else self._first_timeout
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(
            self._pool(),
            partial(
                self._pseudonymize,
                text,
                dictionary,
                aliases,
                ocr=ocr,
                reuse_aliases=reuse_aliases,
            ),
        )
        if self._timeout is None:
            return await future
        try:
            return await asyncio.wait_for(future, timeout)
        except TimeoutError:
            # Lo registra ``pseudonymize`` con este motivo: ni el texto ni su longitud.
            raise PseudonymizationError("La seudonimización no ha terminado a tiempo.") from None

    def _pool(self) -> ThreadPoolExecutor:
        with self._executor_lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="seudonimizacion"
                )
            return self._executor

    def _pseudonymize(
        self,
        text: str,
        dictionary: AccountDictionary,
        aliases: AliasTable,
        *,
        ocr: bool,
        reuse_aliases: bool,
    ) -> str:
        spans = self._ner_spans(text)
        return pseudonymize_text(
            text,
            dictionary,
            aliases,
            extra_spans=lambda _neutral: spans,
            accept_piece=accept_entity_piece,
            ocr_tolerant=ocr,
            reuse_aliases=reuse_aliases,
        )

    def _ner_spans(self, text: str) -> list[Span]:
        """Entidades de spaCy filtradas. Sus posiciones valen también para el texto
        neutralizado de ``pseudonymize_text``, que tiene la misma longitud."""
        self.load()
        spans = [
            _span(text, start, end, kind)
            for start, end, kind in self._pieces(text)
            if not _capitalized_by_position(text, start, end)
        ]
        titled = title_caps(text)
        if titled != text:
            # Segunda pasada para los nombres en mayúsculas (ver «Nombres en mayúsculas»).
            spans.extend(
                _span(text, start, end, kind)
                for start, end, kind in self._pieces(titled)
                if kind is AliasKind.PERSON and _uppercase_name(text[start:end])
            )
        return spans

    def _pieces(self, text: str) -> Iterator[tuple[int, int, AliasKind]]:
        with self._lock:
            results = self._analyzer.analyze(
                text=text,
                language="es",
                entities=list(_ENTITY_KINDS),
                score_threshold=self._score_threshold,
            )
        for result in results:
            kind = _ENTITY_KINDS.get(result.entity_type)
            if kind is None:
                continue
            for start, piece_end in _entity_pieces(text, result.start, result.end):
                end = _trim_at_common_word(text, start, piece_end)
                if accept_entity_piece(text[start:end]):
                    yield start, end, kind


def _uppercase_name(original: str) -> bool:
    """Dos palabras o más, todas en mayúsculas en el original, que pueden ser un nombre."""
    content = [word for word in _WORD.findall(original) if word.casefold() not in _PARTICLES]
    return (
        len(content) >= _MIN_NAME_WORDS
        and all(word.isupper() for word in content)
        and accept_entity_piece(original)
    )


def _span(text: str, start: int, end: int, kind: AliasKind) -> Span:
    if kind in (AliasKind.PERSON, AliasKind.ORGANIZATION):
        start, end = extend_to_neighbours(text, start, end)
    return Span(start, end, kind, Layer.NER, text_key(text[start:end]))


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
