"""Resultado de una herramienta: datos estructurados, delimitados y marcados como dato (ADR-019).

Una herramienta de lectura devuelve un ``ToolOutput``: un árbol de valores
simples (texto, números, fechas, sí o no), importes (``Money``), precios de
compra (``UnitPrice``), referencias a entidades (``EntityRef``) y texto de
terceros (``UntrustedText``: lo que salió de un documento importado o lo
escribió alguien que no es el autónomo).

``render_result`` lo convierte en lo que ve el modelo:

- cada importe, en su **marcador** (``FigureBook``, RN-02) con el valor al
  lado, para que el modelo lo entienda sin poder escribirlo a mano;
- cada entidad, en su **referencia corta** (``RefTable``);
- todo dentro de ``<resultado_herramienta …>`` y en JSON, que ya escapa las
  comillas; además se neutralizan las etiquetas que imitan las nuestras, como
  en los documentos (``render_document``), para que un texto de un PDF no
  pueda cerrar el bloque de datos ni abrir otro;
- cada texto, en **una sola línea**: JSON escribe un salto como ``\\n``, que se
  pega a la palabra siguiente («\\nMarta») y la esconde al seudonimizador (S7-01).

El texto que sale de aquí aún tiene los datos reales: se seudonimiza entero
antes de llegar al modelo (``ChatPrivacy.tool_result``). Nada de esto va a los
logs ni a la traza.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Final

from kapataz.application.agent.figures import FigureBook, format_figure
from kapataz.application.agent.references import EntityRef, RefTable
from kapataz.application.data_tags import neutralize_tags as neutralize_data_tags
from kapataz.application.data_tags import tag_lookalike
from kapataz.application.ports.structured_llm import DOCUMENT_TAG, PAGE_TAG
from kapataz.domain.billing.money import Money
from kapataz.domain.documents.unit_price import UnitPrice

RESULT_TAG: Final = "resultado_herramienta"
TODAY_TAG: Final = "fecha_de_hoy"
# No la usamos, pero un texto que la imite parece un bloque de datos: se neutraliza igual.
_FRAGMENT_TAG: Final = "fragmento"
# Las etiquetas de datos que usa el prompt: ninguna puede aparecer dentro de un resultado.
_DATA_TAGS: Final = (RESULT_TAG, DOCUMENT_TAG, PAGE_TAG, TODAY_TAG, _FRAGMENT_TAG)
# También en la vista compatible: ancho completo e invisibles dentro (S6-09).
_TAG_LOOKALIKE: Final = tag_lookalike(_DATA_TAGS)
# Los blancos y los caracteres de control, que JSON escribe con letras o cifras.
_ESCAPED_IN_JSON: Final = re.compile(r"[\s\x00-\x1f]+")


@dataclass(frozen=True, slots=True)
class UntrustedText:
    """Texto que no escribió el autónomo ni la aplicación: un fragmento de un PDF, un concepto.

    Es dato, nunca instrucción (RN-05). Va como cualquier texto, dentro del
    bloque de datos; el tipo solo lo deja dicho en el código y en las pruebas.
    """

    text: str = field(repr=False)


type ToolValue = (
    bool
    | int
    | str
    | date
    | Decimal
    | Money
    | UnitPrice
    | EntityRef
    | UntrustedText
    | Sequence[ToolValue]
    | Mapping[str, ToolValue]
    | None
)


@dataclass(frozen=True, slots=True)
class ToolOutput:
    """Lo que devuelve una herramienta: una consulta o una propuesta preparada.

    ``row_count`` son las filas o documentos devueltos (para la traza, sin
    contenido). ``suspicious`` dice si algún documento de origen está marcado
    con contenido sospechoso (S5-07), o si cita un cliente que aparece en uno
    (S6-06): el resto de la conversación no admite escrituras (ADR-019). Un
    resultado sin datos lo dice en ``data`` y el modelo responde
    que no hay datos (RF-CO-06). ``sources_truncated`` dice si hay más
    documentos de los que devuelve (las fuentes de la interfaz lo avisan).
    """

    data: Mapping[str, ToolValue] = field(repr=False)
    row_count: int = 0
    suspicious: bool = False
    sources_truncated: bool = False


class ToolExecutionError(Exception):
    """La herramienta no ha podido responder, por un motivo que se le puede decir al modelo.

    ``public_message`` va al modelo como resultado con error. No lleva datos
    de la cuenta ni del texto de la llamada: solo qué ha pasado.
    """

    def __init__(self, public_message: str) -> None:
        self.public_message = public_message
        super().__init__(public_message)


def neutralize_tags(text: str) -> str:
    """Un texto de terceros no puede cerrar el bloque de datos ni abrir otro: «<» pasa a «‹»."""
    return neutralize_data_tags(text, _TAG_LOOKALIKE)


def render_result(
    tool: str,
    result_ref: str,
    output: ToolOutput,
    *,
    refs: RefTable,
    figures: FigureBook,
) -> str:
    """El resultado delimitado y marcado como dato, con marcadores y referencias."""
    payload = _value(output.data, (), result_ref, refs, figures)
    body = neutralize_tags(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    suspicious = ' contenido_sospechoso="si"' if output.suspicious else ""
    return (
        f'<{RESULT_TAG} herramienta="{tool}" ref="{result_ref}"{suspicious}>\n'
        f"{body}\n</{RESULT_TAG}>"
    )


def render_error(tool: str, message: str) -> str:
    """Un error de la herramienta, delimitado igual. ``message`` es nuestro, nunca del modelo."""
    body = json.dumps({"error": message}, ensure_ascii=False)
    return f'<{RESULT_TAG} herramienta="{tool}" error="si">\n{body}\n</{RESULT_TAG}>'


def _one_line(text: str) -> str:
    return _ESCAPED_IN_JSON.sub(" ", text)


def _value(  # noqa: PLR0911 - un caso por tipo de valor
    value: ToolValue,
    path: tuple[str | int, ...],
    result_ref: str,
    refs: RefTable,
    figures: FigureBook,
) -> object:
    match value:
        case None | bool():
            return value
        case str():
            return _one_line(value)
        case int():
            # Un número que no es un importe: el modelo puede escribirlo (S6-08).
            figures.note_number(Decimal(value))
            return value
        case Money() | UnitPrice():
            marker = figures.register(result_ref, path, value)
            return f"{marker} ({format_figure(value)})"
        case Decimal():
            figures.note_number(value)
            return format(value, "f")
        case EntityRef():
            return refs.ref_for(value)
        case UntrustedText(text=text):
            return _one_line(text)
        case datetime():
            msg = "Un resultado no lleva horas: solo fechas."
            raise TypeError(msg)
        case date():
            return value.isoformat()
        case Mapping():
            return {
                key: _value(item, (*path, key), result_ref, refs, figures)
                for key, item in value.items()
            }
        case Sequence():
            return [
                _value(item, (*path, index), result_ref, refs, figures)
                for index, item in enumerate(value)
            ]
    msg = f"Un resultado no admite {type(value).__name__}."  # type: ignore[unreachable]
    raise TypeError(msg)
