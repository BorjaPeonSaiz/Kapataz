"""Vista compatible de un texto: lo que se ve igual, escrito igual (NFKC, sin formato).

Un dato con caracteres de compatibilidad («１２.３４５.６７８-Z», con cifras de
ancho completo; «Ｚ»; un espacio duro) se ve, y lo lee un modelo, igual que el
normal, pero las expresiones regulares y ``TaxId`` (que solo admite ASCII) no
lo reconocen. Quien busca datos personales busca también en la vista y lleva
lo que encuentra a las posiciones del original: la seudonimización (lo que
llega a Claude) y el troceado de la búsqueda (lo que se indexa; hallazgo
S5-11). La vista solo sirve para encontrar: nunca cambia lo que no se tapa (ni
«m²» ni «1.º»).

NFKC no quita los caracteres de formato (Cf: guion blando, los de anchura
cero, la marca de orden de bytes...). Dentro de un identificador no se ven y
un modelo lo lee como si no estuvieran, pero rompen los patrones: en la vista
se quitan. Tampoco quita otros invisibles que no son Cf (``INVISIBLE_NON_FORMAT``:
el unidor de grafemas, los selectores de variante y los rellenos de hangul;
hallazgo SL2-03), que también se quitan. Es una lista explícita: quitar todas
las marcas (Mn) borraría las tildes que no se componen con su letra.

Los caracteres de etiqueta U+E0020-E007E son un ASCII invisible: no se ven,
pero un modelo puede leerlos. En la vista se traducen a su ASCII, para que un
NIF escrito con ellos se encuentre igual que el normal (SL2-03).

Tampoco convierte los guiones tipográficos en «-»: en la vista se cambian, uno
por uno, para que un NIF como «B – 12345674» (Word y LibreOffice cambian « - »
por « – »; hallazgo S5-02) case con los patrones.
"""

import unicodedata
from typing import Final

from kapataz.domain.customers.tax_id import PRINTED_DASHES

_DASHES_AS_HYPHEN = str.maketrans(dict.fromkeys(PRINTED_DASHES, "-"))

# Invisibles que no son de formato (Cf) y que NFKC deja como están. Por nombre
# o por rango, nunca el carácter literal en el código.
INVISIBLE_NON_FORMAT: Final = frozenset(
    (
        "\N{COMBINING GRAPHEME JOINER}",
        # Selectores de variante: VS1-VS16 y VS17-VS256.
        *map(chr, range(0xFE00, 0xFE0F + 1)),
        *map(chr, range(0xE0100, 0xE01EF + 1)),
        # Rellenos de hangul: letras (Lo) que se pintan en blanco.
        "\N{HANGUL CHOSEONG FILLER}",
        "\N{HANGUL JUNGSEONG FILLER}",
        "\N{HANGUL FILLER}",
        "\N{HALFWIDTH HANGUL FILLER}",
        # Selectores de variante mongoles (U+180E, el separador, ya es Cf).
        "\N{MONGOLIAN FREE VARIATION SELECTOR ONE}",
        "\N{MONGOLIAN FREE VARIATION SELECTOR TWO}",
        "\N{MONGOLIAN FREE VARIATION SELECTOR THREE}",
        "\N{MONGOLIAN FREE VARIATION SELECTOR FOUR}",
    )
)

# Caracteres de etiqueta que copian el ASCII imprimible (U+E0020-E007E). Los
# otros dos del bloque, LANGUAGE TAG y CANCEL TAG, son Cf y se quitan.
_TAG_ASCII_FIRST: Final = 0xE0020
_TAG_ASCII_LAST: Final = 0xE007E
_TAG_OFFSET: Final = 0xE0000


def _view_of(char: str) -> str:
    """Lo que da ``char`` en la vista: su ASCII, nada o su forma NFKC con «-» por los guiones."""
    code = ord(char)
    if _TAG_ASCII_FIRST <= code <= _TAG_ASCII_LAST:
        return chr(code - _TAG_OFFSET)
    if char in INVISIBLE_NON_FORMAT or unicodedata.category(char) == "Cf":
        return ""
    return unicodedata.normalize("NFKC", char).translate(_DASHES_AS_HYPHEN)


def compatible_view(text: str) -> tuple[str, list[int]]:
    """El texto en NFKC carácter a carácter, con la posición en ``text`` de cada carácter.

    Carácter a carácter para que cada uno de la vista venga de uno solo del
    original (un «①» da «1»; un «㎡», «m2», y las dos letras apuntan a él). Los
    caracteres de formato (Cf) y los de ``INVISIBLE_NON_FORMAT`` no dan nada:
    un tramo de la vista que los rodea abarca en el original también el
    invisible. Un carácter de etiqueta da su ASCII.
    """
    chars: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        normal = _view_of(char)
        chars.append(normal)
        positions.extend([index] * len(normal))
    return "".join(chars), positions


def original_span(positions: list[int], start: int, end: int) -> tuple[int, int]:
    """El tramo ``[start, end)`` de la vista, no vacío, en posiciones del original."""
    return positions[start], positions[end - 1] + 1
