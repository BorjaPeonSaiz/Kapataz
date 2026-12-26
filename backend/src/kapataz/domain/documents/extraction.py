"""Extraction: lo que pone un documento importado, campo a campo y con su confianza.

RF-IN-03 y RF-IN-04.

Recoge lo **impreso**, errores incluidos. Lo que no cuadra no se corrige aquí:
se guarda tal cual y la revisión lo señala (RF-IN-05, ``review``). Por eso los
tipos son más laxos que los de una factura emitida:

- El tipo de IVA es un ``Percentage``, no un ``TaxRate``: el histórico puede
  traer un 18 % o un 8 % de años anteriores y conserva sus facturas como son
  (RN-F-13). ``TaxRate`` es la lista cerrada de lo que la app emite.
- El NIF es el texto impreso, no un ``TaxId``: un dígito mal leído no se podría
  representar y se perdería. La revisión lo marca (``nif_no_valido``).
- El número es texto, no un ``DocumentNumber``: lo puso otro programa y no
  pertenece a ninguna serie de la app (RN-F-08).
- No hay base, cuota ni total «del dominio» calculados: solo lo impreso. Los
  calcula ``review`` para compararlos, y ``historical`` al aprobar.

Una extracción no cambia: corregirla (RF-IN-06) es crear otra con origen
``REVIEW``. Así la del modelo se conserva para medir la extracción (RNF-06) y
la confianza (RF-IN-04) contra lo que corrigió el usuario.

El **asunto** del trabajo («Trabajo:», «Obra:», «Asunto:» o «Descripción del
trabajo:» en el papel; decisión 1 del Bloque 5, aprobada por Borja el
01/12/2026) es lo que dice qué se hizo, y la búsqueda de trabajos parecidos
(ADR-007) lo necesita. Es opcional: muchos documentos no lo imprimen.
"""

import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Final

from kapataz.domain.billing.money import Money
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.documents.errors import InvalidExtractionError
from kapataz.domain.documents.ids import ExtractionId
from kapataz.domain.documents.issuer import DocumentSide
from kapataz.domain.documents.unit_price import UnitPrice
from kapataz.domain.redaction import masked_repr, name_repr, tax_id_repr

# Ningún texto de una factura de oficio se acerca a esto; más largo solo puede
# ser un error de lectura o un intento de colar un texto enorme en la revisión.
MAX_TEXT_LENGTH = 1000
# Un NIF español tiene 9 caracteres; un NIF-IVA europeo, hasta 14. 20 deja
# margen para lo impreso sin admitir párrafos.
MAX_TAX_ID_LENGTH = 20
MAX_LINES = 500
# Los tipos de IVA que han existido en España caben de sobra.
MAX_VAT_ROWS = 10
# El asunto es una frase: el tipo de trabajo y, a veces, dónde («Certificación
# n.º 3 de la obra «Reforma integral de local en planta baja»»). 200 caracteres
# caben de sobra; más es un párrafo mal leído, que además ensuciaría la búsqueda.
MAX_SUBJECT_LENGTH = 200
# Ruta del asunto en ``Extraction.fields`` y en ``extraction_fields``.
SUBJECT_PATH: Final = "subject"
# Lo que queda de un NIF tras ``normalize_printed_tax_id``: solo letras y cifras
# ASCII. Cualquier otro carácter es que no se normalizó o que no es un NIF.
_PRINTED_TAX_ID = re.compile(r"[A-Z0-9]+")


def is_printed_tax_id(value: str) -> bool:
    """Si ``value`` es un NIF impreso ya normalizado y de longitud razonable.

    Lo comparten la extracción, el histórico y el adaptador del modelo para que
    un mismo NIF no se acepte en un sitio y se rechace en otro.
    """
    return len(value) <= MAX_TAX_ID_LENGTH and _PRINTED_TAX_ID.fullmatch(value) is not None


def is_printed_text(text: str) -> bool:
    """Si ``text`` vale como texto impreso: no vacío, sin espacios en los bordes y acotado."""
    return bool(text.strip()) and text == text.strip() and len(text) <= MAX_TEXT_LENGTH


def normalize_subject(text: str) -> str | None:
    """El asunto en su forma canónica: cada tramo de espacios en blanco, uno solo.

    Un asunto impreso en dos renglones llega con un salto de línea, y para
    enseñarlo y para buscarlo es la misma frase. Vacío es que no está. No
    recorta lo que sobra de largo ni quita otros caracteres de control: eso no
    es una forma de escribir el asunto, sino un error de lectura que rechaza
    ``is_subject_text`` y que decide quien construye la extracción.
    """
    return " ".join(text.split()) or None


