"""PseudonymizerPort, SanitizedPrompt y la tabla de equivalencias (RN-11, RNF-17, ADR-030).

Antes de enviar nada a Claude, el servidor sustituye por seudónimos
(``[CLIENTE_1]``, ``[NIF_2]``...) los nombres, NIF, direcciones y datos de
contacto de clientes, proveedores y del propio profesional. El resultado es un
``SanitizedPrompt``, que solo puede construir un seudonimizador; la tabla de
equivalencias (``AliasTable``) se queda en el servidor y sirve para restituir
los datos reales en la respuesta, también durante el streaming.

- **Fallo cerrado:** si algo falla, el seudonimizador lanza
  ``PseudonymizationError`` y no devuelve ningún ``SanitizedPrompt``: no hay
  texto que enviar.
- **Seudónimo desconocido:** un seudónimo que no está en la tabla (inventado
  por el modelo o sembrado en un documento) no se restituye (LLM05, T-37).
- **Sin datos en logs:** ``Alias``, ``AliasTable`` y ``SanitizedPrompt`` no
  muestran valores en su ``repr``. La tabla nunca se registra ni se guarda en
  ``agent_runs``.

El ámbito de la tabla (por documento, por conversación o por cuenta) está
pendiente (P-06 del modelo de amenazas): quien la crea decide cuánto vive, y
nunca se comparte entre cuentas.
"""

__all__ = [
    "AccountDictionary",
    "Alias",
    "AliasKind",
    "AliasTable",
    "KnownParty",
    "PartyRole",
    "PseudonymizationError",
    "PseudonymizerPort",
    "SanitizedPrompt",
    "StreamRestorer",
]

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Protocol

from kapataz.application.ports.sanitized_prompt import SanitizedPrompt


class PseudonymizationError(Exception):
    """La seudonimización ha fallado: no se envía nada a Claude (fallo cerrado, RN-11).

    El mensaje nunca lleva el texto de entrada ni un dato personal.
    """


class AliasKind(StrEnum):
    """Tipo de dato sustituido. El valor es la etiqueta del seudónimo: ``[CLIENTE_1]``."""

    PROFESSIONAL = "PROFESIONAL"
    CUSTOMER = "CLIENTE"
    SUPPLIER = "PROVEEDOR"
    PERSON = "PERSONA"
    ORGANIZATION = "ORGANIZACION"
    LOCATION = "LUGAR"
    ADDRESS = "DIRECCION"
    TAX_ID = "NIF"
    EMAIL = "EMAIL"
    PHONE = "TELEFONO"
    IBAN = "IBAN"


_KINDS = "|".join(kind.value for kind in AliasKind)
# Un seudónimo completo, tal como lo escribe el seudonimizador.
ALIAS_PATTERN: Final = re.compile(rf"\[(?:{_KINDS})_[1-9]\d{{0,5}}\]")
# Lo más largo que puede medir un seudónimo: «[ORGANIZACION_999999]».
_MAX_ALIAS_LENGTH: Final = max(len(kind.value) for kind in AliasKind) + len("[_999999]")
# El final de un texto que puede ser el principio de un seudónimo partido.
_ALIAS_PREFIX = re.compile(r"\[[A-Z]*(?:_\d*)?\Z")


class PartyRole(StrEnum):
    PROFESSIONAL = "profesional"
    CUSTOMER = "cliente"
    SUPPLIER = "proveedor"


_ROLE_KIND: Final = {
    PartyRole.PROFESSIONAL: AliasKind.PROFESSIONAL,
    PartyRole.CUSTOMER: AliasKind.CUSTOMER,
    PartyRole.SUPPLIER: AliasKind.SUPPLIER,
}


@dataclass(frozen=True, slots=True, kw_only=True)
class KnownParty:
    """Un cliente, un proveedor o el propio profesional, con los datos que tiene registrados.

    Es la entrada de la capa de diccionario. No depende de ningún repositorio:
    quien prepara la llamada lo construye desde ``Professional``, ``Customer`` y
    los proveedores de la cuenta. ``names`` admite el nombre o razón social y el
    nombre comercial. ``former``: son datos que tuvo antes de corregirlos (S10-54).
    """

    role: PartyRole
    names: tuple[str, ...]
    tax_ids: tuple[str, ...] = ()
    addresses: tuple[str, ...] = ()
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()
    ibans: tuple[str, ...] = ()
    former: bool = False

    @property
    def name_kind(self) -> AliasKind:
        return _ROLE_KIND[self.role]

    def __repr__(self) -> str:
        return f"KnownParty(role={self.role.value!r})"


