"""Esquemas de los parámetros de cada herramienta y lo que ve el modelo (ADR-006, ADR-019).

El catálogo (nombre y si lee o escribe) es del dominio (``domain/assistant``).
Aquí está lo que depende de Pydantic:

- **El esquema de cada herramienta**, que valida en el servidor lo que manda
  el modelo antes de ejecutar nada. El adaptador envía las herramientas con
  ``strict: true``, así que la API ya garantiza la forma; los límites que el
  modo estricto no admite (longitudes, mínimos y máximos) solo los comprueba
  Pydantic, y un valor fuera de ellos vuelve al modelo como error.
- **La definición para el modelo** (``tool_definitions``): nombre, descripción
  y esquema JSON limpio. Es igual para todas las cuentas y forma, con el
  prompt de sistema, el prefijo del prompt caching (ADR-028): **nunca lleva
  datos de una cuenta**.
- **Qué seudónimos se restituyen en cada campo** (P-06): un campo de nombre
  solo restituye nombres; un concepto, ninguno.
- **Qué campos son referencias** (``c1``, ``d3``) y de qué clase.

Las fechas las resuelve el modelo con la fecha de hoy, que va en el mensaje
del usuario (no en el prompt de sistema, para no romper la caché).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kapataz.application.agent.references import RefKind
from kapataz.application.ports.llm import ToolDefinition
from kapataz.application.ports.pseudonymizer import AliasKind
from kapataz.domain.aeat_limits import MAX_PARTY_NAME_LENGTH
from kapataz.domain.assistant.policy import AgentRoute, offered_tools
from kapataz.domain.assistant.tools import ToolName
from kapataz.domain.catalog.model import MAX_UNIT_LENGTH
from kapataz.domain.documents.extraction import MAX_SUBJECT_LENGTH

# Lo que admite cada referencia, como lo escribe el modelo.
CUSTOMER_REF: Final = r"^c[1-9][0-9]{0,3}$"
SUPPLIER_REF: Final = r"^v[1-9][0-9]{0,3}$"
QUOTE_REF: Final = r"^[dp][1-9][0-9]{0,3}$"
APP_QUOTE_REF: Final = r"^p[1-9][0-9]{0,3}$"
INVOICE_REF: Final = r"^f[1-9][0-9]{0,3}$"
# Un importe como lo escribe el usuario, sin separador de miles: «480», «1250,50».
AMOUNT_PATTERN: Final = r"^[0-9]{1,7}(?:[.,][0-9]{1,2})?$"
MAX_LIST_LIMIT: Final = 50
MAX_RANKING_LIMIT: Final = 20
# Líneas de una propuesta: más no se revisan en una tarjeta, y así el contenido
# firmado cabe siempre en su tope (``MAX_PAYLOAD_LENGTH``).
MAX_PROPOSED_LINES: Final = 30

NAME_KINDS: Final = frozenset(
    {
        AliasKind.PROFESSIONAL,
        AliasKind.CUSTOMER,
        AliasKind.SUPPLIER,
        AliasKind.PERSON,
        AliasKind.ORGANIZATION,
    }
)
PLACE_KINDS: Final = frozenset({AliasKind.LOCATION, AliasKind.ADDRESS})


class ToolArguments(BaseModel):
    """Base de los parámetros: cerrados, inmutables y sin espacios sobrantes."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class _Period(ToolArguments):
    @model_validator(mode="after")
    def _ordered(self) -> Self:
        start: date | None = getattr(self, "desde", None)
        end: date | None = getattr(self, "hasta", None)
        if start is not None and end is not None and start > end:
            msg = "«desde» no puede ser posterior a «hasta»."
            raise ValueError(msg)
        return self


class SearchCustomersArgs(ToolArguments):
    texto: str = Field(
        min_length=1,
        max_length=120,
        description=(
            "Nombre del cliente, o parte de él, tal como lo dice el autónomo. Si el nombre "
            "te llega como etiqueta ([CLIENTE_1], [PERSONA_2]…), escribe la etiqueta tal cual."
        ),
    )


class TotalInvoicedArgs(_Period):
    cliente_id: str | None = Field(
        default=None,
        pattern=CUSTOMER_REF,
        description="Referencia de un cliente (c1, c2…) devuelta por otra herramienta. "
        "Sin ella, el total de todos los clientes.",
    )
    desde: date = Field(description="Primer día del periodo, incluido.")
    hasta: date = Field(description="Último día del periodo, incluido.")
    agrupar_por: Literal["mes", "trimestre", "anio", "cliente"] | None = Field(
        default=None, description="Desglose opcional del total."
    )


