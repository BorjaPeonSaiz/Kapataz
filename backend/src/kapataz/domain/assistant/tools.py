"""Catálogo de herramientas del agente (§4.6 del plan, ADR-018, ADR-019).

Cada herramienta tiene un nombre, que es el que lee el modelo (en español, por
eso del glosario), y una clase: **lectura** o **escritura**. Las de escritura
nunca ejecutan nada: solo producen una propuesta (``PendingAction``) que
confirma la interfaz (RN-04). La clase la fija este catálogo, no el modelo ni
el esquema de parámetros, para que ninguna herramienta nueva pueda escribir
por descuido.

Cada herramienta declara también qué parámetros se pueden guardar en la traza
(``agent_steps``, RF-CO-07): solo los que no son texto libre, como
identificadores, fechas, importes, números, sí o no y valores de una lista
cerrada. El texto que escribe el usuario o el modelo (un nombre, un concepto,
una descripción, un motivo) puede llevar datos personales y no se guarda nunca
en la traza.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum, StrEnum, auto
from types import MappingProxyType
from typing import Final
from uuid import UUID

# Escalar que admite la traza. Nunca ``float``: un importe con float es un
# error bloqueante, y la traza no lo normaliza en silencio.
type TracedValue = bool | int | str | None

# Las cadenas que admite la traza, y nada más: un UUID, una fecha ISO, un
# importe o cantidad en decimal y un valor de lista cerrada en minúsculas.
# La migración 0017 repite este patrón en un CHECK de ``agent_steps.parameters``
# (defensa en profundidad); la prueba de integración comprueba que coinciden.
TRACEABLE_STRING: Final = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"|-?[0-9]{1,12}(?:[.][0-9]{1,4})?"
    r"|[a-z][a-z0-9_]{0,31}",
    re.ASCII,
)


class ToolKind(StrEnum):
    READ = "lectura"
    WRITE = "escritura"


class ToolName(StrEnum):
    """Herramientas v1 (§4.6). El valor es el nombre que ve el modelo."""

    SEARCH_CUSTOMERS = "buscar_clientes"
    TOTAL_INVOICED = "total_facturado"
    CUSTOMER_RANKING = "ranking_clientes"
    USUAL_PRICE = "precio_habitual"
    LIST_INVOICES = "listar_facturas"
    LIST_QUOTES = "listar_presupuestos"
    OUTSTANDING_PAYMENTS = "pendientes_de_cobro"
    SEARCH_SIMILAR_WORK = "buscar_trabajos_similares"
    PROPOSE_QUOTE = "proponer_presupuesto"
    PROPOSE_INVOICE = "proponer_factura"
    PROPOSE_PAYMENT = "proponer_cobro"
    PROPOSE_CORRECTIVE_INVOICE = "proponer_rectificativa"
    SEARCH_SUPPLIERS = "buscar_proveedores"
    TOTAL_PURCHASED = "total_comprado"
    COST_PRICE = "precio_de_coste"


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """Una herramienta del catálogo: nombre, clase y parámetros que se pueden trazar."""

    name: ToolName
    kind: ToolKind
    traced_parameters: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        # Las de escritura se llaman «proponer_…» porque eso es lo único que
        # hacen; un nombre que no lo diga confundiría al modelo y al revisor.
        if (self.kind is ToolKind.WRITE) != self.name.value.startswith("proponer_"):
            msg = f"La herramienta {self.name.value} no se llama como su clase."
            raise ValueError(msg)

    @property
    def requires_confirmation(self) -> bool:
        """Política de confirmación (RN-04): toda escritura espera al usuario en la interfaz."""
        return self.kind is ToolKind.WRITE


def _read(name: ToolName, *traced: str) -> ToolSpec:
    return ToolSpec(name, ToolKind.READ, frozenset(traced))


def _write(name: ToolName, *traced: str) -> ToolSpec:
    return ToolSpec(name, ToolKind.WRITE, frozenset(traced))


# Los filtros de los listados y las líneas de las propuestas aún no tienen
# esquema (``application/agent``): hasta entonces no se traza ninguno de sus
# campos. Ampliar una lista es decidir que ese parámetro nunca es texto libre.
TOOL_CATALOG: Final[Mapping[ToolName, ToolSpec]] = MappingProxyType(
    {
        spec.name: spec
        for spec in (
            _read(ToolName.SEARCH_CUSTOMERS),
            _read(ToolName.TOTAL_INVOICED, "cliente_id", "desde", "hasta", "agrupar_por"),
            _read(ToolName.CUSTOMER_RANKING, "desde", "hasta", "limite"),
            _read(ToolName.USUAL_PRICE),
            _read(ToolName.LIST_INVOICES),
            _read(ToolName.LIST_QUOTES),
            _read(ToolName.OUTSTANDING_PAYMENTS, "cliente_id", "solo_vencidas"),
            _read(ToolName.SEARCH_SIMILAR_WORK),
            _write(ToolName.PROPOSE_QUOTE, "cliente_id"),
            _write(
                ToolName.PROPOSE_INVOICE, "cliente_id", "presupuesto_id", "fase", "importe_anticipo"
            ),
            _write(ToolName.PROPOSE_PAYMENT, "factura_id", "importe", "fecha", "forma"),
            _write(ToolName.PROPOSE_CORRECTIVE_INVOICE, "factura_id", "motivo", "importe_cobrado"),
            _read(ToolName.SEARCH_SUPPLIERS),
            _read(ToolName.TOTAL_PURCHASED, "proveedor_id", "desde", "hasta", "agrupar_por"),
            _read(ToolName.COST_PRICE, "proveedor_id"),
        )
    }
)


def find_tool(name: str) -> ToolSpec | None:
    """La herramienta con ese nombre, o ``None``: el nombre lo escribe el modelo."""
    try:
        return TOOL_CATALOG[ToolName(name)]
    except ValueError:
        return None


# Nombre que queda en la traza cuando el modelo llama a algo que no está en el
# catálogo. El nombre que escribió no se guarda: es texto del modelo, y una
# inyección podría hacerle meter ahí cualquier cosa.
UNKNOWN_TOOL: Final = "desconocida"


def traced_tool_name(requested: str) -> str:
    """El nombre de herramienta que va a la traza: uno del catálogo o ``desconocida``."""
    spec = find_tool(requested)
    return UNKNOWN_TOOL if spec is None else spec.name.value


def traced_arguments(spec: ToolSpec, arguments: Mapping[str, object]) -> dict[str, TracedValue]:
    """Los parámetros de una llamada que se pueden guardar en la traza (RF-CO-07).

    Función pura. Se queda solo con los parámetros que la herramienta declara
    y, de ellos, con los valores que no pueden ser texto libre. Lo demás se
    descarta sin error: la traza es un resumen, no una copia.
    """
    traced: dict[str, TracedValue] = {}
    for key, value in arguments.items():
        if key not in spec.traced_parameters:
            continue
        converted = _traceable(value)
        if not isinstance(converted, _Dropped):
            traced[key] = converted
    return traced


class _Dropped(Enum):
    """Marca de «no va a la traza», distinta de ``None``, que sí es un valor trazable."""

    DROPPED = auto()


_DROP: Final = _Dropped.DROPPED


def _traceable(value: object) -> TracedValue | _Dropped:
    """El valor tal como va a la traza, o ``_DROP`` si no es un escalar sin texto libre."""
    converted: TracedValue | _Dropped
    match value:
        case None | bool() | int():
            converted = value
        case UUID():
            converted = str(value)
        case datetime():
            # Una hora no es un parámetro de ninguna herramienta v1; va antes
            # de ``date`` porque ``datetime`` es un ``date``.
            converted = _DROP
        case date():
            converted = value.isoformat()
        case Decimal() if value.is_finite():
            converted = _string_or_drop(format(value, "f"))
        case str():
            converted = _string_or_drop(value)
        case _:
            converted = _DROP
    return converted


def _string_or_drop(value: str) -> str | _Dropped:
    return value if TRACEABLE_STRING.fullmatch(value) else _DROP