@dataclass(frozen=True, slots=True)
class AccountDictionary:
    """Datos registrados de una sola cuenta (capa 1 de ADR-030)."""

    parties: tuple[KnownParty, ...] = ()

    def __repr__(self) -> str:
        return f"AccountDictionary(parties={len(self.parties)})"


@dataclass(frozen=True, slots=True)
class Alias:
    """Una equivalencia: ``label`` es lo que ve Claude; ``value``, el dato real."""

    label: str
    kind: AliasKind
    value: str = field(repr=False)


def normalize_value(value: str) -> str:
    """Clave para reconocer el mismo dato escrito de dos formas: mayúsculas y espacios."""
    return " ".join(value.split()).casefold()


class AliasTable:
    """Tabla de equivalencias de un ámbito (P-06). Se queda en el servidor; nunca se registra.

    El mismo dato recibe siempre el mismo seudónimo dentro de la tabla, también
    entre varias llamadas al seudonimizador, y dos datos distintos nunca lo
    comparten.
    """

    def __init__(self) -> None:
        self._by_label: dict[str, Alias] = {}
        self._by_value: dict[tuple[AliasKind, str], str] = {}
        self._counters: dict[AliasKind, int] = {}

    def __repr__(self) -> str:
        return f"AliasTable(aliases={len(self._by_label)})"

    def __len__(self) -> int:
        return len(self._by_label)

    def __iter__(self) -> Iterator[Alias]:
        return iter(self._by_label.values())

    def alias_for(self, kind: AliasKind, value: str, *, key: str | None = None) -> str:
        """Seudónimo de ``value``; lo crea si no existe. ``key`` agrupa variantes del mismo dato."""
        lookup = (kind, key if key is not None else normalize_value(value))
        label = self._by_value.get(lookup)
        if label is None:
            number = self._counters.get(kind, 0) + 1
            self._counters[kind] = number
            label = f"[{kind.value}_{number}]"
            self._by_value[lookup] = label
            self._by_label[label] = Alias(label, kind, value)
        return label

    def value_of(self, label: str) -> str | None:
        alias = self._by_label.get(label)
        return alias.value if alias is not None else None

    def restore(self, text: str, *, kinds: frozenset[AliasKind] | None = None) -> str:
        """Sustituye cada seudónimo conocido por el dato real. Los desconocidos se quedan.

        ``kinds`` limita la restitución a esos tipos (P-06): un campo de nombre
        solo restituye nombres, y un seudónimo de otro tipo se queda como está.
        Sin ``kinds``, todos (lo que se muestra al usuario).
        """
        return ALIAS_PATTERN.sub(lambda match: self._replacement(match, kinds), text)

    def _replacement(self, match: re.Match[str], kinds: frozenset[AliasKind] | None) -> str:
        alias = self._by_label.get(match.group())
        if alias is None or (kinds is not None and alias.kind not in kinds):
            return match.group()
        return alias.value


class StreamRestorer:
    """Restituye una respuesta en streaming, aunque un seudónimo llegue partido.

    Retiene el final de un fragmento solo si puede ser el principio de un
    seudónimo («[CLIEN»), y lo suelta en cuanto se completa o deja de poder
    serlo. ``flush`` devuelve lo retenido al terminar.
    """

    def __init__(self, table: AliasTable) -> None:
        self._table = table
        self._pending = ""

    def feed(self, chunk: str) -> str:
        text = self._pending + chunk
        start = text.rfind("[")
        if (
            start != -1
            and len(text) - start < _MAX_ALIAS_LENGTH
            and _ALIAS_PREFIX.match(text, start)
        ):
            self._pending = text[start:]
            text = text[:start]
        else:
            self._pending = ""
        return self._table.restore(text)

    def flush(self) -> str:
        text, self._pending = self._pending, ""
        return self._table.restore(text)


class PseudonymizerPort(Protocol):
    """Tres capas: diccionario de la cuenta, patrones y reconocimiento de nombres (ADR-030)."""

    async def pseudonymize(
        self,
        text: str,
        *,
        dictionary: AccountDictionary,
        aliases: AliasTable,
        ocr: bool = False,
        reuse_aliases: bool = False,
    ) -> SanitizedPrompt:
        """Seudonimiza ``text`` y añade a ``aliases`` las equivalencias nuevas.

        ``ocr``: el texto sale del OCR de un escaneado. El diccionario de la
        cuenta se compara entonces también con tolerancia a errores de lectura
        (un dato registrado mal leído sigue identificando a alguien).

        ``reuse_aliases``: los nombres y lugares que ya están en ``aliases`` se
        tapan aunque el reconocimiento de nombres no los vea en ``text``.

        Lanza ``PseudonymizationError`` ante cualquier fallo, sin devolver nada
        parcial (fallo cerrado).
        """
        ...
