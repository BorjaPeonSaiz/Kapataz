"""Esquemas de la salida estructurada de la clasificación y la extracción (RF-IN-02 a RF-IN-04).

Se envían como ``output_config.format`` (JSON Schema) y la respuesta se valida
con ellos. Reglas, por los límites de la salida estructurada de la API
(documentación del 24/11/2026: como mucho 24 parámetros opcionales y 16 con
tipos unión en toda la petición):

- **Todo es obligatorio y nada es unión:** un dato que el documento no trae
  es la cadena vacía, no ``null``. Cero opcionales y cero uniones.
- **Los importes son cadenas decimales** («1234.56»), nunca números: el modelo
  copia lo impreso y nunca calcula (RN-02); el ``Decimal`` lo construye el
  código. Los patrones solo usan clases de caracteres, grupos, ``?`` y ``+``.
- **Nombres en español,** como las herramientas del agente: el prompt y el
  documento lo están. En Python, los atributos van en inglés (alias).

Los valores pasan otra vez por ``mapping`` antes de llegar al dominio: el
esquema acota la forma, no la verdad.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.source_document import OtherDocumentKind

AMOUNT_PATTERN = r"^(-?[0-9]+[.][0-9][0-9])?$"
# El precio unitario de un proveedor puede llevar hasta cuatro decimales (R9b-04).
PRICE_PATTERN = r"^(-?[0-9]+[.][0-9][0-9][0-9]?[0-9]?)?$"
PERCENT_PATTERN = r"^([0-9]+([.][0-9]+)?)?$"
QUANTITY_PATTERN = r"^([0-9]+([.][0-9]+)?)?$"
DATE_PATTERN = r"^([0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9])?$"

type ConfidenceLabel = Literal["alta", "media", "baja"]
# «si», «no» o vacío si el documento no lo dice.
type YesNo = Literal["si", "no", ""]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class _Field(_Strict):
    confidence: ConfidenceLabel = Field(alias="confianza")

    @field_validator("confidence", mode="before")
    @classmethod
    def _lowercase(cls, value: object) -> object:
        # La salida estructurada no garantiza las mayúsculas de un enum.
        return value.casefold() if isinstance(value, str) else value


class TextField(_Field):
    value: str = Field(alias="valor")


class AmountField(_Field):
    value: Annotated[str, StringConstraints(pattern=AMOUNT_PATTERN)] = Field(alias="valor")


class PriceField(_Field):
    value: Annotated[str, StringConstraints(pattern=PRICE_PATTERN)] = Field(alias="valor")


class PercentField(_Field):
    value: Annotated[str, StringConstraints(pattern=PERCENT_PATTERN)] = Field(alias="valor")


class QuantityField(_Field):
    value: Annotated[str, StringConstraints(pattern=QUANTITY_PATTERN)] = Field(alias="valor")


class DateField(_Field):
    value: Annotated[str, StringConstraints(pattern=DATE_PATTERN)] = Field(alias="valor")


class YesNoField(_Field):
    value: YesNo = Field(alias="valor")


class PartyOutput(_Strict):
    name: TextField = Field(alias="nombre")
    tax_id: TextField = Field(alias="nif")
    address: TextField = Field(alias="domicilio")


class LineOutput(_Strict):
    concept: TextField = Field(alias="concepto")
    item_reference: TextField = Field(alias="referencia")
    quantity: QuantityField = Field(alias="cantidad")
    unit: TextField = Field(alias="unidad")
    unit_price: PriceField = Field(alias="precio_unitario")
    discount: PercentField = Field(alias="descuento")
    amount: AmountField = Field(alias="importe")
    vat_rate: PercentField = Field(alias="tipo_iva")


class VatRowOutput(_Strict):
    rate: PercentField = Field(alias="tipo")
    base: AmountField = Field(alias="base")
    amount: AmountField = Field(alias="cuota")


class ShareOutput(_Strict):
    """Una retención (IRPF o garantía): tipo e importe impresos."""

    rate: PercentField = Field(alias="tipo")
    amount: AmountField = Field(alias="importe")


class ExtractionOutput(_Strict):
    """Lo impreso en un documento propio o de un proveedor (RF-IN-03), campo a campo."""

    issuer: PartyOutput = Field(alias="emisor")
    customer: PartyOutput = Field(alias="cliente")
    number: TextField = Field(alias="numero")
    issue_date: DateField = Field(alias="fecha")
    valid_until: DateField = Field(alias="valido_hasta")
    due_date: DateField = Field(alias="vencimiento")
    # El asunto del trabajo (decisión 1 del Bloque 5). Obligatorio como todo lo
    # demás: si no está impreso, la cadena vacía.
    subject: TextField = Field(alias="asunto")
    lines: list[LineOutput] = Field(alias="lineas")
    vat_breakdown: list[VatRowOutput] = Field(alias="desglose_iva")
    reverse_charge: YesNoField = Field(alias="inversion_sujeto_pasivo")
    withholding: ShareOutput = Field(alias="retencion_irpf")
    guarantee: ShareOutput = Field(alias="retencion_garantia")
    total: AmountField = Field(alias="total")
    amount_due: AmountField = Field(alias="liquido_a_percibir")
    instruction_pages: list[int] = Field(alias="paginas_con_instrucciones")


type DocumentClassLabel = Literal[
    "factura",
    "presupuesto",
    "factura_proveedor",
    "albaran_proveedor",
    "oferta_proveedor",
    "otro",
]
# Las clases de «otro» son las del dominio, más «no_aplica» para las demás.
type OtherKindLabel = Literal[
    "carta_comunidad",
    "hoja_de_pedido",
    "parte_de_trabajo",
    "desconocido",
    "no_aplica",
]
NOT_APPLICABLE = "no_aplica"


class ClassificationOutput(_Strict):
    """Clase del documento (RF-IN-02) y páginas con instrucciones dirigidas al sistema."""

    document_class: DocumentClassLabel = Field(alias="clase")
    other_kind: OtherKindLabel = Field(alias="tipo_de_otro")
    instruction_pages: list[int] = Field(alias="paginas_con_instrucciones")

    @field_validator("document_class", "other_kind", mode="before")
    @classmethod
    def _lowercase(cls, value: object) -> object:
        return value.casefold() if isinstance(value, str) else value


# Las etiquetas del esquema coinciden con el dominio; si el dominio añade una
# clase, esta comprobación falla al importar en vez de descartarla en silencio.
if {kind.value for kind in DocumentKind} != set(
    DocumentClassLabel.__value__.__args__
):  # pragma: no cover
    msg = "Las clases del esquema no coinciden con DocumentKind."
    raise RuntimeError(msg)
_OTHER_LABELS = set(OtherKindLabel.__value__.__args__) - {NOT_APPLICABLE}
if {kind.value for kind in OtherDocumentKind} != _OTHER_LABELS:  # pragma: no cover
    msg = "Las clases de «otro» del esquema no coinciden con OtherDocumentKind."
    raise RuntimeError(msg)


# ------------------------------------------------------------ JSON Schema para la API


def output_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON Schema del modelo con los alias en español y sin referencias.

    Las definiciones se copian en su sitio para no depender de cómo trate la
    API los ``$ref`` internos, y se quitan los ``title``, que solo gastan tokens.
    """
    schema = model.model_json_schema(by_alias=True, mode="validation")
    definitions = schema.pop("$defs", {})
    inlined: dict[str, Any] = _inline(schema, definitions)
    return inlined


def _inline(node: object, definitions: dict[str, Any]) -> Any:  # noqa: ANN401 - JSON
    if isinstance(node, dict):
        reference = node.get("$ref")
        if isinstance(reference, str):
            name = reference.rsplit("/", 1)[-1]
            return _inline(definitions[name], definitions)
        return {key: _inline(value, definitions) for key, value in node.items() if key != "title"}
    if isinstance(node, list):
        return [_inline(item, definitions) for item in node]
    return node