class CustomerRankingArgs(_Period):
    desde: date = Field(description="Primer día del periodo, incluido.")
    hasta: date = Field(description="Último día del periodo, incluido.")
    limite: int = Field(
        default=5, ge=1, le=MAX_RANKING_LIMIT, description="Cuántos clientes, de 1 a 20."
    )


class UsualPriceArgs(ToolArguments):
    concepto: str = Field(
        min_length=2,
        max_length=120,
        description="El trabajo o material, con palabras de oficio (p. ej. «punto de luz»).",
    )


class ListInvoicesArgs(_Period):
    cliente_id: str | None = Field(
        default=None, pattern=CUSTOMER_REF, description="Referencia de un cliente (c1, c2…)."
    )
    desde: date | None = Field(default=None, description="Emitidas desde este día, incluido.")
    hasta: date | None = Field(default=None, description="Emitidas hasta este día, incluido.")
    origen: Literal["emitidas", "historico"] | None = Field(
        default=None,
        description="Solo las emitidas con la app o solo las importadas. Sin él, las dos.",
    )
    limite: int = Field(default=20, ge=1, le=MAX_LIST_LIMIT, description="Cuántas, de 1 a 50.")


class ListQuotesArgs(_Period):
    cliente_id: str | None = Field(
        default=None, pattern=CUSTOMER_REF, description="Referencia de un cliente (c1, c2…)."
    )
    desde: date | None = Field(default=None, description="Desde este día, incluido.")
    hasta: date | None = Field(default=None, description="Hasta este día, incluido.")
    estado: Literal["pendientes_de_respuesta", "aceptados", "rechazados", "borradores"] | None = (
        Field(default=None, description="Solo los presupuestos de la app en ese estado.")
    )
    limite: int = Field(default=20, ge=1, le=MAX_LIST_LIMIT, description="Cuántos, de 1 a 50.")


class OutstandingPaymentsArgs(ToolArguments):
    cliente_id: str | None = Field(
        default=None, pattern=CUSTOMER_REF, description="Referencia de un cliente (c1, c2…)."
    )
    solo_vencidas: bool = Field(
        default=False, description="Solo las que ya han pasado su fecha de vencimiento."
    )


class SimilarWorkArgs(ToolArguments):
    descripcion: str = Field(
        min_length=3,
        max_length=300,
        description=(
            "El trabajo que se busca, reformulado con palabras de oficio "
            "(p. ej. «reforma integral de baño con plato de ducha»)."
        ),
    )


class ProposedLineArgs(ToolArguments):
    concepto: str = Field(
        min_length=2,
        max_length=300,
        description="El trabajo o material, con palabras de oficio (p. ej. «punto de luz»).",
    )
    cantidad: str = Field(
        pattern=r"^[0-9]{1,6}(?:[.,][0-9]{1,3})?$",
        description="Cuántas unidades, en cifras: «3», «12,5».",
    )
    unidad: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_UNIT_LENGTH,
        description="ud, m, m², m³, kg, l, h, día o partida. Sin ella si no está claro.",
    )


class ProposeQuoteArgs(ToolArguments):
    cliente_id: str | None = Field(
        default=None,
        pattern=CUSTOMER_REF,
        description="Referencia del cliente (c1, c2…) que devolvió buscar_clientes.",
    )
    cliente_nuevo: str | None = Field(
        default=None,
        min_length=2,
        max_length=MAX_PARTY_NAME_LENGTH,
        description=(
            "Nombre del cliente, solo si buscar_clientes no ha encontrado ninguno. En lugar "
            "de cliente_id, nunca los dos. Si te llega como etiqueta, escribe la etiqueta."
        ),
    )
    asunto: str | None = Field(
        default=None,
        min_length=2,
        max_length=MAX_SUBJECT_LENGTH,
        description="De qué es el presupuesto, en una línea (p. ej. «Reforma del baño»).",
    )
    lineas: tuple[ProposedLineArgs, ...] = Field(
        min_length=1,
        max_length=MAX_PROPOSED_LINES,
        description="Los trabajos y materiales que ha dicho el autónomo, sin precios.",
    )
    presupuesto_parecido: str | None = Field(
        default=None,
        pattern=QUOTE_REF,
        description=(
            "Referencia de un presupuesto (p1, d2…), solo si el autónomo pide usar los precios "
            "de ese presupuesto. Escribe entonces los conceptos igual que en él."
        ),
    )

    @model_validator(mode="after")
    def _one_customer(self) -> Self:
        if (self.cliente_id is None) == (self.cliente_nuevo is None):
            msg = "Indica «cliente_id» o «cliente_nuevo», uno de los dos."
            raise ValueError(msg)
        return self


