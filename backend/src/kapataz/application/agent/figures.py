"""Cifras de la respuesta: marcadores que sustituye el servidor y comprobación (RN-02, RF-CO-02).

El modelo nunca calcula ni escribe un importe por su cuenta. Cada importe que
devuelve una herramienta llega al modelo con un **marcador**, ``⟦r2.total⟧``,
y el prompt le pide copiar el marcador, no la cifra. El servidor lo cambia por
el importe exacto del resultado de la herramienta, con formato español, antes
de enseñarlo (Borja, 04/12/2026).

Además, una **comprobación** sobre todo el texto del modelo, mientras llega:

- un marcador que no existe (inventado, o de otro turno) no se sustituye por
  nada: se cambia por «(cifra no disponible)»;
- un importe escrito a mano (una cifra con «€» o «euros») solo se deja si es
  exactamente uno de los que han dado las herramientas en este turno o uno que
  ya se mostró en la conversación; si no, se cambia por «(cifra no
  verificada)». Es la red por si el modelo calcula: una suma, un IVA o una
  media inventados no llegan al usuario.

Solo se vigilan los importes en euros: un año, una cantidad de horas o un
número de facturas no son importes. Los porcentajes de IVA o de retención los
prohíbe el prompt; esta comprobación no los toca.

``FigureReport`` cuenta lo que ha pasado, sin ninguna cifra: va a los logs y a
la evaluación (docs/04).
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final

from kapataz.domain.billing.money import Money

OPEN: Final = "\N{MATHEMATICAL LEFT WHITE SQUARE BRACKET}"
CLOSE: Final = "\N{MATHEMATICAL RIGHT WHITE SQUARE BRACKET}"
UNAVAILABLE_FIGURE: Final = "(cifra no disponible)"
UNVERIFIED_FIGURE: Final = "(cifra no verificada)"

_NBSP = "\N{NO-BREAK SPACE}"
_SPACE = f"[ {_NBSP}]"
_KEY_PART = r"[a-z0-9_]{1,40}"
_KEY = rf"r[1-9][0-9]{{0,2}}(?:\.{_KEY_PART}){{1,6}}"
_CURRENCY = r"(?:€|(?i:euros?|eur)\b)"
_NUMBER = (
    rf"-?(?:[0-9]{{1,3}}(?:[.{_NBSP} ][0-9]{{3}})+(?:,[0-9]{{1,2}})?|[0-9]+(?:[.,][0-9]{{1,2}})?)"
)
# Un marcador (con el «€» que el modelo añada detrás, que sobra) o un importe en euros.
_FIGURE = re.compile(
    rf"{OPEN}(?P<key>[^{CLOSE}\n]{{0,120}}){CLOSE}(?:{_SPACE}?{_CURRENCY})?"
    rf"|(?P<number>{_NUMBER}){_SPACE}?{_CURRENCY}"
    rf"|€{_SPACE}?(?P<prefixed>{_NUMBER})"
)
_VALID_KEY = re.compile(_KEY)
# Lo que puede ser el principio de un marcador o de un importe, al final de un trozo.
_EURO_PREFIX = r"(?:[eE](?:[uU](?:[rR](?:[oO][sS]?)?)?)?)?"
_PENDING_MARKER = re.compile(rf"{OPEN}[^{CLOSE}\n]{{0,120}}\Z")
_PENDING_AMOUNT = re.compile(
    rf"(?:€{_SPACE}?)?-?[0-9][0-9.,{_NBSP} ]*{_SPACE}?{_EURO_PREFIX}\Z"
    rf"|{OPEN}[^{CLOSE}\n]{{0,120}}{CLOSE}{_SPACE}?{_EURO_PREFIX}\Z"
    rf"|€{_SPACE}?\Z"
)
_MAX_PENDING: Final = 160


def format_euros(money: Money) -> str:
    """El importe como lo lee el usuario: «1.234,56 €»."""
    text = format(abs(money.amount), ",.2f").translate(str.maketrans(",.", ".,"))
    return f"-{text} €" if money.amount < 0 else f"{text} €"


def parse_amount(text: str) -> Decimal | None:
    """El valor de un importe escrito en español («1.234,56», «300», «12,5»); None si no se lee."""
    raw = text.replace("\N{NO-BREAK SPACE}", "").replace(" ", "")
    if "," in raw:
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


class FigureBook:
    """Los importes que han devuelto las herramientas en el turno, con su marcador."""

    def __init__(self, *, allowed: Iterable[Decimal] = ()) -> None:
        self._by_key: dict[str, Money] = {}
        self._allowed: set[Decimal] = set(allowed)

    def __repr__(self) -> str:
        return f"FigureBook(figures={len(self._by_key)})"

    def __len__(self) -> int:
        return len(self._by_key)

    def register(self, result_ref: str, path: Sequence[str | int], money: Money) -> str:
        """El marcador del importe ``money`` del resultado ``result_ref`` en ``path``."""
        parts = [str(part + 1) if isinstance(part, int) else part for part in path]
        key = ".".join([result_ref, *parts])
        if not _VALID_KEY.fullmatch(key):
            msg = "La ruta del importe no sirve como marcador."
            raise ValueError(msg)
        self._by_key[key] = money
        self._allowed.add(money.amount)
        return f"{OPEN}{key}{CLOSE}"

    def value_of(self, key: str) -> Money | None:
        return self._by_key.get(key)

    def is_known(self, amount: Decimal) -> bool:
        return amount in self._allowed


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
    con los seudónimos, y lo suelta en cuanto se sabe qué es.
    """

    def __init__(self, book: FigureBook) -> None:
        self._book = book
        self._pending = ""
        self._markers = 0
        self._unknown = 0
        self._copied = 0
        self._unverified = 0

    def feed(self, chunk: str) -> str:
        text = self._pending + chunk
        start = _hold_from(text)
        if len(text) - start <= _MAX_PENDING:
            self._pending = text[start:]
            text = text[:start]
        else:
            self._pending = ""
        return self._check(text)

    def flush(self) -> str:
        text, self._pending = self._pending, ""
        return self._check(text)

    @property
    def report(self) -> FigureReport:
        return FigureReport(
            markers=self._markers,
            unknown_markers=self._unknown,
            copied_amounts=self._copied,
            unverified_amounts=self._unverified,
        )

    def _check(self, text: str) -> str:
        return _FIGURE.sub(self._replacement, text) if text else text

    def _replacement(self, match: re.Match[str]) -> str:
        key = match.group("key")
        if key is not None:
            money = self._book.value_of(key) if _VALID_KEY.fullmatch(key) else None
            if money is None:
                self._unknown += 1
                return UNAVAILABLE_FIGURE
            self._markers += 1
            return format_euros(money)
        number = match.group("number") or match.group("prefixed")
        value = parse_amount(number)
        if value is not None and self._book.is_known(value):
            self._copied += 1
            return match.group()
        self._unverified += 1
        return UNVERIFIED_FIGURE


def _hold_from(text: str) -> int:
    """Desde dónde retener el final de ``text``; ``len(text)`` si no hay nada que retener.

    Lo que puede empezar un marcador o un importe se retiene, pero nunca se
    corta una cifra ya completa: en «999,99 € » el «€ » del final también
    podría empezar «€ 300», y retenerlo solo dejaría pasar «999,99» sin su
    moneda, sin comprobar. Si la retención cae dentro de una cifra que ya
    termina antes del final, se sigue buscando detrás; si la cifra llega al
    final (puede seguir: «300 eur» → «300 euros»), se retiene entera.
    """
    position = 0
    while True:
        held = _PENDING_MARKER.search(text, position) or _PENDING_AMOUNT.search(text, position)
        if held is None:
            return len(text)
        start = held.start()
        figure = next(
            (match for match in _FIGURE.finditer(text) if match.end() > start),
            None,
        )
        if figure is None or figure.start() >= start:
            # La retención empieza antes de cualquier cifra o con ella: se retiene todo.
            return start
        if figure.end() < len(text):
            # Empieza dentro de una cifra ya terminada: se busca detrás de ella.
            position = figure.end()
            continue
        return figure.start()
