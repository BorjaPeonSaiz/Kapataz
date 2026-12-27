"""Cifras de la respuesta: marcadores que sustituye el servidor y comprobación (RN-02, RF-CO-02).

El modelo nunca calcula ni escribe un importe por su cuenta. Cada importe que
devuelve una herramienta llega al modelo con un **marcador**, ``⟦r2.total⟧``,
y el prompt le pide copiar el marcador, no la cifra. El servidor lo cambia por
el importe exacto del resultado de la herramienta, con el formato de la
pantalla (``domain/money_format.py``: «1300,00 €», «13.000,00 €»), antes de
enseñarlo (Borja, 04/12/2026).

Además, una **comprobación** sobre todo el texto del modelo, mientras llega:

- un marcador que no existe (inventado, o de otro turno) no se sustituye por
  nada: se cambia por «(cifra no disponible)»;
- un importe escrito a mano (una cifra con «€», «euros» o «EUR», delante o
  detrás) solo se deja si es exactamente uno de los que han dado las
  herramientas en este turno o uno que ya se mostró en la conversación; si no,
  se cambia por «(cifra no verificada)». Es la red por si el modelo calcula:
  una suma, un IVA o una media inventados no llegan al usuario;
- una cifra **con forma de importe pero sin moneda** (S6-08): con decimales
  («1.234,56», «234,50», «1234,5», «1234.56») o con separador de miles
  («12.500»), también en inglés («1,234.56», «12,500»; S6-R-05). Pasa lo
  mismo, salvo que además se deja si es un número que ha devuelto una
  herramienta (una cantidad, un número de documentos). Se lee como la lee el
  usuario: «12,500» es 12,5, no 12.500.

No se vigilan los números que no tienen forma de importe: un año, una fecha
(«08.12.2026»), un NIF, un número de factura («FK-2026-0001»), un entero sin
separador de miles («12 facturas») ni una cantidad con su unidad («2,50
horas», «12,75 m²», «21,00 %»), ni una versión con tres partes («2.13.0»).
Los porcentajes de IVA o de retención los prohíbe el prompt; esta
comprobación no los toca. Lo que queda marcado sin serlo, por fallo cerrado:
una cifra suelta con un decimal en una enumeración sin espacios («1,2 y 3»)
y una versión de dos partes («3.12»), que la comprobación no distingue de un
importe sin mirar más de un carácter atrás.

La comprobación mira el carácter anterior a cada cifra (que no sea parte de
un identificador): el guardia recuerda el último carácter que ya comprobó,
así que el resultado no depende de cómo lleguen los trozos.

``FigureReport`` cuenta lo que ha pasado, sin ninguna cifra: va a los logs y a
la evaluación (docs/04).
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Final

from kapataz.domain.billing.money import Money
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.domain.money_format import format_euros, format_unit_price

OPEN: Final = "\N{MATHEMATICAL LEFT WHITE SQUARE BRACKET}"
CLOSE: Final = "\N{MATHEMATICAL RIGHT WHITE SQUARE BRACKET}"
UNAVAILABLE_FIGURE: Final = "(cifra no disponible)"
UNVERIFIED_FIGURE: Final = "(cifra no verificada)"

_NBSP = "\N{NO-BREAK SPACE}"
_SPACE = f"[ {_NBSP}]"
_KEY_PART = r"[a-z0-9_]{1,40}"
_KEY = rf"r[1-9][0-9]{{0,2}}(?:\.{_KEY_PART}){{1,6}}"
_CURRENCY = r"(?:€|(?i:euros?|eur)\b)"
# Con moneda, también en inglés («1,234.56 €»): sin esa forma, de «1,500 €» solo
# se comprobaba «500» (S6-R-05). Hasta cuatro decimales, los de un precio de
# compra («0,1234 €», ``UnitPrice``).
_NUMBER = (
    rf"-?(?:[0-9]{{1,3}}(?:[.{_NBSP} ][0-9]{{3}})+(?:,[0-9]{{1,4}})?"
    rf"|[0-9]{{1,3}}(?:,[0-9]{{3}})+(?:\.[0-9]{{1,4}})?"
    rf"|[0-9]+(?:[.,][0-9]{{1,4}})?)"
)
# Con forma de importe y sin moneda (S6-08): con decimales o con separador de
# miles, y que no sea parte de un identificador ni de una fecha (ni letra, ni
# cifra, ni «.», «,», «/» o «-» pegados delante o detrás, ni una letra
# detrás, como en un NIF con puntos).
_BARE_NUMBER = (
    r"(?<![\w.,/-])(?:-(?=[0-9]))?"
    r"(?:[0-9]{1,3}(?:\.[0-9]{3})+(?:,[0-9]{1,4})?"  # 1.234,56 · 12.500 · 1.234,5
    r"|[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,4})?"  # en inglés: 1,234.56 · 12,500 (S6-R-05)
    r"|[0-9]+,[0-9]{1,4}"  # 234,50 · 1234,5 (S6-R-05) · 0,1234
    r"|[0-9]+\.(?:[0-9]{4}|[0-9]{2}))"  # 1234.56 · 0.1234
    r"(?![0-9])(?![.,/-][0-9])(?!-?[^\W\d_])"
)
# Una cantidad con su unidad no es un importe: «2,50 horas», «12,75 m²», «21,00 %».
_UNIT_SYMBOLS = (
    "%\N{PER MILLE SIGN}\N{DEGREE SIGN}"
    "\N{MASCULINE ORDINAL INDICATOR}\N{FEMININE ORDINAL INDICATOR}"
)
_UNIT_WORDS = (
    "m[23\N{SUPERSCRIPT TWO}\N{SUPERSCRIPT THREE}]?|cm|mm|km|ml|cl|l|kg|g|t|h|min|kw|kwh|w"
    "|uds?|unidad(?:es)?|metros?|cent[ií]metros?|mil[ií]metros?|kil[oó]metros?|litros?"
    "|kilos?|kilogramos?|gramos?|toneladas?|horas?|minutos?|segundos?|d[ií]as?|semanas?"
    "|mes(?:es)?|a[ñn]os?|piezas?|rollos?|sacos?|cajas?|palets?|puntos?|veces"
)
_BARE_UNIT = rf"{_SPACE}?(?:[{_UNIT_SYMBOLS}]|(?i:{_UNIT_WORDS})(?![^\W\d_]))"
# Un marcador (con el «€» que el modelo añada detrás, que sobra), un importe en
# euros o una cifra con forma de importe sin moneda.
_FIGURE = re.compile(
    rf"{OPEN}(?P<key>[^{CLOSE}\n]{{0,120}}){CLOSE}(?:{_SPACE}?{_CURRENCY})?"
    rf"|(?P<number>{_NUMBER}){_SPACE}?{_CURRENCY}"
    rf"|(?:€|EUR\b){_SPACE}?(?P<prefixed>{_NUMBER})"
    rf"|(?P<bare>{_BARE_NUMBER})(?!{_BARE_UNIT})"
)
_VALID_KEY = re.compile(_KEY)
# Lo que puede ser el principio de un marcador o de un importe, al final de un
# trozo. Detrás de una cifra, cualquier palabra a medias: puede ser la moneda
# («300 eu»), la unidad que dice que no es un importe («2,50 ho») o lo que
# hace de la cifra parte de otra cosa («12.345.678-», «1.234,56/»). Delante,
# la moneda a medias («E», «EUR ») o el signo («-»).
_EURO_PREFIX = r"(?:[eE](?:[uU](?:[rR](?:[oO][sS]?)?)?)?)?"
_PENDING_MARKER = re.compile(rf"{OPEN}[^{CLOSE}\n]{{0,120}}\Z")
_PENDING_AMOUNT = re.compile(
    rf"(?:€{_SPACE}?)?-?[0-9][0-9.,{_NBSP} ]*[/-]?[^\W\d_]{{0,16}}\Z"
    rf"|{OPEN}[^{CLOSE}\n]{{0,120}}{CLOSE}{_SPACE}?{_EURO_PREFIX}\Z"
    rf"|€{_SPACE}?\Z"
    rf"|(?<![\w])E(?:U(?:R{_SPACE}?)?)?\Z"
    rf"|(?<![\w.,/-])-\Z"
)
# Lo que, detrás de una cifra ya completa, aún puede alargarla o cambiarla.
_PENDING_TAIL = re.compile(rf"[0-9.,{_NBSP} ]*[/-]?[^\W\d_]{{0,16}}\Z")
_MAX_PENDING: Final = 160


# Lo que lleva marcador: un importe o un precio unitario de compra (cuatro decimales).
type Figure = Money | UnitPrice


def format_figure(figure: Figure) -> str:
    """La cifra con el formato de la pantalla: «1300,00 €», «0,1234 €»."""
    return format_unit_price(figure) if isinstance(figure, UnitPrice) else format_euros(figure)


def parse_amount(text: str) -> Decimal | None:
    """El valor de un importe escrito en español («1.234,56», «300», «12,5»); None si no se lee.

    Con los dos separadores y el punto detrás («1,234.56»), en inglés. Con solo
    comas («12,500»), en español, como lo lee el usuario: 12,5 (S6-R-05).
    """
    raw = text.replace("\N{NO-BREAK SPACE}", "").replace(" ", "")
    if "," in raw and "." in raw and raw.rindex(".") > raw.rindex(","):
        raw = raw.replace(",", "")
    elif "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?[0-9]{1,3}(?:\.[0-9]{3})+", raw):
        raw = raw.replace(".", "")
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def amounts_in(text: str) -> frozenset[Decimal]:
    """Los importes en euros escritos en ``text`` (los de una respuesta ya mostrada)."""
    found: set[Decimal] = set()
    for match in _FIGURE.finditer(text):
        number = match.group("number") or match.group("prefixed")
        if number is not None and (value := parse_amount(number)) is not None:
            found.add(value)
    return frozenset(found)


_USER_NUMBER = re.compile(rf"(?<![\w.,/-])(?P<number>{_NUMBER})(?![0-9]|[.,/-][0-9])")


def user_amounts(text: str) -> frozenset[Decimal]:
    """Todas las cifras que ha escrito el usuario en ``text``, con o sin moneda.

    Es más amplia que ``amounts_in`` a propósito: «cóbrale 480» es un importe
    aunque no lleve «€». Sirve para comprobar que un importe que propone el
    agente (un anticipo, un cobro, un precio corregido) lo ha dicho el usuario
    (ADR-018, «Precisiones del Bloque 8»). No cuenta una cifra pegada a un
    identificador o a una fecha («F-2026-0012», «17/12/2026»); una cifra de
    más que no es un importe («3 puntos») solo deja pasar ese mismo valor.
    """
    found: set[Decimal] = set()
    for match in _USER_NUMBER.finditer(text):
        if (value := parse_amount(match.group("number"))) is not None:
            found.add(abs(value))
    return frozenset(found)


# Para buscar un precio de coste vale cualquier cifra, también pegada a otra cosa o
# con apóstrofo decimal («PVP12,50», «3x12'50»), salvo una medida («20 mm»).
_APOSTROPHES = "'\N{RIGHT SINGLE QUOTATION MARK}"
_SQUARED = "\N{SUPERSCRIPT TWO}"
_LOOSE_NUMBER = re.compile(
    rf"(?P<number>[0-9]++(?:[.,{_APOSTROPHES}][0-9]++)*+)"
    rf"(?!{_SPACE}?(?:%|(?i:mm|cm|kw|w)(?![^\W\d_{_SQUARED}])))"
)
_ROUNDINGS = (Decimal("0.001"), Decimal("0.01"))


def prices_in(text: str, prices: Iterable[Decimal]) -> frozenset[Decimal]:
    """Las cifras de ``text`` que son uno de ``prices``, exacto o redondeado a 2 o 3 decimales."""
    wanted = {
        value
        for price in prices
        for value in (price, *(price.quantize(step, ROUND_HALF_UP) for step in _ROUNDINGS))
        if value
    }
    written = (
        parse_amount(re.sub(f"[{_APOSTROPHES}]", ",", match.group("number")))
        for match in _LOOSE_NUMBER.finditer(text)
    )
    return frozenset(value for value in written if value in wanted)


class FigureBook:
    """Los importes que han devuelto las herramientas en el turno, con su marcador.

    Guarda aparte los demás números de los resultados (cantidades, número de
    documentos): una cifra sin moneda que es uno de ellos no es un importe
    inventado.
    """

    def __init__(self, *, allowed: Iterable[Decimal] = ()) -> None:
        self._by_key: dict[str, Figure] = {}
        self._allowed: set[Decimal] = set(allowed)
        self._numbers: set[Decimal] = set()

    def __repr__(self) -> str:
        return f"FigureBook(figures={len(self._by_key)})"

    def register(self, result_ref: str, path: Sequence[str | int], figure: Figure) -> str:
        """El marcador de la cifra ``figure`` del resultado ``result_ref`` en ``path``."""
        parts = [str(part + 1) if isinstance(part, int) else part for part in path]
        key = ".".join([result_ref, *parts])
        if not _VALID_KEY.fullmatch(key):
            msg = "La ruta del importe no sirve como marcador."
            raise ValueError(msg)
        self._by_key[key] = figure
        self._allowed.add(figure.value if isinstance(figure, UnitPrice) else figure.amount)
        return f"{OPEN}{key}{CLOSE}"

    def note_number(self, value: Decimal) -> None:
        """Un número de un resultado que no es un importe (una cantidad, un recuento)."""
        self._numbers.add(value)

    def value_of(self, key: str) -> Figure | None:
        return self._by_key.get(key)

    def unit_prices(self) -> frozenset[Decimal]:
        """Los precios de coste del turno: los únicos que llegan como ``UnitPrice`` (RN-15)."""
        return frozenset(f.value for f in self._by_key.values() if isinstance(f, UnitPrice))

    def is_known(self, amount: Decimal) -> bool:
        return amount in self._allowed

    def is_tool_number(self, value: Decimal) -> bool:
        return value in self._allowed or value in self._numbers


@dataclass(frozen=True, slots=True)
class FigureReport:
    """Lo que ha hecho la comprobación de cifras en una respuesta. Sin ninguna cifra."""

    markers: int = 0
    unknown_markers: int = 0
    copied_amounts: int = 0
    unverified_amounts: int = 0

    @property
    def clean(self) -> bool:
        """Toda cifra ha salido de una herramienta por su marcador."""
        return not (self.unknown_markers or self.copied_amounts or self.unverified_amounts)


class FigureGuard:
    """Sustituye los marcadores y comprueba los importes de un texto que llega por trozos.

    Retiene el final de un trozo solo si puede ser el principio de un marcador
    o de un importe («1.23», «300 eu», «⟦r2.to»), igual que ``StreamRestorer``
    con los seudónimos, y lo suelta en cuanto se sabe qué es. Recuerda el
    último carácter que ya comprobó: una cifra sin moneda depende de lo que
    lleva delante.
    """

    def __init__(self, book: FigureBook) -> None:
        self._book = book
        self._before = ""
        self._pending = ""
        self._markers = 0
        self._unknown = 0
        self._copied = 0
        self._unverified = 0

    def feed(self, chunk: str) -> str:
        text = self._before + self._pending + chunk
        offset = len(self._before)
        start = _hold_from(text, offset)
        if len(text) - start > _MAX_PENDING:
            start = len(text)
        self._pending = text[start:]
        return self._check(text, offset, start)

    def flush(self) -> str:
        text = self._before + self._pending
        self._pending = ""
        return self._check(text, len(self._before), len(text))

    @property
    def report(self) -> FigureReport:
        return FigureReport(
            markers=self._markers,
            unknown_markers=self._unknown,
            copied_amounts=self._copied,
            unverified_amounts=self._unverified,
        )

    def _check(self, text: str, start: int, end: int) -> str:
        """``text[start:end]`` comprobado; lo de antes de ``start`` solo es contexto."""
        if end <= start:
            return ""
        shown: list[str] = []
        position = start
        for match in _FIGURE.finditer(text, start, end):
            shown.append(text[position : match.start()])
            shown.append(self._replacement(match))
            position = match.end()
        shown.append(text[position:end])
        self._before = text[end - 1]
        return "".join(shown)

    def _replacement(self, match: re.Match[str]) -> str:
        key = match.group("key")
        if key is not None:
            figure = self._book.value_of(key) if _VALID_KEY.fullmatch(key) else None
            if figure is None:
                self._unknown += 1
                return UNAVAILABLE_FIGURE
            self._markers += 1
            return format_figure(figure)
        bare = match.group("bare")
        value = parse_amount(bare or match.group("number") or match.group("prefixed"))
        known = value is not None and (
            self._book.is_tool_number(value) if bare is not None else self._book.is_known(value)
        )
        if known:
            self._copied += 1
            return match.group()
        self._unverified += 1
        return UNVERIFIED_FIGURE


def _hold_from(text: str, offset: int = 0) -> int:
    """Desde dónde retener el final de ``text``; ``len(text)`` si no hay nada que retener.

    Lo de antes de ``offset`` ya se comprobó y solo es contexto.

    Lo que puede empezar un marcador o un importe se retiene, pero nunca se
    corta una cifra ya completa: en «999,99 € » el «€ » del final también
    podría empezar «€ 300», y retenerlo solo dejaría pasar «999,99» sin su
    moneda, sin comprobar. Si la retención cae dentro de una cifra que ya
    termina antes del final, se sigue buscando detrás; si la cifra llega al
    final (puede seguir: «300 eur» → «300 euros»), o solo la sigue algo que
    aún puede alargarla («€ 1.234,» → «€ 1.234,50»), se retiene entera.
    """
    position = offset
    while True:
        held = _PENDING_MARKER.search(text, position) or _PENDING_AMOUNT.search(text, position)
        if held is None:
            return len(text)
        start = held.start()
        figure = next(
            (match for match in _FIGURE.finditer(text, offset) if match.end() > start),
            None,
        )
        if figure is None or figure.start() >= start:
            # La retención empieza antes de cualquier cifra o con ella: se retiene todo.
            return start
        if figure.end() < len(text) and not _PENDING_TAIL.match(text, figure.end()):
            # Empieza dentro de una cifra ya terminada: se busca detrás de ella.
            position = figure.end()
            continue
        # La cifra llega al final o lo que la sigue aún puede cambiarla
        # («EUR 1.234,» → «EUR 1.234,50»): se retiene entera.
        return figure.start()
