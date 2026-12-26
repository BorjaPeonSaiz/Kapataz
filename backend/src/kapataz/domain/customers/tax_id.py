"""Objeto de valor TaxId: NIF español de persona física (DNI), extranjero (NIE) o entidad (CIF).

La v1 solo admite NIF español (plan §1.4, RN-F-06). Los identificadores
extranjeros quedan preparados en la base de datos (``tax_id_type`` y
``tax_id_country``), pero no tienen objeto de valor hasta que se admitan.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Self

from kapataz.domain.aeat_limits import TAX_ID_LENGTH
from kapataz.domain.customers.errors import InvalidTaxIdError
from kapataz.domain.redaction import redacted_tax_id

# Letra de control del DNI y del NIE: resto de dividir el número entre 23.
_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
# El NIE sustituye su letra inicial por una cifra antes de calcular el control.
_NIE_PREFIX = {"X": "0", "Y": "1", "Z": "2"}
# K, L y M son NIF de personas físicas sin DNI (menores, extranjeros sin NIE):
# se calculan como un DNI con un cero delante.
_PERSON_SPECIAL_PREFIXES = "KLM"
# Letras de control del CIF, indexadas por el dígito calculado.
_CIF_CONTROL_LETTERS = "JABCDEFGHI"
_CIF_ENTITY_LETTERS = "ABCDEFGHJNPQRSUVW"
# Entidades cuyo control es siempre letra (no residentes, organismos públicos,
# entidades religiosas…) y siempre cifra (sociedades anónimas y limitadas…).
_CIF_LETTER_CONTROL = "NPQRSW"
_CIF_DIGIT_CONTROL = "ABEH"

_DNI_NUMBER_LENGTH = 8
_CIF_NUMBER_LENGTH = 7

_DNI_PATTERN = re.compile(r"^\d{8}[A-Z]$")
_NIE_PATTERN = re.compile(r"^[XYZ]\d{7}[A-Z]$")
_SPECIAL_PATTERN = re.compile(r"^[KLM]\d{7}[A-Z]$")
_CIF_PATTERN = re.compile(r"^[A-Z]\d{7}[A-Z0-9]$")
# Separadores que se imprimen o se escriben en un NIF y no forman parte de él:
# espacios en blanco de cualquier tipo (también tabuladores, saltos de línea y
# el espacio duro de un PDF), puntos, guiones y barras («B-39/145198»). Es el
# único criterio de la app: el NIF enlaza clientes (RF-IN-08), y si el modelo y
# la corrección del usuario lo limpiaran distinto, el mismo NIF no casaría.
#
# Un guion puede ser también uno tipográfico: Word y LibreOffice cambian « - »
# por « – » al escribir, y NFKC no lo convierte en «-» (hallazgo S5-02). Valen
# como «-» el guion, el guion sin salto, el de cifra, la semirraya, la raya, la
# barra horizontal y el signo menos.
PRINTED_DASHES = (
    "\N{HYPHEN}\N{NON-BREAKING HYPHEN}\N{FIGURE DASH}\N{EN DASH}\N{EM DASH}"
    "\N{HORIZONTAL BAR}\N{MINUS SIGN}"
)
_SEPARATORS = re.compile(rf"[\s./\-{PRINTED_DASHES}]")

# Prefijo de país de un NIF-IVA español («ESB12345674»): es el mismo NIF.
SPAIN_VAT_PREFIX: Final = "ES"

# NIF-IVA de los demás Estados de la UE: prefijo y lo que va detrás, según el
# formato de cada país. Con un formato común, un NIF español mal leído («SI234567X»
# por «51234567X») pasaría por extranjero (S9b-10).
_EU_VAT_BODIES: Final = {
    "AT": r"U\d{8}",
    "BE": r"\d{10}",
    "BG": r"\d{9,10}",
    "CY": r"\d{8}[A-Z]",
    "CZ": r"\d{8,10}",
    "DE": r"\d{9}",
    "DK": r"\d{8}",
    "EE": r"\d{9}",
    "EL": r"\d{9}",
    "FI": r"\d{8}",
    "FR": r"[A-Z0-9]{2}\d{9}",
    "HR": r"\d{11}",
    "HU": r"\d{8}",
    "IE": r"\d[A-Z0-9]\d{5}[A-Z]{1,2}",
    "IT": r"\d{11}",
    "LT": r"\d{9}|\d{12}",
    "LU": r"\d{8}",
    "LV": r"\d{11}",
    "MT": r"\d{8}",
    "NL": r"\d{9}B\d{2}",
    "PL": r"\d{10}",
    "PT": r"\d{9}",
    "RO": r"\d{2,10}",
    "SE": r"\d{12}",
    "SI": r"\d{8}",
    "SK": r"\d{10}",
}
# El prefijo es el código ISO 3166-1 del país salvo el de Grecia, que imprime «EL».
_COUNTRY_OF_PREFIX: Final = {"EL": "GR"}
# Un NIF-IVA de otro país dentro de un texto: de corrido, o con el prefijo en
# mayúsculas y un separador («DE 123456789»). Al menos seis caracteres tras el
# prefijo: el rumano admite dos cifras, y «RO25» suele ser una referencia.
_EU_VAT_SHAPE: Final = "|".join(
    rf"(?:{prefix}|(?-i:{prefix})[ .\-])(?=[A-Z0-9]{{6}})(?:{body})"
    for prefix, body in _EU_VAT_BODIES.items()
)

# Un NIF escrito de corrido con su forma exacta (DNI, NIE, K/L/M y CIF, también
# con el «ES» de un NIF-IVA, y los NIF-IVA de la UE), aunque el control no cuadre:
# uno mal escrito o mal leído por el OCR sigue identificando a alguien. Es lo que
# la seudonimización sustituye y el troceado de la búsqueda y el log quitan sin
# validar. Se construye con las mismas letras que la validación para que las dos
# no puedan divergir.
TAX_ID_SHAPE: Final = re.compile(
    r"(?<![A-Za-z0-9])"
    rf"(?:(?:{SPAIN_VAT_PREFIX})?"
    rf"(?:\d{{8}}[A-Z]|[{''.join(_NIE_PREFIX)}{_PERSON_SPECIAL_PREFIXES}]\d{{7}}[A-Z]"
    rf"|[{_CIF_ENTITY_LETTERS}]\d{{7}}[0-9{_CIF_CONTROL_LETTERS}])"
    rf"|{_EU_VAT_SHAPE})"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)


class TaxIdKind(StrEnum):
    DNI = "dni"
    NIE = "nie"
    CIF = "cif"


@dataclass(frozen=True, slots=True)
class TaxId:
    """NIF normalizado (mayúsculas, sin espacios ni guiones) y con el control correcto."""

    value: str
    # Se deduce del valor al validarlo; guardarlo evita repetir el cálculo y
    # que exista un TaxId sin tipo.
    kind: TaxIdKind = field(init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        kind = _kind_of(self.value)
        if kind is None:
            raise InvalidTaxIdError("NIF no válido o sin normalizar.")
        object.__setattr__(self, "kind", kind)

    @classmethod
    def parse(cls, raw: str) -> Self:
        return cls(normalize_printed_tax_id(raw))

    @classmethod
    def from_printed(cls, value: str) -> Self | None:
        """El NIF impreso como ``TaxId``, o None si no es un NIF español válido.

        Un NIF impreso mal leído o de otro país no es un error: el documento se
        conserva tal cual y simplemente no enlaza por NIF (RF-IN-08).
        """
        try:
            return cls.parse(value)
        except InvalidTaxIdError:
            return None

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        # Política común de ``domain.redaction``, la misma que el NIF impreso.
        return f"TaxId('{redacted_tax_id(self.value)}')"


def normalize_printed_tax_id(raw: str) -> str:
    """El NIF sin separadores y en mayúsculas, que es como se guarda y se compara.

    No valida: lo impreso puede ser un NIF erróneo o extranjero y se conserva
    igual (RF-IN-03). Es idempotente.
    """
    return _SEPARATORS.sub("", raw).upper()


def domestic_tax_id(raw: str) -> str:
    """El NIF impreso normalizado y sin el prefijo «ES» si lo que queda es un NIF válido.

    Un proveedor puede imprimir su NIF o el del cliente como NIF-IVA
    («ES B-12345674»). Para comparar dos NIF (RN-14) y deduplicar proveedores
    (RF-CM-02), el NIF-IVA español y el NIF son el mismo. No valida: lo que no
    es un NIF español se devuelve normalizado, sin más. Es idempotente.
    """
    value = normalize_printed_tax_id(raw)
    rest = value.removeprefix(SPAIN_VAT_PREFIX)
    if rest != value and TaxId.from_printed(rest) is not None:
        return rest
    return value


def eu_vat_country(value: str) -> str | None:
    """El país (ISO 3166-1) de un NIF-IVA de otro Estado de la UE, o None si no lo parece.

    ``value`` va normalizado. No se valida el control, distinto en cada país.
    """
    prefix, body = value[:2], value[2:]
    pattern = _EU_VAT_BODIES.get(prefix)
    if pattern is None or not re.fullmatch(pattern, body, re.ASCII):
        return None
    return _COUNTRY_OF_PREFIX.get(prefix, prefix)


def _kind_of(value: str) -> TaxIdKind | None:
    if len(value) != TAX_ID_LENGTH or not value.isascii():
        return None
    if _DNI_PATTERN.fullmatch(value):
        return TaxIdKind.DNI if dni_letter(value[:8]) == value[8] else None
    if _SPECIAL_PATTERN.fullmatch(value):
        return TaxIdKind.DNI if dni_letter("0" + value[1:8]) == value[8] else None
    if _NIE_PATTERN.fullmatch(value):
        digits = _NIE_PREFIX[value[0]] + value[1:8]
        return TaxIdKind.NIE if dni_letter(digits) == value[8] else None
    if _CIF_PATTERN.fullmatch(value) and value[0] in _CIF_ENTITY_LETTERS:
        return TaxIdKind.CIF if _cif_control_matches(value) else None
    return None


def dni_letter(digits: str) -> str:
    """Letra de control de un DNI (ocho cifras) o de un NIE con su letra ya sustituida.

    Pública para que el generador de datos sintéticos (ADR-020) no copie el
    algoritmo: si los dos divergieran, los NIF sintéticos dejarían de validar.
    """
    if len(digits) != _DNI_NUMBER_LENGTH or not (digits.isascii() and digits.isdigit()):
        raise ValueError("Hacen falta ocho cifras.")
    return _DNI_LETTERS[int(digits) % 23]


def cif_control_digit(digits: str) -> int:
    """Control de un CIF (0 a 9) a partir de sus siete cifras centrales.

    Las entidades con control en letra lo llevan en ``"JABCDEFGHI"[control]``.
    Pública por la misma razón que ``dni_letter``.
    """
    if len(digits) != _CIF_NUMBER_LENGTH or not (digits.isascii() and digits.isdigit()):
        raise ValueError("Hacen falta siete cifras.")
    even_sum = sum(int(d) for d in digits[1::2])
    odd_sum = sum(sum(divmod(int(d) * 2, 10)) for d in digits[0::2])
    return (10 - (even_sum + odd_sum) % 10) % 10


def _cif_control_matches(value: str) -> bool:
    entity, digits, control = value[0], value[1:8], value[8]
    check = cif_control_digit(digits)
    as_digit, as_letter = str(check), _CIF_CONTROL_LETTERS[check]
    # Los CIF de no residentes empiezan por «00» y llevan siempre letra.
    if entity in _CIF_LETTER_CONTROL or digits.startswith("00"):
        return control == as_letter
    if entity in _CIF_DIGIT_CONTROL:
        return control == as_digit
    return control in {as_digit, as_letter}


# ----------------------------------------------------------------- NIF impresos en un texto
#
# Un NIF impreso con separadores («12.345.678-Z», «B-39.145.198», «B – 12345674»)
# solo cuenta si el control cuadra: así no se confunde con un número de pedido o
# una referencia que se le parezca. Lo buscan la seudonimización (lo que llega
# a Claude, RN-11), el troceado de la búsqueda (lo que se indexa, LLM08) y el
# log, y tienen que ver los mismos: por eso la búsqueda vive aquí y no en cada
# uno (hallazgo R5-01 de la revisión del Bloque 5: los dos fallos de la rama
# hubo que arreglarlos en dos copias).
#
# Entre dos caracteres va como mucho un separador. Junto a una letra (tras la
# inicial de un NIE, K/L/M o CIF, o antes del control): espacios, o un signo
# (``PRINTED_SIGN``) con espacios a cada lado o sin ellos («12.345.678 - Z»;
# hallazgo S5-02). Entre dos cifras: espacios, punto o barra, nunca un guion,
# que es lo que separa las partes de un número de documento («F-2025-0002»
# tiene la forma de un CIF). Los espacios son de uno a cuatro y de la misma
# línea (también el duro y el fino de un PDF): más es el hueco de una columna,
# y un salto de línea separa datos distintos. En un texto que ya tiene un solo
# espacio entre palabras, como el del troceado, es lo mismo que un espacio.
#
# El hueco lo fija el dominio y no quien llama (hallazgo S5-10): la búsqueda no
# recibe expresiones de fuera, y todas sus repeticiones están acotadas. El
# texto viene de PDF no confiables y no puede provocar un retroceso
# catastrófico (ReDoS); las alternativas de cada separador no se solapan (la
# primera exige el signo).
#
# Se busca desde cada posición (dentro de un «lookahead») y con cada forma por
# separado, letra y 7 cifras u 8 cifras, más el control: un candidato que no
# valida no tapa al NIF que empieza dentro («3 12.345.678», de «Pedido 3
# 12.345.678-Z») ni al que empieza en el mismo sitio y es más corto
# («B-12.345.674 y», de «B-12.345.674 y otros»).

# Un signo que puede separar los caracteres de un NIF impreso: punto, barra o
# cualquier guion. Es una clase de expresión regular; la usan también el
# troceado y el diccionario de la seudonimización (``registered_tax_id_pattern``).
PRINTED_SIGN: Final = rf"[./\-{PRINTED_DASHES}]"
# Lo que corta una línea: el hueco de un NIF no cruza de una a otra.
_LINE_BREAKS = (
    "\N{LINE FEED}\N{CARRIAGE RETURN}\N{LINE TABULATION}\N{FORM FEED}"
    "\N{INFORMATION SEPARATOR FOUR}\N{INFORMATION SEPARATOR THREE}"
    "\N{INFORMATION SEPARATOR TWO}\N{NEXT LINE}\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}"
)
_GAP = rf"[^\S{_LINE_BREAKS}]{{1,4}}"
_EDGE = rf"(?:(?:{_GAP})?{PRINTED_SIGN}(?:{_GAP})?|{_GAP})"
_MIDDLE = rf"(?:{_GAP}|[./])"
# El prefijo de un NIF-IVA español: pegado, o en mayúsculas y con separador
# («ESB-12345674», «ES 12345678-Z»); en minúsculas y suelto, «es» es una palabra.
_SPAIN_PREFIX = rf"(?:{SPAIN_VAT_PREFIX}|(?-i:{SPAIN_VAT_PREFIX}){_EDGE})?"
# Letra y 7 cifras (NIE, K/L/M y CIF) u 8 cifras (DNI); detrás, el control.
_PRINTED_TAX_ID_PATTERNS: Final = tuple(
    re.compile(
        rf"(?<![A-Za-z0-9])(?=({_SPAIN_PREFIX}{head}\d(?:{_MIDDLE}?\d){{{digits - 1}}}"
        rf"{_EDGE}?[A-Z0-9])"
        r"(?![A-Za-z0-9]))",
        re.IGNORECASE,
    )
    for head, digits in ((rf"[A-Z]{_EDGE}?", 7), ("", 8))
)

type TaxIdSpanFilter = Callable[[str, int, int], bool]


def printed_tax_id_spans(
    text: str, *, accept: TaxIdSpanFilter | None = None
) -> list[tuple[int, int]]:
    """Tramos ``(inicio, fin)`` de ``text`` con un NIF impreso válido, ordenados y sin solapes.

    ``accept(text, inicio, fin)`` descarta candidatos válidos que quien llama
    sabe que no son un NIF (la seudonimización: una fecha o la parte entera de
    un importe). Solo se le pregunta por los que validan.

    Los tramos válidos que se solapan se devuelven juntos: en «a 10000008 E»,
    «a 10000008» es un CIF válido y «10000008 E» un DNI válido, y se tapan con
    un solo tramo en vez de dejar el resto de uno suelto.
    """
    return merge_spans(
        match.span(1)
        for pattern in _PRINTED_TAX_ID_PATTERNS
        for match in pattern.finditer(text)
        if TaxId.from_printed(domestic_tax_id(match.group(1))) is not None
        and (accept is None or accept(text, *match.span(1)))
    )


# Entre dos caracteres de un NIF ya conocido: un espacio, o un signo con un
# espacio a cada lado o sin él.
_REGISTERED_SEPARATOR = rf"(?:\s?{PRINTED_SIGN}\s?|\s)?"


def registered_tax_id_pattern(value: str) -> str:
    """Expresión que encuentra ``value``, un NIF ya conocido, impreso con cualquier separador.

    Para el NIF registrado de una parte (el diccionario de la seudonimización)
    o el impreso en el propio documento (el troceado). A diferencia de
    ``printed_tax_id_spans``, admite un guion entre cifras y cruza de línea: se
    busca un valor concreto, así que no hay falsos positivos, y uno partido
    entre dos líneas también se encuentra. Solo cuentan sus letras y cifras.
    Uno español se encuentra también con el prefijo de su NIF-IVA («ESB12345674»,
    «ES B-12345674»), que entra en el tramo. Se compila con ``re.IGNORECASE``.
    """
    body = _REGISTERED_SEPARATOR.join(re.escape(char) for char in value if char.isalnum())
    return rf"(?<![A-Za-z0-9]){_SPAIN_PREFIX}{body}(?![A-Za-z0-9])"


def merge_spans(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Los tramos ordenados; los que se solapan, juntos, y los que solo se tocan, separados."""
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged
