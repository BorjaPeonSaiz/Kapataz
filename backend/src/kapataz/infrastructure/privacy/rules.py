"""Capas deterministas de la seudonimización: diccionario de la cuenta y patrones (ADR-030).

Las comparten ``PresidioPseudonymizer`` (que añade el reconocimiento de nombres
con spaCy) y ``FakePseudonymizer``. Todo trabaja sobre posiciones del texto
original: cada capa propone tramos (``Span``) y ``resolve`` se queda con los de
más prioridad cuando se solapan (diccionario > patrones > reconocimiento de
nombres). Un tramo de menos prioridad que pisa a otro se recorta, no se
descarta entero, para no dejar a la vista la parte que no se solapa.

Las expresiones regulares tienen repeticiones acotadas y clases de caracteres
disjuntas: el texto viene de PDF no confiables y no puede provocar un
retroceso catastrófico (ReDoS).
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from enum import IntEnum

from kapataz.application.ports.pseudonymizer import (
    ALIAS_PATTERN,
    AccountDictionary,
    AliasKind,
    AliasTable,
    KnownParty,
    PseudonymizationError,
)
from kapataz.domain.customers.tax_id import TaxId, normalize_printed_tax_id


class Layer(IntEnum):
    """Prioridad de cada capa: menor gana."""

    DICTIONARY = 0
    PATTERN = 1
    NER = 2


@dataclass(frozen=True, slots=True)
class Span:
    start: int
    end: int
    kind: AliasKind
    layer: Layer
    # Clave de la tabla de equivalencias: agrupa variantes del mismo dato.
    key: str
    # Valor que se restituye. None: el texto del tramo tal cual.
    canonical: str | None = None
    # Prioridad dentro de la capa (la regla de patrón): menor gana.
    rank: int = 0

    def __repr__(self) -> str:
        return f"Span({self.start}, {self.end}, {self.kind.value}, {self.layer.name})"


# ----------------------------------------------------------------- claves


def _compatible(value: str) -> str:
    """NFKC: «１２３» y «123», o «Ｚ» y «Z», son el mismo dato y dan la misma clave."""
    return unicodedata.normalize("NFKC", value)


def _digits(value: str) -> str:
    return "".join(char for char in _compatible(value) if char.isdigit())


def tax_id_key(value: str) -> str:
    # La normalización común del dominio: la clave no decide tramos, solo
    # agrupa variantes del mismo NIF bajo un seudónimo. Los patrones de NIF
    # admiten los mismos separadores que el dominio, así que todas las formas
    # impresas del mismo NIF dan la misma clave.
    return f"nif:{normalize_printed_tax_id(_compatible(value))}"


def phone_key(value: str) -> str:
    digits = _digits(value)
    if digits.startswith("0034"):
        digits = digits[4:]
    elif value.lstrip().startswith("+34"):
        digits = digits[2:]
    return f"tel:{digits}"


def email_key(value: str) -> str:
    return f"email:{_compatible(value).strip().casefold()}"


def iban_key(value: str) -> str:
    return f"iban:{re.sub(r'\s|-', '', _compatible(value)).upper()}"


def text_key(value: str) -> str:
    return f"txt:{_strip_accents(' '.join(value.split())).casefold()}"


def _strip_accents(value: str) -> str:
    decomposed = unicodedata.normalize("NFD", value)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


# ----------------------------------------------------------------- diccionario

_ACCENT_CLASSES = {
    "a": "aáàâäã",
    "e": "eéèêë",
    "i": "iíìîï",
    "o": "oóòôöõ",
    "u": "uúùûü",
    "n": "nñ",
    "c": "cç",
}
_LEGAL_FORM = re.compile(
    r"[\s,]+(?:S\.?\s?L\.?(?:\s?[UNP]\.?)?|S\.?\s?A\.?(?:\s?U\.?)?|S\.?\s?Coop\.?|C\.?\s?B\.?"
    r"|S\.?\s?C\.?|S\.?\s?L\.?\s?L\.?)\s*$",
    re.IGNORECASE,
)
_CAPITALIZED_WORD = re.compile(r"^[^\W\d_][^\W\d_'’.-]*(?:['’.-][^\W\d_]+)*\.?$")
MIN_VARIANT_LENGTH = 6


def _loose_text_pattern(value: str) -> str:
    """Patrón de un nombre o una dirección: sin distinguir mayúsculas, tildes ni espacios."""
    parts: list[str] = []
    for char in " ".join(value.split()):
        if char == " ":
            parts.append(r"\s+")
            continue
        base = _strip_accents(char).lower()
        accents = _ACCENT_CLASSES.get(base)
        parts.append(f"[{accents}]" if accents else re.escape(char))
    return r"(?<!\w)" + "".join(parts) + r"(?!\w)"


def _loose_identifier_pattern(value: str, *, separators: str) -> str:
    """Patrón de un NIF o un IBAN: los mismos caracteres, con separadores opcionales."""
    chars = [char for char in value if char.isalnum()]
    body = separators.join(re.escape(char) for char in chars)
    return r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])"


def _tax_id_pattern(value: str) -> str:
    # Los separadores del dominio (``normalize_printed_tax_id``), uno como mucho
    # entre dos caracteres. Aquí sí cruzan de línea: el valor es el registrado,
    # así que no hay falsos positivos, y un NIF registrado partido entre dos
    # líneas también se tapa.
    return _loose_identifier_pattern(value, separators=r"(?:\s|[./\-])?")


def _phone_pattern(value: str) -> str | None:
    digits = phone_key(value).removeprefix("tel:")
    if len(digits) < 6:  # noqa: PLR2004 - un teléfono más corto no se reconoce
        return None
    body = r"[\s.\-]?".join(digits)
    return r"(?<![\w+])(?:(?:\+|00)34[\s.\-]?)?" + body + r"(?!\d)"


def name_variants(name: str) -> tuple[str, ...]:
    """El nombre registrado y las formas cortas con que suele aparecer.

    - Razón social sin la forma jurídica: «Edificaciones Cuadrado S.L.» →
      «Edificaciones Cuadrado».
    - Persona con tres o más palabras: nombre y primer apellido, y los dos
      apellidos («Marta López García» → «Marta López», «López García»).

    Solo se aceptan variantes de dos palabras o más, todas en mayúscula inicial
    y sin cifras, para no sustituir palabras comunes.
    """
    clean = " ".join(name.split())
    variants = [clean]
    without_legal_form = _LEGAL_FORM.sub("", clean)
    if without_legal_form != clean:
        variants.append(without_legal_form)
    else:
        words = clean.split(" ")
        if len(words) >= 3:  # noqa: PLR2004 - nombre y dos apellidos
            variants.extend((" ".join(words[:2]), " ".join(words[-2:])))
    accepted: list[str] = []
    for variant in variants:
        words = variant.split(" ")
        if variant is not clean and (
            len(words) < 2  # noqa: PLR2004
            or len(variant) < MIN_VARIANT_LENGTH
            or not all(_CAPITALIZED_WORD.match(word) and word[0].isupper() for word in words)
        ):
            continue
        if variant not in accepted:
            accepted.append(variant)
    return tuple(accepted)


@dataclass(frozen=True, slots=True)
class _DictionaryEntry:
    pattern: re.Pattern[str]
    kind: AliasKind
    key: str
    canonical: str


def _entry(pattern: str, kind: AliasKind, key: str, canonical: str) -> _DictionaryEntry:
    return _DictionaryEntry(re.compile(pattern, re.IGNORECASE), kind, key, canonical)


def _email_pattern(value: str) -> str:
    return r"(?<![\w.+-])" + re.escape(value) + r"(?![\w-])"


def _iban_pattern(value: str) -> str:
    return _loose_identifier_pattern(value, separators=r"[\s\-]?")


def _party_entries(party: KnownParty) -> Iterator[_DictionaryEntry]:
    for name in filter(str.strip, party.names):
        canonical = " ".join(name.split())
        for variant in name_variants(canonical):
            yield _entry(
                _loose_text_pattern(variant), party.name_kind, text_key(canonical), canonical
            )
    for address in filter(str.strip, party.addresses):
        canonical = " ".join(address.split())
        yield _entry(
            _loose_text_pattern(canonical), AliasKind.ADDRESS, text_key(canonical), canonical
        )
    identifiers = (
        (party.tax_ids, AliasKind.TAX_ID, _tax_id_pattern, tax_id_key),
        (party.emails, AliasKind.EMAIL, _email_pattern, email_key),
        (party.phones, AliasKind.PHONE, _phone_pattern, phone_key),
        (party.ibans, AliasKind.IBAN, _iban_pattern, iban_key),
    )
    for values, kind, build_pattern, build_key in identifiers:
        for value in values:
            canonical = value.strip()
            pattern = build_pattern(canonical) if _identifier_like(canonical) else None
            if pattern is not None:
                yield _entry(pattern, kind, build_key(canonical), canonical)


def _identifier_like(value: str) -> bool:
    # Un identificador vacío o sin letras ni cifras casaría con cualquier cosa.
    return sum(char.isalnum() for char in value) >= 3  # noqa: PLR2004


def dictionary_entries(dictionary: AccountDictionary) -> tuple[_DictionaryEntry, ...]:
    return tuple(entry for party in dictionary.parties for entry in _party_entries(party))


def dictionary_spans(text: str, entries: Iterable[_DictionaryEntry]) -> list[Span]:
    return [
        Span(
            match.start(),
            match.end(),
            entry.kind,
            Layer.DICTIONARY,
            entry.key,
            entry.canonical,
        )
        for entry in entries
        for match in entry.pattern.finditer(text)
    ]


# ----------------------------------------------------------------- diccionario con errores de OCR
#
# En un escaneado, el OCR puede leer mal un dato registrado («Pol o Marquez»,
# «reformasSgarrido», «2.2 A» por «2.º A») y la comparación exacta no lo ve.
# Para las páginas del OCR, cada dato registrado se busca también con una
# distancia de edición pequeña sobre el texto plegado (solo letras y cifras, sin
# tildes ni mayúsculas): un error cada 8 caracteres, como mucho 3, y solo datos
# de 8 caracteres o más. Un filtro de trigramas descarta antes, sin coste, los
# datos que no pueden estar en la página.

OCR_MIN_CHARS = 8
OCR_CHARS_PER_ERROR = 8
OCR_MAX_ERRORS = 3
_GRAM = 3


def _fold_char(char: str) -> str:
    return _strip_accents(char).casefold()[:1]


def _folded(text: str) -> tuple[str, list[int]]:
    """Solo letras y cifras, sin tildes y en minúscula, con la posición de cada una en ``text``."""
    chars: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        if char.isalnum():
            folded = _fold_char(char)
            if folded:
                chars.append(folded)
                positions.append(index)
    return "".join(chars), positions


def ocr_errors(length: int) -> int:
    return min(OCR_MAX_ERRORS, length // OCR_CHARS_PER_ERROR)


def approximate_matches(target: str, text: str, max_errors: int) -> list[tuple[int, int, int]]:
    """Subcadenas de ``text`` a distancia de edición ``max_errors`` o menos de ``target`` (Sellers).

    Devuelve ``(inicio, fin, distancia)`` sin solapes, de menor a mayor distancia.
    """
    if not target or not text:
        return []
    width = len(text)
    cost = [0] * (width + 1)
    start = list(range(width + 1))
    for row, char in enumerate(target, start=1):
        new_cost = [row] + [0] * width
        new_start = [0] * (width + 1)
        for column in range(1, width + 1):
            best = cost[column - 1] + (char != text[column - 1])
            origin = start[column - 1]
            if cost[column] + 1 < best:
                best, origin = cost[column] + 1, start[column]
            if new_cost[column - 1] + 1 < best:
                best, origin = new_cost[column - 1] + 1, new_start[column - 1]
            new_cost[column], new_start[column] = best, origin
        cost, start = new_cost, new_start
    candidates = [
        (cost[end], start[end], end)
        for end in range(1, width + 1)
        if cost[end] <= max_errors
        and (end == width or cost[end] <= cost[end + 1])
        and cost[end] <= cost[end - 1]
    ]
    chosen: list[tuple[int, int, int]] = []
    for distance, begin, end in sorted(candidates):
        if end > begin and all(end <= other[0] or begin >= other[1] for other in chosen):
            chosen.append((begin, end, distance))
    return sorted(chosen, key=lambda match: (match[2], match[0]))


def _grams(text: str) -> set[str]:
    return {text[index : index + _GRAM] for index in range(len(text) - _GRAM + 1)}


def _ocr_targets(dictionary: AccountDictionary) -> Iterator[tuple[str, AliasKind, str, str]]:
    """(valor plegado, tipo, clave, valor canónico) de cada dato registrado."""
    for party in dictionary.parties:
        for name in filter(str.strip, party.names):
            canonical = " ".join(name.split())
            for variant in name_variants(canonical):
                yield _folded(variant)[0], party.name_kind, text_key(canonical), canonical
        for address in filter(str.strip, party.addresses):
            canonical = " ".join(address.split())
            yield _folded(canonical)[0], AliasKind.ADDRESS, text_key(canonical), canonical
        identifiers = (
            (party.tax_ids, AliasKind.TAX_ID, tax_id_key),
            (party.emails, AliasKind.EMAIL, email_key),
            (party.phones, AliasKind.PHONE, phone_key),
            (party.ibans, AliasKind.IBAN, iban_key),
        )
        for values, kind, build_key in identifiers:
            for value in values:
                canonical = value.strip()
                yield _folded(canonical)[0], kind, build_key(canonical), canonical


def _word_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    """El tramo ampliado a palabras enteras: un nombre mal leído se tapa entero."""
    while start > 0 and text[start - 1].isalnum():
        start -= 1
    while end < len(text) and text[end].isalnum():
        end += 1
    return start, end


def ocr_dictionary_spans(text: str, dictionary: AccountDictionary) -> list[Span]:
    folded, positions = _folded(text)
    available = _grams(folded)
    spans: list[Span] = []
    for target, kind, key, canonical in _ocr_targets(dictionary):
        if len(target) < OCR_MIN_CHARS:
            continue
        errors = ocr_errors(len(target))
        # Lema de los q-gramas: con k errores, al menos (m - q + 1) - k·q trigramas siguen.
        needed = (len(target) - _GRAM + 1) - errors * _GRAM
        if sum(gram in available for gram in _grams(target)) < needed:
            continue
        for begin, end, _distance in approximate_matches(target, folded, errors):
            start, stop = _word_bounds(text, positions[begin], positions[end - 1] + 1)
            spans.append(Span(start, stop, kind, Layer.DICTIONARY, key, canonical, rank=1))
    return spans


# ----------------------------------------------------------------- patrones

_UPPER = "A-ZÁÉÍÓÚÑÜÇ"
EMAIL_PATTERN = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}")
# Dominios de primer nivel habituales y los reservados para ejemplos (RFC 2606).
_TLDS = (
    r"com|es|net|org|eu|cat|gal|eus|info|biz|io|co|me|app|dev|online|site|shop|store|"
    r"tech|pro|email|fr|pt|it|de|uk|us|mx|ar|example|test|invalid"
)
# Email leído por el OCR: la «@» sale como «S», «G », «+», «e+-»... o
# desaparece, y el resultado ya no es un email válido. Se sustituye cualquier
# palabra con dominio, y la palabra anterior si el OCR la ha separado con un
# espacio. Un dominio suelto (una web) también es un dato de contacto.
OCR_EMAIL_PATTERN = re.compile(
    rf"(?<![\w.@+\-])(?:[^\W\d_][\w.+\-]{{0,63}}[ \t](?=[\w+\-©®]{{1,64}}\.))?"
    rf"[\w.+\-©®@]{{1,64}}\.(?:{_TLDS})(?![\w\-])",
    re.IGNORECASE,
)
# IBAN de cualquier país (sin comprobar el control: uno mal copiado también es
# un dato personal) y el código de cuenta español de 20 dígitos.
IBAN_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[ \-]?[A-Z0-9]{4}){3,7}(?:[ \-]?[A-Z0-9]{1,4})?"
    r"(?![A-Za-z0-9])"
)
ACCOUNT_PATTERN = re.compile(r"(?<![\d\w])\d{4}[ \-]?\d{4}[ \-]?\d{2}[ \-]?\d{10}(?![\d\w])")
# NIF con su forma exacta (DNI, NIE, K/L/M y CIF): se sustituye aunque el
# control no cuadre, porque un NIF mal escrito o mal leído por el OCR sigue
# identificando a alguien.
STRICT_TAX_ID_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:\d{8}[A-Z]|[XYZKLM]\d{7}[A-Z]|[ABCDEFGHJNPQRSUVW]\d{7}[0-9A-J])"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)
# NIF con separadores («12.345.678-Z», «B-39.145.198», «12.345.678/Z»): solo
# si el control cuadra, validado con el objeto de valor del dominio (TaxId).
# Admite los separadores del dominio (``normalize_printed_tax_id``), uno como
# mucho entre dos caracteres y sin cruzar de línea: de uno a cuatro espacios de
# la línea (también el duro y el fino de un PDF; más es el hueco de una
# columna), punto, guion o barra. Entre dos cifras no admite guion, que es lo
# que separa las partes de un número de documento («F-2025-0002» tiene la
# forma de un CIF).
#
# Se busca desde cada posición (dentro de un «lookahead») y con cada forma por
# separado, letra y 7 cifras u 8 cifras, más el control: así un candidato que
# no valida no tapa ni al NIF que empieza dentro («3 12.345.678», de «Pedido 3
# 12.345.678-Z») ni al que empieza en el mismo sitio y es más corto
# («B-12.345.674 y», de «B-12.345.674 y domicilio»; hallazgo de ``qa-testing``
# del 02/12/2026). Los tramos válidos que se solapan se juntan en uno
# (``_merge_overlapping``). Es la misma técnica que la del troceado de la
# búsqueda (``application/search/chunking.py``), pero aquí sin normalizar el
# texto: se sustituyen tramos del original y las posiciones tienen que valer.
_INLINE_SPACE = r"[^\S\n\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]"
_INLINE_SPACES = rf"{_INLINE_SPACE}{{1,4}}"
_TAX_ID_EDGE = rf"(?:{_INLINE_SPACES}|[./\-])"
_TAX_ID_MIDDLE = rf"(?:{_INLINE_SPACES}|[./])"
LOOSE_TAX_ID_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(
        rf"(?<![A-Za-z0-9])(?=(?P<nif>{head}\d(?:{_TAX_ID_MIDDLE}?\d){{{digits - 1}}}"
        rf"{_TAX_ID_EDGE}?[A-Z0-9])(?![A-Za-z0-9])(?!,\d))",
        re.IGNORECASE,
    )
    for head, digits in ((rf"[A-Z]{_TAX_ID_EDGE}?", 7), ("", 8))
)
# Un grupo de cuatro cifras que parece un año (separado del resto) no es de un
# NIF, que se imprime de corrido o de tres en tres: es una fecha («a
# 28/02/2025») o un número de documento («F/2025/0002»).
_YEAR_GROUP = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
# Teléfono español de 9 cifras, con o sin prefijo, en cualquier agrupación. Se
# admite el segmento 4, sin atribuir, que usan los datos sintéticos (ADR-020).
# No se confunde con un importe: un importe lleva coma decimal.
PHONE_PATTERN = re.compile(
    r"(?<![\w+])(?:(?:\+|00)34[\s.\-]?)?[4-9](?:[\s.\-]?\d){8}(?![\w])(?!,\d)"
)
INTERNATIONAL_PHONE_PATTERN = re.compile(r"(?<![\w+])\+(?!34)\d{1,3}(?:[\s.\-]?\d){6,12}(?!\w)")

_STREET_TYPES = (
    r"Calle|C/|Cl\.|Avenida|Avda\.?|Av\.|Paseo|P[º°]\.?|Plaza|Pza\.?|Pl\.|Plazuela|"
    r"Glorieta|Ronda|Rambla|Camino|Cmno\.|Carretera|Ctra\.?|Callej[oó]n|Ca[ñn]ada|"
    r"Alameda|Traves[ií]a|Trav\.|Urbanizaci[oó]n|Urb\.|Pasaje|Psje\.|V[ií]a|Cuesta|"
    r"Bajada|Subida|Senda|Pol[ií]gono|Pol\.|Barrio|Bº|Carrer|R[uú]a|Partida|Paraje|"
    r"Acceso|Pasadizo|Rampa|Ruta|Sector|Vial|Muelle|Explanada|Jardines|Parque|"
    r"Colonia|Grupo|Costanilla|Diseminado|Mas[ií]a|Finca|Lugar"
)
# Código postal español (01-52) y municipio, con la provincia entre paréntesis.
_POSTAL_TOWN = (
    rf"(?:0[1-9]|[1-4]\d|5[0-2])\d{{3}}[ \t]+[{_UPPER}][\w'’.\-]{{0,40}}"
    rf"(?:[ \t]+(?:de|del|la|las|los|el|y|i|d'|[{_UPPER}][\w'’.\-]{{0,40}})){{0,6}}"
    r"(?:[ \t]*\([^)\n]{1,40}\))?"
)
# Tipo de vía, nombre (empieza en mayúscula, admite «de la»), número o «s/n», y
# lo que siga en la línea hasta el código postal y el municipio.
ADDRESS_PATTERN = re.compile(
    rf"(?<!\w)(?i:{_STREET_TYPES})[ \t]+"
    rf"(?:(?i:de|del|de la|de los|de las|la|el|los|las)[ \t]+)?[{_UPPER}0-9][^\n,;·|]{{0,80}}?"
    r",?[ \t]*(?:(?i:n)[º°.]?[ \t]*)?(?:\d{1,4}[A-Za-z]?|(?i:s/n))(?![\w])"
    rf"(?:[^\n·|]{{0,60}}?(?<!\d){_POSTAL_TOWN})?"
)
POSTAL_TOWN_PATTERN = re.compile(rf"(?<![\w\[])(?<!\d){_POSTAL_TOWN}")
# Razón social con forma jurídica: «Construcciones y Reformas Borrás S.L.».
COMPANY_PATTERN = re.compile(
    rf"(?<![\w])(?:[{_UPPER}][\w'’&.\-]{{0,40}}[ \t]+(?:(?:y|e|de|del|la|las|los|el|i|&)[ \t]+)?)"
    r"{1,6}"
    r"(?:S\.?[ \t]?L\.?(?:[ \t]?[UNP]\.?)?|S\.?[ \t]?A\.?(?:[ \t]?U\.?)?|S\.?[ \t]?Coop\.?"
    r"|C\.?[ \t]?B\.?|S\.?[ \t]?C\.?|S\.?[ \t]?L\.?[ \t]?L\.?)(?![\w])"
)
COMMUNITY_PATTERN = re.compile(
    r"(?<![\w])(?:Comunidad[ \t]+de[ \t]+(?:Propietarios|Vecinos)"
    r"|Administraci[oó]n[ \t]+de[ \t]+Fincas)(?:[ \t]+[^\n,;:]{1,80})?",
    re.IGNORECASE,
)


# Nombres por la estructura del documento, aunque no estén registrados ni los
# reconozca spaCy: lo que va tras el rótulo de una parte («Cliente»,
# «Datos del cliente:»), la línea anterior a un NIF y lo que sigue a «Fdo.:»
# o a un tratamiento. Un nombre son dos o más palabras en mayúscula inicial
# (con «de», «y»... entre ellas) y se corta antes de un rótulo como «Validez:».
_NAME_WORD = rf"[{_UPPER}][\w'’.\-]{{0,40}}(?![\w'’.\-])(?!:)"
_PARTICLE = r"(?:de|del|la|las|los|y|i|e|da|dos|van|von)"
_NAME = rf"{_NAME_WORD}(?:[ \t]+(?:{_PARTICLE}[ \t]+){{0,3}}{_NAME_WORD}){{1,6}}"
_PARTY_LABEL = (
    r"(?:datos[ \t]+del?[ \t]+)?(?:cliente|destinatario|facturar[ \t]+a|proveedor|emisor|"
    r"subcontratista|contratista|titular|comprador|vendedor|remitente|propietario|solicitante)"
)
NAME_AFTER_LABEL_LINE_PATTERN = re.compile(
    rf"(?m)^[ \t]*(?i:{_PARTY_LABEL})[ \t]*:?[ \t]*\n[ \t]*(?P<name>{_NAME})"
)
NAME_AFTER_LABEL_PATTERN = re.compile(rf"(?<!\w)(?i:{_PARTY_LABEL})[ \t]*:[ \t]*(?P<name>{_NAME})")
NAME_BEFORE_TAX_ID_PATTERN = re.compile(
    rf"(?m)^[ \t]*(?P<name>{_NAME})[^\n]*\n[ \t]*(?:NIF|CIF|DNI|NIE|N\.I\.F\.)(?!\w)"
)
NAME_AFTER_TITLE_PATTERN = re.compile(
    r"(?<!\w)(?:Fdo\.?|Firmado|Atención|A la atención de|Att\.?|Sr\.|Sra\.|Srta\.|D\.|Dña\.|"
    r"Don|Doña)[ \t]*:?[ \t]*"
    rf"(?P<name>{_NAME_WORD}(?:[ \t]+(?:{_PARTICLE}[ \t]+){{0,3}}{_NAME_WORD}){{0,6}})"
)


def _valid_tax_id(value: str) -> bool:
    return TaxId.from_printed(value) is not None


def _printed_tax_id(value: str) -> bool:
    """Un NIF impreso con separadores, válido, que no es una fecha ni un número con año."""
    return _valid_tax_id(value) and _YEAR_GROUP.search(value) is None


def _iban_like(value: str) -> bool:
    compact = re.sub(r"[\s\-]", "", value)
    # Un IBAN tiene entre 15 y 34 caracteres; menos son otra cosa (un código).
    return 15 <= len(compact) <= 34  # noqa: PLR2004


@dataclass(frozen=True, slots=True)
class _Rule:
    # Una expresión, o varias que se buscan todas (las del NIF con separadores).
    pattern: re.Pattern[str] | tuple[re.Pattern[str], ...]
    kind: AliasKind
    key: Callable[[str], str]
    accept: Callable[[str], bool] | None = None
    group: str | int = 0

    @property
    def patterns(self) -> tuple[re.Pattern[str], ...]:
        return self.pattern if isinstance(self.pattern, tuple) else (self.pattern,)


# Orden de prioridad dentro de la capa de patrones: el primero gana si se solapan.
_RULES: tuple[_Rule, ...] = (
    _Rule(EMAIL_PATTERN, AliasKind.EMAIL, email_key),
    _Rule(OCR_EMAIL_PATTERN, AliasKind.EMAIL, email_key),
    _Rule(IBAN_PATTERN, AliasKind.IBAN, iban_key, _iban_like),
    _Rule(ACCOUNT_PATTERN, AliasKind.IBAN, iban_key),
    _Rule(STRICT_TAX_ID_PATTERN, AliasKind.TAX_ID, tax_id_key),
    _Rule(LOOSE_TAX_ID_PATTERNS, AliasKind.TAX_ID, tax_id_key, _printed_tax_id, group="nif"),
    _Rule(PHONE_PATTERN, AliasKind.PHONE, phone_key),
    _Rule(INTERNATIONAL_PHONE_PATTERN, AliasKind.PHONE, phone_key),
    _Rule(ADDRESS_PATTERN, AliasKind.ADDRESS, text_key),
    _Rule(POSTAL_TOWN_PATTERN, AliasKind.ADDRESS, text_key),
    _Rule(COMPANY_PATTERN, AliasKind.ORGANIZATION, text_key),
    _Rule(COMMUNITY_PATTERN, AliasKind.ORGANIZATION, text_key),
    _Rule(NAME_AFTER_LABEL_LINE_PATTERN, AliasKind.PERSON, text_key, group="name"),
    _Rule(NAME_AFTER_LABEL_PATTERN, AliasKind.PERSON, text_key, group="name"),
    _Rule(NAME_BEFORE_TAX_ID_PATTERN, AliasKind.PERSON, text_key, group="name"),
    _Rule(NAME_AFTER_TITLE_PATTERN, AliasKind.PERSON, text_key, group="name"),
)


def pattern_spans(text: str) -> list[Span]:
    spans: list[Span] = []
    for priority, rule in enumerate(_RULES):
        for start, end in _merge_overlapping(_rule_matches(text, rule)):
            spans.append(
                Span(start, end, rule.kind, Layer.PATTERN, rule.key(text[start:end]), rank=priority)
            )
    return spans


def _rule_matches(text: str, rule: _Rule) -> Iterator[tuple[int, int]]:
    """Posiciones de lo que encuentra cada expresión de ``rule`` y acepta su filtro."""
    for pattern in rule.patterns:
        for match in pattern.finditer(text):
            # El punto final es parte de «S.L.»; en lo demás, puntuación de la frase.
            trailing = " \t," if rule.kind is AliasKind.ORGANIZATION else " \t.,"
            value = match.group(rule.group).rstrip(trailing)
            if not value or (rule.accept is not None and not rule.accept(value)):
                continue
            start = match.start(rule.group)
            yield start, start + len(value)


def _merge_overlapping(ranges: Iterable[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    """Junta los tramos de una regla que se solapan.

    Solo pasa con las que buscan dentro de un «lookahead» (el NIF con
    separadores): en «a 00000000 T», «a 00000000» es un CIF válido y
    «00000000 T», un DNI válido. Se tapan juntos, con un solo seudónimo, en vez
    de dejar el resto de uno como un tramo suelto. En las demás reglas los
    tramos no se solapan y salen igual que entran.
    """
    current: tuple[int, int] | None = None
    for start, end in sorted(ranges):
        if current is not None and start < current[1]:
            current = (current[0], max(current[1], end))
            continue
        if current is not None:
            yield current
        current = (start, end)
    if current is not None:
        yield current


# ----------------------------------------------------------------- resolución


_NAME_KINDS = frozenset({AliasKind.PERSON, AliasKind.ORGANIZATION})


def _subtract(span: Span, taken: list[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    start = span.start
    for taken_start, taken_end in taken:
        if taken_end <= start:
            continue
        if taken_start >= span.end:
            break
        if taken_start > start:
            yield start, taken_start
        start = max(start, taken_end)
    if start < span.end:
        yield start, span.end


def resolve(
    text: str, spans: Iterable[Span], *, accept_piece: Callable[[str], bool] | None = None
) -> list[Span]:
    """Tramos sin solapes. Gana la capa de más prioridad; dentro de ella, la regla y el más largo.

    Los restos de un tramo pisado se conservan si tienen alguna letra o cifra y,
    si son de la capa de reconocimiento de nombres, además si ``accept_piece``
    los da por buenos.
    """
    ordered = sorted(
        spans, key=lambda span: (span.layer, span.rank, -(span.end - span.start), span.start)
    )
    taken: list[tuple[int, int]] = []
    result: list[Span] = []
    for span in ordered:
        if span.end <= span.start:
            continue
        pieces = list(_subtract(span, taken))
        whole = pieces == [(span.start, span.end)]
        for piece_start, piece_end in pieces:
            piece = text[piece_start:piece_end]
            stripped = piece.strip(" \t\n\r.,;:·|()-")
            if not stripped:
                continue
            start, end = piece_start, piece_end
            if not whole:
                # El filtro de precisión es para los nombres (de la capa de
                # reconocimiento o de un patrón de nombre): el resto de una
                # dirección o de un dato registrado se sustituye siempre, aunque
                # lleve cifras. «Victoriano Garrido Sandoval FACTURA», con el
                # nombre registrado, no deja «FACTURA» como otro nombre.
                name_piece = span.layer is Layer.NER or (
                    span.layer is Layer.PATTERN and span.kind in _NAME_KINDS
                )
                if name_piece and accept_piece is not None and not accept_piece(stripped):
                    continue
                if not any(char.isalnum() for char in stripped):
                    continue
                start = piece_start + piece.index(stripped)
                end = start + len(stripped)
            result.append(
                Span(
                    start,
                    end,
                    span.kind,
                    span.layer,
                    span.key if whole else text_key(text[start:end]),
                    span.canonical if whole else None,
                    span.rank,
                )
            )
            taken.append((start, end))
            taken.sort()
    return sorted(result, key=lambda span: span.start)


# ----------------------------------------------------------------- sustitución

_FULLWIDTH = str.maketrans({"[": "［", "]": "］"})


def neutralize_aliases(text: str) -> str:
    """Desactiva los seudónimos que ya trae el texto de entrada (LLM05, T-37).

    Un documento puede llevar «[CLIENTE_1]» escrito para que, al restituir, se
    convierta en el nombre de un cliente. Se cambian sus corchetes por los de
    ancho completo: se lee igual y nunca se restituye. La longitud no cambia,
    así que las posiciones de los tramos siguen valiendo.
    """
    return ALIAS_PATTERN.sub(lambda match: match.group().translate(_FULLWIDTH), text)


def apply(text: str, spans: Iterable[Span], table: AliasTable) -> str:
    output: list[str] = []
    position = 0
    for span in spans:
        output.append(text[position : span.start])
        value = span.canonical if span.canonical is not None else text[span.start : span.end]
        output.append(table.alias_for(span.kind, value, key=span.key))
        position = span.end
    output.append(text[position:])
    return "".join(output)


# ----------------------------------------------------------------- forma compatible (NFKC)
#
# Un dato con caracteres de compatibilidad («１２.３４５.６７８-Z», con cifras de
# ancho completo; «Ｚ»; un espacio duro) se ve y lo lee el modelo igual que el
# normal, pero los patrones y ``TaxId`` (que solo admite ASCII) no lo
# reconocen. El diccionario y los patrones se pasan también sobre la forma
# NFKC del texto, carácter a carácter, y sus tramos se llevan a las posiciones
# del original. Lo que se envía es el texto original con los tramos
# sustituidos: la normalización solo sirve para encontrar, nunca cambia lo que
# no se tapa (ni «m²» ni «1.º»).
#
# NFKC no quita los caracteres de formato (Cf: guion blando U+00AD, anchura
# cero U+200B-U+200D, U+2060, U+FEFF...). Dentro de un identificador
# («12345678\u200bZ») no se ven y el modelo los lee como si no estuvieran,
# pero rompen los patrones. En la vista se quitan, con el mismo criterio que
# ``application/interpretation/suspicious.py``.


def _format_char(char: str) -> bool:
    return unicodedata.category(char) == "Cf"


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
        normal = "" if _format_char(char) else unicodedata.normalize("NFKC", char)
        chars.append(normal)
        positions.extend([index] * len(normal))
    return "".join(chars), positions


def _to_original(spans: Iterable[Span], positions: list[int]) -> Iterator[Span]:
    for span in spans:
        if span.end > span.start:
            yield replace(span, start=positions[span.start], end=positions[span.end - 1] + 1)


_LEAK_PATTERNS = (EMAIL_PATTERN, STRICT_TAX_ID_PATTERN, PHONE_PATTERN)


def verify(output: str, entries: Iterable[_DictionaryEntry]) -> None:
    """Comprobación final: ni un dato registrado ni un identificador evidente en la salida.

    Se comprueba la salida tal cual y en su forma NFKC sin caracteres de
    formato (``compatible_view``). No debería fallar
    nunca; si falla, es un error de las capas anteriores y la petición no se
    envía (fallo cerrado).
    """
    entries = tuple(entries)
    view = compatible_view(output)[0]
    for candidate in (output, view) if view != output else (output,):
        _verify(candidate, entries)


def _verify(output: str, entries: Iterable[_DictionaryEntry]) -> None:
    for pattern in _LEAK_PATTERNS:
        if pattern.search(output):
            raise PseudonymizationError("Queda un identificador sin seudonimizar.")
    # Un NIF válido con separadores («12.345.678/Z»): el modelo lo leería y la
    # extracción lo convertiría en un NIF del dominio.
    if any(
        _printed_tax_id(match.group("nif"))
        for pattern in LOOSE_TAX_ID_PATTERNS
        for match in pattern.finditer(output)
    ):
        raise PseudonymizationError("Queda un identificador sin seudonimizar.")
    for entry in entries:
        if entry.pattern.search(output):
            raise PseudonymizationError("Queda un dato registrado sin seudonimizar.")


def pseudonymize_text(
    text: str,
    dictionary: AccountDictionary,
    table: AliasTable,
    *,
    extra_spans: Callable[[str], Iterable[Span]] | None = None,
    accept_piece: Callable[[str], bool] | None = None,
    ocr_tolerant: bool = False,
) -> str:
    """Las tres capas sobre ``text``. ``extra_spans`` es la capa de reconocimiento de nombres.

    ``ocr_tolerant``: el texto es de una página escaneada; el diccionario se
    busca también con errores de OCR (``ocr_dictionary_spans``).

    Si falla, la tabla puede haber recibido equivalencias nuevas, pero no sale
    ningún texto: quien llama descarta la petición.
    """
    neutral = neutralize_aliases(text)
    entries = dictionary_entries(dictionary)
    spans = dictionary_spans(neutral, entries) + pattern_spans(neutral)
    view, positions = compatible_view(neutral)
    if view != neutral:
        found = dictionary_spans(view, entries) + pattern_spans(view)
        spans.extend(_to_original(found, positions))
    if ocr_tolerant:
        spans.extend(ocr_dictionary_spans(neutral, dictionary))
    if extra_spans is not None:
        spans.extend(extra_spans(neutral))
    output = apply(neutral, resolve(neutral, spans, accept_piece=accept_piece), table)
    verify(output, entries)
    return output