InvoicePhaseValue = Literal["completa", "anticipo", "certificacion", "final"]


class ProposeInvoiceArgs(ToolArguments):
    cliente_id: str | None = Field(
        default=None,
        pattern=CUSTOMER_REF,
        description="Solo en una factura suelta (sin presupuesto): referencia del cliente (c1…).",
    )
    presupuesto_id: str | None = Field(
        default=None,
        pattern=APP_QUOTE_REF,
        description="Referencia del presupuesto de la app (p1…) que se factura. Sin él, suelta.",
    )
    fase: InvoicePhaseValue | None = Field(
        default=None,
        description=(
            "Con presupuesto, qué se factura: completa (todo de una vez), anticipo, "
            "certificacion (lo hecho hasta ahora) o final."
        ),
    )
    importe_anticipo: str | None = Field(
        default=None,
        pattern=AMOUNT_PATTERN,
        description=(
            "Solo en un anticipo: lo cobrado, IVA incluido, tal como lo ha escrito el autónomo "
            "(«500», «1250,50»). Si no lo ha dicho, pregúntaselo: no lo calcules."
        ),
    )
    descripcion: str | None = Field(
        default=None,
        min_length=2,
        max_length=MAX_SUBJECT_LENGTH,
        description="Solo en una factura suelta: de qué es, en una línea.",
    )
    lineas: tuple[ProposedLineArgs, ...] = Field(
        default=(),
        max_length=MAX_PROPOSED_LINES,
        description=(
            "En una factura suelta, los trabajos con su cantidad, sin precios. En una "
            "certificación, lo hecho ahora de cada línea del presupuesto, con el concepto como "
            "se llama en el presupuesto. En las demás, ninguna."
        ),
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.cliente_id is None) == (self.presupuesto_id is None):
            msg = "Indica «presupuesto_id» o, en una factura suelta, «cliente_id»."
            raise ValueError(msg)
        if (self.presupuesto_id is None) != (self.fase is None):
            msg = "Con «presupuesto_id» va la «fase», y sin él no."
            raise ValueError(msg)
        if (self.fase == "anticipo") != (self.importe_anticipo is not None):
            msg = "El anticipo lleva «importe_anticipo», y solo él."
            raise ValueError(msg)
        if (self.presupuesto_id is None or self.fase == "certificacion") != bool(self.lineas):
            msg = "Llevan «lineas» la factura suelta y la certificación, y solo ellas."
            raise ValueError(msg)
        if self.descripcion is not None and self.presupuesto_id is not None:
            msg = "La «descripcion» es de una factura suelta."
            raise ValueError(msg)
        return self


CorrectionCauseValue = Literal["no_correspondia", "datos", "cantidad_o_precio", "trabajo_cambiado"]


class CorrectionLineArgs(ToolArguments):
    concepto: str = Field(
        min_length=2,
        max_length=300,
        description="La línea de la factura, con el concepto como se llama en ella.",
    )
    cantidad: str | None = Field(
        default=None,
        pattern=r"^[0-9]{1,6}(?:[.,][0-9]{1,3})?$",
        description="La cantidad que tenía que ser; 0 si ese trabajo no se hizo. Sin ella, igual.",
    )
    precio: str | None = Field(
        default=None,
        pattern=AMOUNT_PATTERN,
        description=(
            "El precio por unidad que tenía que ser, sin IVA, tal como lo ha escrito el "
            "autónomo. Sin él, el de la factura."
        ),
    )

    @model_validator(mode="after")
    def _something(self) -> Self:
        if self.cantidad is None and self.precio is None:
            msg = "Indica la «cantidad» o el «precio» correctos de la línea."
            raise ValueError(msg)
        return self