def is_subject_text(text: str) -> bool:
    """Si ``text`` vale como asunto: normalizado, acotado y sin caracteres de control.

    Lo comparten la extracción y el histórico, como ``is_printed_text``: un
    asunto que se pudo aprobar siempre cabe en el histórico.
    """
    return (
        normalize_subject(text) == text
        and len(text) <= MAX_SUBJECT_LENGTH
        # Un carácter de control (un NUL, un escape de terminal) no se imprime
        # en un papel: es basura de la lectura o un intento de colarlo.
        and not any(unicodedata.category(char) == "Cc" for char in text)
    )


class DocumentKind(StrEnum):
    """Clase del documento (RF-IN-02).

    Los valores son los de la verdad de referencia (ADR-020) y los que ve el
    clasificador, que trabaja en español: así no hay tabla de traducción que
    pueda desalinearse. ``INVOICE`` y ``QUOTE`` son **del profesional**; las
    tres de proveedor acaban en compras, aparte de las ventas (RN-14, ADR-036).
    """

    INVOICE = "factura"
    QUOTE = "presupuesto"
    SUPPLIER_INVOICE = "factura_proveedor"
    SUPPLIER_DELIVERY_NOTE = "albaran_proveedor"
    SUPPLIER_OFFER = "oferta_proveedor"
    OTHER = "otro"

    @property
    def side(self) -> DocumentSide | None:
        """De quién es un documento de esta clase; None si es «otro»."""
        if self is DocumentKind.OTHER:
            return None
        return DocumentSide.SUPPLIER if self in _SUPPLIER_KINDS else DocumentSide.OWN

    @property
    def is_supplier(self) -> bool:
        return self in _SUPPLIER_KINDS


_SUPPLIER_KINDS = frozenset(
    {
        DocumentKind.SUPPLIER_INVOICE,
        DocumentKind.SUPPLIER_DELIVERY_NOTE,
        DocumentKind.SUPPLIER_OFFER,
    },
)
_INVOICE_KINDS = frozenset({DocumentKind.INVOICE, DocumentKind.SUPPLIER_INVOICE})
_OFFER_KINDS = frozenset({DocumentKind.QUOTE, DocumentKind.SUPPLIER_OFFER})


class Confidence(StrEnum):
    """Nivel de confianza de un campo (RF-IN-04).

    Niveles y no un número: la confianza que declara un modelo de lenguaje no
    está calibrada, y un 0,73 aparenta una precisión que no tiene. Solo
    ``LOW`` manda el documento a revisión; ``MEDIUM`` se muestra, pero no
    obliga a nada.
    """

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ExtractionOrigin(StrEnum):
    """Quién produjo la extracción: el modelo o el usuario al revisarla (RF-IN-06)."""

    MODEL = "model"
    REVIEW = "review"


@dataclass(frozen=True, slots=True)
class FieldLocation:
    """Dónde está el campo en el PDF, para resaltarlo en la revisión (RF-IN-06).

    Página desde 1 y caja en puntos PDF enteros desde la esquina superior
    izquierda. Enteros, y no ``float``: un punto (1/72 de pulgada) basta para
    resaltar y así la posición se compara y se guarda sin sorpresas.
    """

    page: int
    x0: int
    top: int
    x1: int
    bottom: int

    def __post_init__(self) -> None:
        if self.page < 1:
            raise InvalidExtractionError("Las páginas se numeran desde 1.")
        if not (0 <= self.x0 < self.x1 and 0 <= self.top < self.bottom):
            raise InvalidExtractionError("La caja de un campo tiene que tener área.")


@dataclass(frozen=True, slots=True)
class Extracted[T]:
    """Un campo extraído: su valor, si está, y la confianza en él.

    ``value`` None significa que el documento no lo trae. Con confianza alta es
    «seguro que no está impreso» (el NIF ausente sembrado, ADR-020); con
    confianza baja, «no he sabido leerlo». Un valor ausente no tiene posición.
    """

    value: T | None
    confidence: Confidence
    location: FieldLocation | None = None

    def __post_init__(self) -> None:
        if self.value is None and self.location is not None:
            raise InvalidExtractionError("Un campo sin valor no tiene posición en el PDF.")

    @property
    def is_present(self) -> bool:
        return self.value is not None


