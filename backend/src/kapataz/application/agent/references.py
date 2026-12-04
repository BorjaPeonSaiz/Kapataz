"""Referencias cortas a las entidades que devuelven las herramientas (ADR-019, RF-CO-03).

El modelo no ve los UUID de la base de datos: ve ``c1`` (un cliente), ``d3``
(un documento del histórico), ``f2`` (una factura emitida) o ``p1`` (un
presupuesto). Así gasta menos tokens, no copia mal un UUID y, sobre todo,
**solo puede citar lo que le ha devuelto una herramienta** en este turno: una
referencia que no está en la tabla no se resuelve y la llamada no es válida
(ADR-019, «enlaces solo a identificadores que devolvió una herramienta»).

La tabla es de la petición, como la de equivalencias (ADR-030): se crea al
empezar el turno y no se guarda. El historial solo lleva texto, así que el
modelo nunca ve una referencia de un turno anterior.
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final
from uuid import UUID


class RefKind(StrEnum):
    """Qué es lo referenciado. El valor es el prefijo que ve el modelo."""

    CUSTOMER = "c"
    DOCUMENT = "d"
    INVOICE = "f"
    QUOTE = "p"


REF_PATTERN: Final = re.compile(r"(?P<kind>[cdfp])(?P<number>[1-9][0-9]{0,3})")


@dataclass(frozen=True, slots=True)
class EntityRef:
    """Una entidad de la cuenta que devuelve una herramienta: su clase y su id real."""

    kind: RefKind
    id: UUID


class UnknownReferenceError(ValueError):
    """La referencia no la ha devuelto ninguna herramienta en este turno, o es de otra clase."""


class RefTable:
    """Referencias del turno: la misma entidad tiene siempre la misma referencia."""

    def __init__(self) -> None:
        self._by_entity: dict[EntityRef, str] = {}
        self._by_ref: dict[str, EntityRef] = {}
        self._counters: dict[RefKind, int] = {}

    def __repr__(self) -> str:
        return f"RefTable(refs={len(self._by_ref)})"

    def __len__(self) -> int:
        return len(self._by_ref)

    def ref_for(self, entity: EntityRef) -> str:
        ref = self._by_entity.get(entity)
        if ref is None:
            number = self._counters.get(entity.kind, 0) + 1
            self._counters[entity.kind] = number
            ref = f"{entity.kind.value}{number}"
            self._by_entity[entity] = ref
            self._by_ref[ref] = entity
        return ref

    def resolve(self, ref: str, kind: RefKind) -> UUID:
        """El id de ``ref`` si es de la clase ``kind``; si no, ``UnknownReferenceError``."""
        entity = self._by_ref.get(ref.strip())
        if entity is None or entity.kind is not kind:
            msg = "La referencia no la ha devuelto ninguna herramienta en este turno."
            raise UnknownReferenceError(msg)
        return entity.id

    def entities(self) -> tuple[EntityRef, ...]:
        """Las entidades citadas en el turno, en el orden en que aparecieron (fuentes, RF-CO-03)."""
        return tuple(self._by_entity)