class ProposeCorrectionArgs(ToolArguments):
    factura_id: str = Field(
        pattern=INVOICE_REF, description="Referencia de la factura emitida (f1…) que se corrige."
    )
    motivo: CorrectionCauseValue = Field(
        description=(
            "no_correspondia (no tenía que existir o era de otro cliente), datos (cliente, NIF o "
            "domicilio: se toman los que tiene hoy el cliente), cantidad_o_precio (una cantidad "
            "o un precio equivocados) o trabajo_cambiado (descuento, devolución de material o "
            "trabajo que no se hizo)."
        )
    )
    lineas: tuple[CorrectionLineArgs, ...] = Field(
        default=(),
        max_length=MAX_PROPOSED_LINES,
        description=(
            "Con cantidad_o_precio y trabajo_cambiado, solo las líneas que cambian. Con los "
            "demás motivos, ninguna."
        ),
    )
    importe_cobrado: str | None = Field(
        default=None,
        pattern=AMOUNT_PATTERN,
        description=(
            "Solo si la factura es un anticipo y el motivo es de importes: lo cobrado de verdad, "
            "IVA incluido, tal como lo ha escrito el autónomo. Entonces, sin «lineas»."
        ),
    )


PaymentMethodValue = Literal[
    "transferencia", "tarjeta", "efectivo", "bizum", "cheque", "ingreso_en_cuenta"
]


class ProposePaymentArgs(ToolArguments):
    factura_id: str = Field(
        pattern=INVOICE_REF, description="Referencia de la factura emitida (f1…) que se cobra."
    )
    importe: str | None = Field(
        default=None,
        pattern=AMOUNT_PATTERN,
        description=(
            "Lo cobrado, tal como lo ha escrito el autónomo («480», «1250,50»). Sin él, lo que "
            "queda por cobrar ahora, calculado por la aplicación. Nunca lo calcules tú."
        ),
    )
    fecha: date | None = Field(
        default=None, description="Día del cobro, si no es hoy. Nunca una fecha futura."
    )
    forma: PaymentMethodValue = Field(
        description="Cómo se cobró. Si el autónomo no lo ha dicho, pregúntaselo."
    )


class SearchSuppliersArgs(ToolArguments):
    texto: str = Field(
        min_length=1,
        max_length=120,
        description=(
            "Nombre del proveedor, o parte de él, tal como lo dice el autónomo. Si el nombre "
            "te llega como etiqueta ([PROVEEDOR_1], [ORGANIZACION_2]…), escribe la etiqueta "
            "tal cual."
        ),
    )


class TotalPurchasedArgs(_Period):
    proveedor_id: str | None = Field(
        default=None,
        pattern=SUPPLIER_REF,
        description="Referencia de un proveedor (v1, v2…) devuelta por otra herramienta. "
        "Sin ella, el total de todos los proveedores.",
    )
    desde: date = Field(description="Primer día del periodo, incluido.")
    hasta: date = Field(description="Último día del periodo, incluido.")
    agrupar_por: Literal["mes", "trimestre", "anio", "proveedor"] | None = Field(
        default=None, description="Desglose opcional del total."
    )


class CostPriceArgs(ToolArguments):
    concepto: str = Field(
        min_length=2,
        max_length=120,
        description=(
            "El material, con palabras de oficio (p. ej. «cable 2,5 mm»), o la referencia del "
            "artículo del proveedor, sola."
        ),
    )
    proveedor_id: str | None = Field(
        default=None, pattern=SUPPLIER_REF, description="Referencia de un proveedor (v1, v2…)."
    )


@dataclass(frozen=True, slots=True)
class ToolSchema:
    """Lo que necesita el orquestador de una herramienta, además de su ``ToolSpec``."""

    arguments: type[ToolArguments]
    description: str
    # Campo → tipos de seudónimo que se restituyen en él (P-06). Los demás, ninguno.
    # El de una lista de objetos, con su ruta: «lineas.concepto».
    restore: Mapping[str, frozenset[AliasKind]] = MappingProxyType({})
    # Campo → clases de referencia que admite.
    references: Mapping[str, frozenset[RefKind]] = MappingProxyType({})


_CUSTOMER_KINDS: Final = frozenset({RefKind.CUSTOMER})
_CUSTOMER = MappingProxyType({"cliente_id": _CUSTOMER_KINDS})
_SUPPLIER = MappingProxyType({"proveedor_id": frozenset({RefKind.SUPPLIER})})

