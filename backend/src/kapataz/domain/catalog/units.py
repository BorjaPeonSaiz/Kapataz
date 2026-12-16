"""Unidades de las líneas: «ud», «m», «m2», «h»… en su forma normalizada (ADR-023).

El mismo concepto se cobra distinto por unidad y por metro, así que el precio
habitual solo junta muestras de la misma unidad. En el papel la unidad se
escribe de mil formas («Ud.», «uds», «m²», «M2», «horas»): se comparan en su
forma normalizada, no tal cual.

Una unidad que falta no excluye nada: las líneas de las facturas emitidas no
la guardan (``LineItem``) y muchas del histórico no la imprimen. Solo se
separan dos unidades que constan y son distintas.
"""

import unicodedata
from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

# Formas habituales en presupuestos y facturas de oficios, ya en minúsculas,
# sin tildes, sin puntos ni espacios. Lo que no está aquí se compara tal cual
# (tras esa misma limpieza): dos unidades raras iguales siguen juntándose.
_SYNONYMS: Final[Mapping[str, str]] = MappingProxyType(
    {
        **dict.fromkeys(
            ("u", "ud", "uds", "un", "und", "unid", "unids", "unidad", "unidades"), "ud"
        ),
        **dict.fromkeys(("pza", "pzas", "pieza", "piezas"), "ud"),
        # En los oficios, «ml» es metro lineal, no mililitro.
        **dict.fromkeys(
            ("m", "ml", "mts", "metro", "metros", "metrolineal", "metroslineales"), "m"
        ),
        **dict.fromkeys(("m2", "mc", "metro2", "metrocuadrado", "metroscuadrados"), "m2"),
        **dict.fromkeys(("m3", "metro3", "metrocubico", "metroscubicos"), "m3"),
        **dict.fromkeys(("h", "hr", "hrs", "hora", "horas"), "h"),
        **dict.fromkeys(("dia", "dias", "jornada", "jornadas"), "dia"),
        **dict.fromkeys(("kg", "kgs", "kilo", "kilos", "kilogramo", "kilogramos"), "kg"),
        **dict.fromkeys(("pa", "partidaalzada", "alzada", "global", "gl"), "pa"),
    }
)


def normalize_unit(raw: str | None) -> str | None:
    """La unidad en su forma canónica, o None si no consta.

    Minúsculas, sin tildes, sin espacios ni puntos y con «²» y «³» como cifras;
    después, el sinónimo. Función pura.
    """
    if raw is None:
        return None
    folded = unicodedata.normalize("NFKD", raw.casefold())
    cleaned = "".join(
        char
        for char in folded
        if not unicodedata.combining(char) and not char.isspace() and char not in "._-"
    )
    if not cleaned:
        return None
    return _SYNONYMS.get(cleaned, cleaned)


def units_compatible(first: str | None, second: str | None) -> bool:
    """Si dos líneas pueden compartir precio por unidad: falta una o son la misma."""
    a, b = normalize_unit(first), normalize_unit(second)
    return a is None or b is None or a == b