@dataclass(frozen=True, slots=True)
class ExtractedParty:
    """Emisor o cliente tal como figuran: nombre, NIF y domicilio.

    En un documento de un proveedor, el emisor es el proveedor y el cliente, el
    profesional: se guarda quién emite y a quién va dirigido, sea quien sea.
    """

    name: Extracted[str]
    tax_id: Extracted[str]
    address: Extracted[str]

    def __repr__(self) -> str:
        return masked_repr(
            self, **{name: _extracted_repr(mask) for name, mask in _PARTY_VALUE_MASKS.items()}
        )

    def __post_init__(self) -> None:
        _check_text(self.name)
        _check_text(self.address)
        tax_id = self.tax_id.value
        if tax_id is not None and not is_printed_tax_id(tax_id):
            # Normalizar (``normalize_printed_tax_id``) es de quien construye la
            # extracción; el dominio solo exige que llegue normalizado para
            # comparar NIF.
            msg = "El NIF impreso llega en mayúsculas, sin espacios ni separadores."
            raise InvalidExtractionError(msg)


@dataclass(frozen=True, slots=True)
class ExtractedLine:
    """Línea impresa: concepto, cantidad, unidad, precio, descuento, importe y tipo de IVA.

    Todo puede faltar: una partida alzada trae importe sin precio, y una línea
    sin tipo propio toma el de la factura si solo hay uno. ``amount`` es la
    base de la línea tal como se imprime.

    ``item_reference`` es la referencia del artículo, solo en documentos de un
    proveedor (RF-IN-03). None (el campo, no su valor) es que nadie la ha
    leído, como ``Extraction.subject``: las extracciones anteriores no la traen.
    """

    concept: Extracted[str]
    quantity: Extracted[Quantity]
    unit: Extracted[str]
    unit_price: Extracted[UnitPrice]
    discount: Extracted[Percentage]
    amount: Extracted[Money]
    vat_rate: Extracted[Percentage]
    item_reference: Extracted[str] | None = None

    def __post_init__(self) -> None:
        _check_text(self.concept)
        _check_text(self.unit)
        if self.item_reference is not None:
            _check_text(self.item_reference)


@dataclass(frozen=True, slots=True)
class ExtractedVatRow:
    """Una fila del desglose de IVA: tipo, base y cuota impresos.

    Con inversión del sujeto pasivo el tipo suele faltar. Una factura con un
    solo tipo tiene una fila; la base y la cuota del documento son la suma de
    las filas, así que no se guardan aparte y no pueden contradecirse con ellas.
    """

    rate: Extracted[Percentage]
    base: Extracted[Money]
    amount: Extracted[Money]


@dataclass(frozen=True, slots=True)
class ExtractionField:
    """Un campo de la extracción con su ruta estable y su nombre legible.

    La ruta (``customer.tax_id``, ``lines[2].amount``) es la clave de
    ``extraction_fields`` y la que usa la pantalla de revisión para resaltar.
    """

    path: str
    label: str
    extracted: Extracted[object]

    def __repr__(self) -> str:
        # Los datos de una parte se ocultan igual que en ``ExtractedParty``, y
        # el asunto como en ``Extraction``; el resto (importes, fechas,
        # conceptos) no son datos personales.
        party, _, leaf = self.path.partition(".")
        if self.path == SUBJECT_PATH:
            mask: Callable[[str], str] | None = _SUBJECT_MASK
        else:
            mask = _PARTY_VALUE_MASKS.get(leaf) if party in _PARTY_PATHS else None
        if mask is None:
            return masked_repr(self)
        return masked_repr(self, extracted=_extracted_repr(mask))