TOOL_SCHEMAS: Final[Mapping[ToolName, ToolSchema]] = MappingProxyType(
    {
        ToolName.SEARCH_CUSTOMERS: ToolSchema(
            SearchCustomersArgs,
            "Busca clientes por su nombre. Devuelve su referencia (c1, c2…), que es lo que "
            "piden las demás herramientas. Úsala antes de cualquier consulta de un cliente "
            "concreto. Si salen varios parecidos, pregunta al autónomo cuál es.",
            restore=MappingProxyType({"texto": NAME_KINDS}),
        ),
        ToolName.TOTAL_INVOICED: ToolSchema(
            TotalInvoicedArgs,
            "Total facturado en un periodo (base imponible, IVA y total), sumando las "
            "facturas emitidas con la app y las importadas aprobadas; las rectificativas "
            "restan. Opcionalmente de un cliente y con desglose.",
            references=_CUSTOMER,
        ),
        ToolName.CUSTOMER_RANKING: ToolSchema(
            CustomerRankingArgs,
            "Los clientes que más han facturado en un periodo, de mayor a menor.",
        ),
        ToolName.USUAL_PRICE: ToolSchema(
            UsualPriceArgs,
            "Precio habitual de un trabajo o material en lo facturado: mediana, mínimo, "
            "máximo y número de veces, con los documentos de los que sale.",
        ),
        ToolName.LIST_INVOICES: ToolSchema(
            ListInvoicesArgs,
            "Lista facturas emitidas e importadas, de la más reciente a la más antigua, con "
            "filtros opcionales.",
            references=_CUSTOMER,
        ),
        ToolName.LIST_QUOTES: ToolSchema(
            ListQuotesArgs,
            "Lista presupuestos de la app e importados, del más reciente al más antiguo, con "
            "filtros opcionales.",
            references=_CUSTOMER,
        ),
        ToolName.OUTSTANDING_PAYMENTS: ToolSchema(
            OutstandingPaymentsArgs,
            "Facturas emitidas pendientes de cobro, con lo que falta por cobrar de cada una.",
            references=_CUSTOMER,
        ),
        ToolName.SEARCH_SIMILAR_WORK: ToolSchema(
            SimilarWorkArgs,
            "Busca los trabajos más parecidos a una descripción en el histórico importado y en "
            "los presupuestos y las facturas de la app. "
            "Devuelve hasta 5 documentos con los fragmentos que coinciden. Reformula la "
            "petición del autónomo con palabras de oficio antes de llamarla. Si no hay "
            "ninguno parecido, lo dice.",
            restore=MappingProxyType({"descripcion": NAME_KINDS | PLACE_KINDS}),
        ),
        ToolName.PROPOSE_QUOTE: ToolSchema(
            ProposeQuoteArgs,
            "Prepara un presupuesto en borrador y se lo enseña al autónomo en una tarjeta para "
            "que lo confirme. No guarda nada. Los precios los pone la aplicación: aquí van solo "
            "el cliente y los trabajos con su cantidad. Busca antes al cliente. Una vez por "
            "turno.",
            restore=MappingProxyType(
                {
                    "cliente_nuevo": NAME_KINDS,
                    "asunto": NAME_KINDS | PLACE_KINDS,
                    "lineas.concepto": NAME_KINDS | PLACE_KINDS,
                }
            ),
            references=MappingProxyType(
                {
                    "cliente_id": _CUSTOMER_KINDS,
                    "presupuesto_parecido": frozenset({RefKind.QUOTE, RefKind.DOCUMENT}),
                }
            ),
        ),
        ToolName.PROPOSE_INVOICE: ToolSchema(
            ProposeInvoiceArgs,
            "Prepara el borrador de una factura y se lo enseña al autónomo en una tarjeta para "
            "que lo confirme. No guarda nada, y al confirmarlo tampoco se emite: el autónomo la "
            "revisa y la emite en la pantalla de la factura. De un presupuesto aceptado, por "
            "fases; o suelta, con los trabajos y su cantidad: los precios los pone la "
            "aplicación. Los trabajos adicionales y la garantía se añaden después en el "
            "borrador. Una vez por turno.",
            restore=MappingProxyType(
                {
                    "descripcion": NAME_KINDS | PLACE_KINDS,
                    "lineas.concepto": NAME_KINDS | PLACE_KINDS,
                }
            ),
            references=MappingProxyType(
                {"cliente_id": _CUSTOMER_KINDS, "presupuesto_id": frozenset({RefKind.QUOTE})}
            ),
        ),
        ToolName.PROPOSE_PAYMENT: ToolSchema(
            ProposePaymentArgs,
            "Prepara un cobro de una factura emitida y se lo enseña al autónomo en una tarjeta "
            "para que lo confirme; al confirmarlo queda apuntado. No guarda nada. Para "
            "devolver o anular un cobro, remite a la ficha de la factura. Una vez por turno.",
            references=MappingProxyType({"factura_id": frozenset({RefKind.INVOICE})}),
        ),
        ToolName.PROPOSE_CORRECTIVE_INVOICE: ToolSchema(
            ProposeCorrectionArgs,
            "Prepara el borrador de una factura rectificativa de una factura emitida y se lo "
            "enseña al autónomo en una tarjeta para que lo confirme. No guarda nada, y al "
            "confirmarlo tampoco se emite. Los importes los calcula la aplicación. Para "
            "corregir el IVA, remite al autónomo a «Corregir la factura» en la pantalla de la "
            "factura. Una vez por turno.",
            restore=MappingProxyType({"lineas.concepto": NAME_KINDS | PLACE_KINDS}),
            references=MappingProxyType({"factura_id": frozenset({RefKind.INVOICE})}),
        ),
        ToolName.SEARCH_SUPPLIERS: ToolSchema(
            SearchSuppliersArgs,
            "Busca proveedores (a quienes compra el autónomo) por su nombre. Devuelve su "
            "referencia (v1, v2…), que es lo que piden total_comprado y precio_de_coste. Si "
            "salen varios parecidos, pregunta al autónomo cuál es. Para un cliente, usa "
            "buscar_clientes.",
            restore=MappingProxyType({"texto": NAME_KINDS}),
        ),
        ToolName.TOTAL_PURCHASED: ToolSchema(
            TotalPurchasedArgs,
            "Lo que el autónomo ha comprado o gastado en sus proveedores en un periodo (base "
            "imponible, IVA y total), sumando sus facturas de compra; los abonos restan, y los "
            "albaranes, presupuestos y tarifas no cuentan. Opcionalmente de un proveedor y con "
            "desglose. Para lo que el autónomo ha facturado, usa total_facturado.",
            references=_SUPPLIER,
        ),
        ToolName.COST_PRICE: ToolSchema(
            CostPriceArgs,
            "A cuánto compra el autónomo un material: el último precio de cada proveedor, sin "
            "IVA, con su fecha, si es pagado (factura o albarán) u oferta (presupuesto o "
            "tarifa) y su documento. Es información interna, no para el cliente. Para lo que "
            "él cobra, usa precio_habitual.",
            restore=MappingProxyType({"concepto": NAME_KINDS}),
            references=_SUPPLIER,
        ),
    }
)

