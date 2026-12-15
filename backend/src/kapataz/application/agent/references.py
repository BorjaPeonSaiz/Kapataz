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

Cada entidad puede llevar lo que el ejecutor ya sabe de ella (``EntityInfo``:
número, fecha, cliente, estado), para enseñar las fuentes (RF-CO-03) y los
pasos (RF-CO-07) sin otra consulta. No forma parte de su identidad, no llega
nunca al modelo (``render_result`` solo escribe la referencia corta) y no va a
los logs: lleva datos reales de la cuenta.
"""

import re
from collections.abc import Collection
from dataclasses import dataclass, field, fields, replace
from datetime import date
from enum import StrEnum
from typing import Final, Self
from uuid import UUID


class RefKind(StrEnum):
    """Qué es lo referenciado. El valor es el prefijo que ve el modelo."""

    CUSTOMER = "c"
    DOCUMENT = "d"
    INVOICE = "f"
    QUOTE = "p"


REF_PATTERN: Final = re.compile(r"(?P<kind>[cdfp])(?P<number>[1-9][0-9]{0,3})")


class DocumentType(StrEnum):
    """Si el documento citado es una factura o un presupuesto."""

    INVOICE = "invoice"
    QUOTE = "quote"


@dataclass(frozen=True, slots=True, kw_only=True)
class EntityInfo:
    """Lo que el resultado de una herramienta ya dice de una entidad, para enseñarla.

    ``customer_name`` es el nombre del cliente: el suyo, si la entidad es un
    cliente; el de su cliente, si es un documento. ``customer_id`` sirve para
    completar ese nombre con lo que otra herramienta devolvió del cliente en
    el mismo turno. ``quote_status`` es el estado del presupuesto de la app
    (``QuoteStatus``).
    """

    number: str | None = None
    issue_date: date | None = None
    document_type: DocumentType | None = None
    customer_id: UUID | None = None
    customer_name: str | None = None
    quote_status: str | None = None

    def merged(self, other: "EntityInfo | None") -> Self:
        """Esta información, con los huecos rellenos con ``other``; lo ya sabido no cambia."""
        if other is None:
            return self
        missing = {
            item.name: getattr(other, item.name)
            for item in fields(self)
            if getattr(self, item.name) is None and getattr(other, item.name) is not None
        }
        return replace(self, **missing) if missing else self


@dataclass(frozen=True, slots=True)
class EntityRef:
    """Una entidad de la cuenta que devuelve una herramienta: su clase y su id real.

    ``info`` no cuenta para la igualdad: la misma entidad es la misma
    referencia, la devuelva una herramienta con más o menos detalle.
    """

    kind: RefKind
    id: UUID
    info: EntityInfo | None = field(default=None, compare=False, repr=False)


class UnknownReferenceError(ValueError):
    """La referencia no la ha devuelto ninguna herramienta en este turno, o es de otra clase."""


class RefTable:
    """Referencias del turno: la misma entidad tiene siempre la misma referencia."""

    def __init__(self) -> None:
        self._by_entity: dict[EntityRef, str] = {}
        self._by_ref: dict[str, EntityRef] = {}
        self._counters: dict[RefKind, int] = {}
        self._info: dict[str, EntityInfo] = {}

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
        if entity.info is not None:
            known = self._info.get(ref)
            self._info[ref] = entity.info if known is None else known.merged(entity.info)
        return ref

    def resolve(self, ref: str, kinds: Collection[RefKind]) -> UUID:
        """El id de ``ref`` si es de una de las clases ``kinds``; si no, lanza.

        ``UnknownReferenceError``, sin decir si no existe o es de otra clase.
        """
        entity = self._by_ref.get(ref.strip())
        if entity is None or entity.kind not in kinds:
            msg = "La referencia no la ha devuelto ninguna herramienta en este turno."
            raise UnknownReferenceError(msg)
        return entity.id

    def entity(self, ref: str) -> EntityRef | None:
        """La entidad de ``ref`` con lo que se sabe de ella en el turno; None si no es del turno."""
        entity = self._by_ref.get(ref.strip())
        return None if entity is None else self._described(entity)

    def entities(self) -> tuple[EntityRef, ...]:
        """Las entidades citadas en el turno, en el orden en que aparecieron (fuentes, RF-CO-03).

        Cada una con todo lo que han dicho de ella las herramientas del turno;
        el nombre del cliente de un documento sale del cliente si no lo traía.
        """
        return tuple(self._described(entity) for entity in self._by_entity)

    def _described(self, entity: EntityRef) -> EntityRef:
        info = self._info.get(self._by_entity[entity])
        if info is not None and info.customer_name is None and info.customer_id is not None:
            customer = EntityRef(RefKind.CUSTOMER, info.customer_id)
            known = self._by_entity.get(customer)
            customer_info = None if known is None else self._info.get(known)
            if customer_info is not None and customer_info.customer_name is not None:
                info = replace(info, customer_name=customer_info.customer_name)
        return EntityRef(entity.kind, entity.id, info)