@dataclass(frozen=True, slots=True, kw_only=True)
class Extraction:
    """Campos de RF-IN-03 de un documento propio o de un proveedor, con su confianza.

    Las retenciones van como tipo e importe impresos. ``total`` es el **total
    impreso**: base + cuota − retención de IRPF; la garantía no lo cambia y
    ``amount_due`` es el total menos la garantía (ADR-020, decisión 4).

    ``subject`` es el asunto del trabajo. None (el campo, no su valor) es que
    nadie lo ha leído: las extracciones guardadas antes de existir el asunto y
    las de un extractor que aún no lo pide. No es lo mismo que un asunto
    ausente con confianza alta («seguro que no está impreso»), y por eso no se
    rellena con una confianza que nadie ha dado. Corregir la extracción
    siempre lo fija, porque el usuario ya lo ha visto.
    """

    id: ExtractionId
    origin: ExtractionOrigin
    created_at: datetime
    kind: DocumentKind
    issuer: ExtractedParty
    customer: ExtractedParty
    number: Extracted[str]
    issue_date: Extracted[date]
    valid_until: Extracted[date]
    due_date: Extracted[date]
    lines: tuple[ExtractedLine, ...]
    vat_breakdown: tuple[ExtractedVatRow, ...]
    reverse_charge: Extracted[bool]
    withholding_rate: Extracted[Percentage]
    withholding_amount: Extracted[Money]
    guarantee_rate: Extracted[Percentage]
    guarantee_amount: Extracted[Money]
    total: Extracted[Money]
    amount_due: Extracted[Money]
    subject: Extracted[str] | None = None

    def __repr__(self) -> str:
        # El asunto puede llevar el domicilio de la obra o el nombre del
        # cliente («Reforma del local de Ruiz en la calle Mayor»): se oculta
        # como un domicilio. Las partes ya se ocultan en su propio repr.
        return masked_repr(self, subject=_extracted_repr(_SUBJECT_MASK))

    def __post_init__(self) -> None:
        if self.created_at.tzinfo is None:
            raise InvalidExtractionError("La fecha de la extracción debe llevar zona horaria.")
        if self.kind is DocumentKind.OTHER:
            # Un «otro» se descarta (RF-IN-02): no tiene campos que extraer.
            raise InvalidExtractionError("Un documento de clase «otro» no se extrae.")
        if self.kind in _INVOICE_KINDS and self.valid_until.is_present:
            raise InvalidExtractionError("Una factura no tiene plazo de validez.")
        if self.kind in _OFFER_KINDS and self.due_date.is_present:
            raise InvalidExtractionError("Un presupuesto no tiene vencimiento de cobro.")
        if not self.kind.is_supplier:
            self._check_own_lines()
        _check_text(self.number)
        _check_subject(self.subject)
        if len(self.lines) > MAX_LINES:
            msg = f"Un documento admite como mucho {MAX_LINES} líneas."
            raise InvalidExtractionError(msg)
        if len(self.vat_breakdown) > MAX_VAT_ROWS:
            msg = f"El desglose de IVA admite como mucho {MAX_VAT_ROWS} filas."
            raise InvalidExtractionError(msg)
        rates = [row.rate.value for row in self.vat_breakdown]
        if len(set(rates)) != len(rates):
            # Dos filas al mismo tipo no se distinguen al repartir las líneas
            # por tipo; el adaptador las suma en una.
            raise InvalidExtractionError("El desglose de IVA no repite tipo.")

    def _check_own_lines(self) -> None:
        # El histórico propio guarda el precio en céntimos (ADR-009, ADR-017).
        prices = (line.unit_price.value for line in self.lines)
        if any(price is not None and not price.is_whole_cents for price in prices):
            msg = "En un documento tuyo, el precio unitario tiene como mucho dos decimales."
            raise InvalidExtractionError(msg)
        if any(line.item_reference is not None for line in self.lines):
            msg = "Solo un documento de un proveedor lleva referencias de artículo."
            raise InvalidExtractionError(msg)

    @property
    def is_corrected(self) -> bool:
        return self.origin is ExtractionOrigin.REVIEW

    def fields(self) -> tuple[ExtractionField, ...]:
        """Todos los campos, en el orden de la pantalla de revisión, con su ruta y su nombre."""
        return tuple(self._iter_fields())

    def _iter_fields(self) -> Iterator[ExtractionField]:
        supplier = self.kind.is_supplier
        for prefix, who, party in (
            ("issuer", "del proveedor" if supplier else "del emisor", self.issuer),
            ("customer", "del destinatario" if supplier else "del cliente", self.customer),
        ):
            yield ExtractionField(f"{prefix}.name", f"el nombre {who}", party.name)
            yield ExtractionField(f"{prefix}.tax_id", f"el NIF {who}", party.tax_id)
            yield ExtractionField(f"{prefix}.address", f"el domicilio {who}", party.address)
        yield ExtractionField("number", "el número", self.number)
        yield ExtractionField("issue_date", "la fecha", self.issue_date)
        yield ExtractionField("valid_until", "la validez", self.valid_until)
        yield ExtractionField("due_date", "el vencimiento", self.due_date)
        if self.subject is not None:
            # Sin leer no hay campo: ni valor ni confianza que enseñar o guardar.
            yield ExtractionField(SUBJECT_PATH, "el asunto", self.subject)
        for index, line in enumerate(self.lines):
            yield from _line_fields(index, line)
        single_row = len(self.vat_breakdown) == 1
        for index, row in enumerate(self.vat_breakdown):
            yield from _vat_row_fields(index, row, single_row=single_row)
        yield ExtractionField(
            "reverse_charge", "la inversión del sujeto pasivo", self.reverse_charge
        )
        yield ExtractionField("withholding_rate", "el tipo de retención", self.withholding_rate)
        yield ExtractionField("withholding_amount", "la retención", self.withholding_amount)
        yield ExtractionField("guarantee_rate", "el tipo de la garantía", self.guarantee_rate)
        yield ExtractionField("guarantee_amount", "la garantía", self.guarantee_amount)
        yield ExtractionField("total", "el total", self.total)
        yield ExtractionField("amount_due", "el líquido a percibir", self.amount_due)