# Lo que el modo estricto no admite (docs de structured outputs, 04/12/2026):
# lo comprueba Pydantic en el servidor.
_UNSUPPORTED_KEYWORDS: Final = frozenset(
    {
        "title",
        "default",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minItems",
        "maxItems",
    }
)


def strict_input_schema(arguments: type[ToolArguments]) -> dict[str, Any]:
    """El esquema JSON de los parámetros para ``strict: true``.

    Sin título, sin valores por defecto ni límites numéricos o de longitud, y
    cada opcional ``X | None`` como ``X`` fuera de ``required``: así el modelo
    lo omite en vez de mandar ``null``. Los objetos anidados van en su sitio,
    sin ``$ref``, y cerrados como el de fuera (``ToolArguments``).
    """
    schema = arguments.model_json_schema(mode="validation")
    cleaned: dict[str, Any] = _clean(schema, schema.pop("$defs", {}))
    cleaned["additionalProperties"] = False
    return cleaned


def _clean(node: Any, definitions: Mapping[str, Any]) -> Any:  # noqa: ANN401 - JSON
    if isinstance(node, list):
        return [_clean(item, definitions) for item in node]
    if not isinstance(node, dict):
        return node
    if isinstance(ref := node.get("$ref"), str):
        return _clean(definitions[ref.removeprefix("#/$defs/")], definitions)
    options = node.get("anyOf")
    if isinstance(options, list):
        not_null = [option for option in options if option != {"type": "null"}]
        if len(not_null) == 1 and len(not_null) < len(options):
            merged = {**not_null[0], **{k: v for k, v in node.items() if k != "anyOf"}}
            return _clean(merged, definitions)
    return {
        key: _clean(value, definitions)
        for key, value in node.items()
        if key not in _UNSUPPORTED_KEYWORDS
    }


def tool_definitions(route: AgentRoute) -> tuple[ToolDefinition, ...]:
    """Las herramientas de la ruta tal como las ve el modelo, siempre en el mismo orden."""
    return tuple(
        ToolDefinition(
            name=spec.name.value,
            description=TOOL_SCHEMAS[spec.name].description,
            input_schema=strict_input_schema(TOOL_SCHEMAS[spec.name].arguments),
        )
        for spec in offered_tools(route)
    )
