"""Normalización y métricas de la evaluación de la voz (docs/04-evaluacion-ia.md §4.6).

Sin dependencias: lo usa ``measure_speech``.

- **Normalización** (V10 de ``docs/09-diseno-voz.md``): las referencias
  llevan los números en letra, como se dicen. Antes de comparar, las cifras y
  los símbolos que escriba Whisper pasan a letra con una tabla propia
  (``3`` → «tres», ``2,5`` → «dos coma cinco», ``1.200`` → «mil doscientos»,
  ``60x60`` → «sesenta por sesenta», ``16 A`` → «dieciséis amperios»,
  ``m²`` → «metros cuadrados», ``€``, ``%``, ``1ª``…). Después, minúsculas y
  sin signos de puntuación. Las tildes se conservan: «dieciseis» es un error.
- **Género de los numerales:** «un», «una» y «uno» (y «veintiún»,
  «doscientas»…) se igualan en los dos lados. Whisper escribe ``1 hora`` y la
  referencia dice «una hora»: no es un error de reconocimiento.
- **WER del corpus:** ``(S + D + I) / N``, con S, D e I de la alineación por
  palabras de cada grabación, sumados.
- **Vocabulario de oficio:** de cada término de la frase, cuántas de sus
  apariciones en la referencia salen exactamente igual en la transcripción.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

_UNITS: Final = (
    "cero",
    "uno",
    "dos",
    "tres",
    "cuatro",
    "cinco",
    "seis",
    "siete",
    "ocho",
    "nueve",
    "diez",
    "once",
    "doce",
    "trece",
    "catorce",
    "quince",
    "dieciséis",
    "diecisiete",
    "dieciocho",
    "diecinueve",
    "veinte",
    "veintiuno",
    "veintidós",
    "veintitrés",
    "veinticuatro",
    "veinticinco",
    "veintiséis",
    "veintisiete",
    "veintiocho",
    "veintinueve",
)
_TENS: Final = {
    3: "treinta",
    4: "cuarenta",
    5: "cincuenta",
    6: "sesenta",
    7: "setenta",
    8: "ochenta",
    9: "noventa",
}
_HUNDREDS: Final = {
    1: "ciento",
    2: "doscientos",
    3: "trescientos",
    4: "cuatrocientos",
    5: "quinientos",
    6: "seiscientos",
    7: "setecientos",
    8: "ochocientos",
    9: "novecientos",
}
_MAX_NUMBER: Final = 999_999_999

# Formas del mismo numeral según el género o la apócope: se igualan en los dos lados.
_CANONICAL: Final = {
    "un": "uno",
    "una": "uno",
    "veintiún": "veintiuno",
    "veintiuna": "veintiuno",
    **{
        word.replace("ientos", "ientas"): word
        for word in _HUNDREDS.values()
        if word.endswith("ientos")
    },
    "quinientas": "quinientos",
}

# Unidades detrás de una cifra (singular, plural). Distingue mayúsculas: «A» son
# amperios y «a», la preposición.
_UNIT_WORDS: Final = {
    "mm²": ("milímetro cuadrado", "milímetros cuadrados"),
    "mm2": ("milímetro cuadrado", "milímetros cuadrados"),
    "m²": ("metro cuadrado", "metros cuadrados"),
    "m2": ("metro cuadrado", "metros cuadrados"),
    "m³": ("metro cúbico", "metros cúbicos"),
    "m3": ("metro cúbico", "metros cúbicos"),
    "mA": ("miliamperio", "miliamperios"),
    "kW": ("kilovatio", "kilovatios"),
    "kg": ("kilo", "kilos"),
    "km": ("kilómetro", "kilómetros"),
    "cm": ("centímetro", "centímetros"),
    "mm": ("milímetro", "milímetros"),
    "ml": ("metro lineal", "metros lineales"),
    "A": ("amperio", "amperios"),
    "V": ("voltio", "voltios"),
    "W": ("vatio", "vatios"),
    "m": ("metro", "metros"),
    "h": ("hora", "horas"),
    "€": ("euro", "euros"),
    "%": ("por ciento", "por ciento"),
}
_ORDINALS: Final = {
    1: "primer",
    2: "segund",
    3: "tercer",
    4: "cuart",
    5: "quint",
    6: "sext",
    7: "séptim",
    8: "octav",
    9: "noven",
    10: "décim",
}

_UNIT_PATTERN: Final = "|".join(
    re.escape(unit) for unit in sorted(_UNIT_WORDS, key=len, reverse=True)
)
# Miles con punto (1.200) o un entero; decimales con coma o con punto (2,5 o 2.5).
_NUMBER: Final = re.compile(
    r"(?<![\w.,])(?P<int>\d{1,3}(?:\.\d{3})+|\d+)(?:[.,](?P<dec>\d+))?"
    r"(?:(?P<ord>\.?[ºª])|\s?(?P<unit>" + _UNIT_PATTERN + r")(?!\w))?"
)
_TIMES: Final = re.compile(r"(?<=\d)\s?[x×]\s?(?=\d)")
_LONE_SYMBOLS: Final = {"€": " euros ", "%": " por ciento "}
_NOT_WORD: Final = re.compile(r"[\W_]+")


def number_words(value: int) -> str:
    """El entero en letra, de 0 a 999.999.999, en la forma masculina («veintiuno»)."""
    if not 0 <= value <= _MAX_NUMBER:
        msg = f"{value} está fuera de la tabla de números."
        raise ValueError(msg)
    if value == 0:
        return _UNITS[0]
    millions, rest = divmod(value, 1_000_000)
    thousands, units = divmod(rest, 1000)
    parts: list[str] = []
    if millions:
        parts.append(
            "un millón" if millions == 1 else f"{_below_thousand(millions, apocope=True)} millones"
        )
    if thousands:
        parts.append("mil" if thousands == 1 else f"{_below_thousand(thousands, apocope=True)} mil")
    if units:
        parts.append(_below_thousand(units, apocope=False))
    return " ".join(parts)


def _below_thousand(value: int, *, apocope: bool) -> str:
    hundreds, rest = divmod(value, 100)
    parts: list[str] = []
    if hundreds:
        # «cien» solo; «ciento uno», «ciento veinte».
        parts.append(_HUNDREDS[hundreds] if rest or hundreds > 1 else "cien")
    if rest:
        parts.append(_below_hundred(rest, apocope=apocope))
    return " ".join(parts)


def _below_hundred(value: int, *, apocope: bool) -> str:
    if value < len(_UNITS):
        word = _UNITS[value]
    else:
        tens, unit = divmod(value, 10)
        word = _TENS[tens] if unit == 0 else f"{_TENS[tens]} y {_UNITS[unit]}"
    if apocope and word.endswith("uno"):
        # «veintiún mil», «treinta y un millones».
        word = word.removesuffix("uno") + ("ún" if word == "veintiuno" else "un")
    return word


def _decimal_words(digits: str) -> str:
    """Las cifras tras la coma: los ceros de delante uno a uno y el resto como número."""
    zeros = len(digits) - len(digits.lstrip("0"))
    rest = digits.lstrip("0")
    words = [_UNITS[0]] * zeros
    if rest:
        words.append(number_words(int(rest)))
    return " ".join(words)


def _spell_number(match: re.Match[str]) -> str:
    integer = int(match["int"].replace(".", ""))
    decimals = match["dec"]
    if integer > _MAX_NUMBER or (decimals is not None and len(decimals) > len(str(_MAX_NUMBER))):
        # Fuera de la tabla, se queda en cifras: cuenta como error.
        return match[0]
    if match["ord"] is not None and decimals is None and integer in _ORDINALS:
        ending = "a" if match["ord"].endswith("ª") else "o"
        return f" {_ORDINALS[integer]}{ending} "
    words = number_words(integer)
    if decimals is not None:
        words = f"{words} coma {_decimal_words(decimals)}"
    unit = match["unit"]
    if unit is not None:
        singular, plural = _UNIT_WORDS[unit]
        words = f"{words} {singular if integer == 1 and decimals is None else plural}"
    return f" {words} "


def spell_out(text: str) -> str:
    """Pasa a letra las cifras, las unidades detrás de ellas y los símbolos sueltos."""
    text = _TIMES.sub(" por ", unicodedata.normalize("NFC", text))
    text = _NUMBER.sub(_spell_number, text)
    for symbol, words in _LONE_SYMBOLS.items():
        text = text.replace(symbol, words)
    return text


def words(text: str, *, spell_numbers: bool = True) -> tuple[str, ...]:
    """Las palabras normalizadas: cifras a letra (si se pide), minúsculas y sin signos."""
    if spell_numbers:
        text = spell_out(text)
    plain = _NOT_WORD.sub(" ", unicodedata.normalize("NFC", text).casefold())
    return tuple(_CANONICAL.get(word, word) for word in plain.split())


@dataclass(frozen=True, slots=True)
class WordErrors:
    """Sustituciones, borrados e inserciones frente a ``reference_words`` palabras."""

    substitutions: int
    deletions: int
    insertions: int
    reference_words: int

    @property
    def errors(self) -> int:
        return self.substitutions + self.deletions + self.insertions

    @property
    def wer(self) -> float:
        if self.reference_words == 0:
            msg = "Una referencia sin palabras no tiene WER."
            raise ValueError(msg)
        return self.errors / self.reference_words

    def __add__(self, other: "WordErrors") -> "WordErrors":
        return WordErrors(
            substitutions=self.substitutions + other.substitutions,
            deletions=self.deletions + other.deletions,
            insertions=self.insertions + other.insertions,
            reference_words=self.reference_words + other.reference_words,
        )


NO_ERRORS: Final = WordErrors(0, 0, 0, 0)


def word_errors(reference: Sequence[str], hypothesis: Sequence[str]) -> WordErrors:
    """Alineación de Levenshtein por palabras, con S, D e I por separado.

    Entre alineaciones con el mismo número de errores, gana la de menos
    sustituciones, que es la de más palabras acertadas: «de luz» frente a «luz»
    es un borrado, no dos sustituciones. Con eso, D e I quedan fijados.
    """
    rows, columns = len(reference) + 1, len(hypothesis) + 1
    # Cada celda: (errores, sustituciones, borrados, inserciones).
    previous = [(j, 0, 0, j) for j in range(columns)]
    for i in range(1, rows):
        current = [(i, 0, i, 0)]
        for j in range(1, columns):
            e, s, d, n = previous[j - 1]
            if reference[i - 1] == hypothesis[j - 1]:
                candidates = [(e, s, d, n)]
            else:
                candidates = [(e + 1, s + 1, d, n)]
            e, s, d, n = previous[j]
            candidates.append((e + 1, s, d + 1, n))
            e, s, d, n = current[j - 1]
            candidates.append((e + 1, s, d, n + 1))
            current.append(min(candidates))
        previous = current
    _, substitutions, deletions, insertions = previous[-1]
    return WordErrors(substitutions, deletions, insertions, len(reference))


def count_phrase(haystack: Sequence[str], needle: Sequence[str]) -> int:
    """Apariciones de ``needle`` en ``haystack``, palabra a palabra y sin solaparse."""
    if not needle:
        msg = "Un término sin palabras no se cuenta."
        raise ValueError(msg)
    found = i = 0
    size = len(needle)
    while i + size <= len(haystack):
        if tuple(haystack[i : i + size]) == tuple(needle):
            found += 1
            i += size
        else:
            i += 1
    return found


@dataclass(frozen=True, slots=True)
class TermHits:
    """Apariciones de los términos de oficio en la referencia y cuántas se transcribieron."""

    hits: int
    total: int

    def __add__(self, other: "TermHits") -> "TermHits":
        return TermHits(self.hits + other.hits, self.total + other.total)


def term_hits(
    reference: Sequence[str], hypothesis: Sequence[str], terms: Sequence[str]
) -> TermHits:
    """Por término, las apariciones de la referencia que salen también en la transcripción."""
    hits = total = 0
    for term in terms:
        term_words = words(term)
        expected = count_phrase(reference, term_words)
        total += expected
        hits += min(expected, count_phrase(hypothesis, term_words))
    return TermHits(hits, total)