def line_label(index: int) -> str:
    """Las líneas se nombran desde 1 ante el usuario, aunque la ruta cuente desde 0."""
    return f"la línea {index + 1}"


def vat_row_label(index: int) -> str:
    return f"la fila {index + 1} del desglose de IVA"


# Cómo sale en el repr cada dato de una parte (``domain.redaction``). Lo
# impreso no es un ``TaxId`` ni otro objeto de valor que se oculte solo.
_PARTY_VALUE_MASKS: Final[Mapping[str, Callable[[str], str]]] = {
    "name": name_repr,
    "tax_id": tax_id_repr,
    "address": name_repr,
}
# Prefijos de ruta de las partes en ``Extraction.fields``.
_PARTY_PATHS: Final = frozenset({"issuer", "customer"})
# El asunto, como un domicilio: solo la inicial.
_SUBJECT_MASK: Final[Callable[[str], str]] = name_repr


def _extracted_repr(mask: Callable[[str], str]) -> Callable[[Extracted[Any]], str]:
    """Máscara de un campo extraído: oculta el valor y deja la confianza y la posición."""
    return lambda extracted: masked_repr(extracted, value=mask)


def _line_fields(index: int, line: ExtractedLine) -> Iterator[ExtractionField]:
    path, of = f"lines[{index}]", f"de {line_label(index)}"
    yield ExtractionField(f"{path}.concept", f"el concepto {of}", line.concept)
    if line.item_reference is not None:
        yield ExtractionField(f"{path}.item_reference", f"la referencia {of}", line.item_reference)
    yield ExtractionField(f"{path}.quantity", f"la cantidad {of}", line.quantity)
    yield ExtractionField(f"{path}.unit", f"la unidad {of}", line.unit)
    yield ExtractionField(f"{path}.unit_price", f"el precio {of}", line.unit_price)
    yield ExtractionField(f"{path}.discount", f"el descuento {of}", line.discount)
    yield ExtractionField(f"{path}.amount", f"el importe {of}", line.amount)
    yield ExtractionField(f"{path}.vat_rate", f"el tipo de IVA {of}", line.vat_rate)


def _vat_row_fields(
    index: int, row: ExtractedVatRow, *, single_row: bool
) -> Iterator[ExtractionField]:
    path = f"vat_breakdown[{index}]"
    of = "" if single_row else f" de {vat_row_label(index)}"
    yield ExtractionField(f"{path}.rate", f"el tipo de IVA{of}", row.rate)
    yield ExtractionField(f"{path}.base", f"la base{of}", row.base)
    yield ExtractionField(f"{path}.amount", f"la cuota de IVA{of}", row.amount)


def _check_text(field: Extracted[str]) -> None:
    if field.value is not None and not is_printed_text(field.value):
        msg = (
            "Un texto extraído no puede estar vacío ni tener espacios en los bordes, "
            f"y admite {MAX_TEXT_LENGTH} caracteres."
        )
        raise InvalidExtractionError(msg)


def _check_subject(field: Extracted[str] | None) -> None:
    if field is not None and field.value is not None and not is_subject_text(field.value):
        msg = (
            "El asunto va con los espacios normalizados, sin caracteres de control, "
            f"y admite {MAX_SUBJECT_LENGTH} caracteres."
        )
        raise InvalidExtractionError(msg)
