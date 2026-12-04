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
se quitan, con el mismo criterio que ``application/interpretation/suspicious.py``.

Tampoco convierte los guiones tipográficos en «-»: en la vista se cambian, uno
por uno, para que un NIF como «B – 12345674» (Word y LibreOffice cambian « - »
por « – »; hallazgo S5-02) case con los patrones.
"""

import unicodedata

from kapataz.domain.customers.tax_id import PRINTED_DASHES

_DASHES_AS_HYPHEN = str.maketrans(dict.fromkeys(PRINTED_DASHES, "-"))


def compatible_view(text: str) -> tuple[str, list[int]]:
    """El texto en NFKC carácter a carácter, con la posición en ``text`` de cada carácter.

    Carácter a carácter para que cada uno de la vista venga de uno solo del
    original (un «①» da «1»; un «㎡», «m2», y las dos letras apuntan a él). Los
    caracteres de formato (Cf) no dan nada: un tramo de la vista que los
    rodea abarca en el original también el invisible.
    """
    chars: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        normal = "" if unicodedata.category(char) == "Cf" else unicodedata.normalize("NFKC", char)
        normal = normal.translate(_DASHES_AS_HYPHEN)
        chars.append(normal)
        positions.extend([index] * len(normal))
    return "".join(chars), positions


def original_span(positions: list[int], start: int, end: int) -> tuple[int, int]:
    """El tramo ``[start, end)`` de la vista, no vacío, en posiciones del original."""
    return positions[start], positions[end - 1] + 1
