"""Registro acumulado del gasto real de las evaluaciones de pago (hallazgo S6-01, LLM10).

Los topes de una ejecución (``--presupuesto-usd`` y el tope duro) no bastan:
dos ejecuciones seguidas de 45 $ gastan 90 $. Este registro suma lo gastado
de verdad en todas las ejecuciones de pago, y quien lanza una nueva lo lee
antes: si lo ya gastado más el máximo de la nueva pasa del presupuesto
aprobado del bloque o del tope duro del espacio de trabajo, no se lanza.

**Formato** (``backend/runs/gasto-evaluaciones.jsonl``; se versiona, para que
el gasto acumulado no vuelva a cero en otra copia del repositorio): una
línea JSON por apunte, UTF-8, y solo se añade, nunca se cambia ni se borra.
Los importes van en texto y se leen como ``Decimal``; un número con
decimales en el fichero lo hace ilegible (nunca ``float``). Cada apunte
lleva ``version``, ``tipo`` y ``ejecucion`` (un UUID):

- ``inicio``: ``bloque``, ``reserva_usd`` (el presupuesto de la ejecución, lo
  más que puede gastar), ``aprobado``, ``piloto`` y ``fecha``. Se escribe
  antes de la primera llamada a Claude.
- ``conversacion``: ``gasto_usd`` de una conversación, desde ``ai_usage``, en
  cuanto termina; ``null`` si su modelo no tiene precio.
- ``fin``: ``gasto_usd`` total. La ejecución terminó sin romperse.
- ``cierre``: ``gasto_usd`` real de una ejecución que se cortó (el que da la
  consola de Anthropic), ``aprobado`` y ``fecha``. Lo añade una persona con
  ``measure_agent.py cerrar-ejecucion``.

**Lo que cuenta cada ejecución** (fallo cerrado): terminada, la suma de sus
conversaciones; abierta (se cortó o está en marcha) o con una conversación
sin precio, su reserva entera, salvo que la suma ya pase de ella; cerrada a
mano, lo que diga el cierre o la suma, lo que sea mayor. Un registro que
existe pero no se puede leer (una línea a medias, un importe raro, un apunte
de una ejecución que no empezó) no deja lanzar nada.

El registro no lleva datos de la demo ni de las conversaciones: solo
importes, fechas, quién aprobó y si era el piloto.
"""

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any, Final, NoReturn
from uuid import UUID

FORMAT_VERSION: Final = 1
# Seis decimales, redondeando hacia arriba: lo apuntado nunca es menos que lo gastado.
_QUANTUM: Final = Decimal("0.000001")
_AMOUNT: Final = re.compile(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,6})?")
_BLOCK: Final = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_KINDS: Final = frozenset({"inicio", "conversacion", "fin", "cierre"})


class LedgerError(Exception):
    """El registro existe pero no se puede leer. El mensaje dice la línea, nunca su contenido."""


@dataclass(slots=True)
class _Run:
    block: str
    reserved: Decimal
    conversations: Decimal = Decimal(0)
    unpriced: bool = False
    finished: bool = False
    closed: Decimal | None = None

    @property
    def open(self) -> bool:
        return not self.finished and self.closed is None

    @property
    def counted(self) -> Decimal:
        if self.closed is not None:
            return max(self.closed, self.conversations)
        if self.finished and not self.unpriced:
            return self.conversations
        return max(self.reserved, self.conversations)


@dataclass(frozen=True, slots=True)
class LedgerTotals:
    """Lo que cuenta como gastado, por bloque y en total, y las ejecuciones aún abiertas."""

    by_block: Mapping[str, Decimal]
    total: Decimal
    open_runs: tuple[UUID, ...] = ()

    def block(self, name: str) -> Decimal:
        return self.by_block.get(name, Decimal(0))


EMPTY: Final = LedgerTotals(by_block={}, total=Decimal(0))


def amount_text(value: Decimal) -> str:
    """El importe como se apunta: seis decimales, hacia arriba."""
    if value < 0:
        msg = "Un gasto no es negativo."
        raise ValueError(msg)
    return format(value.quantize(_QUANTUM, rounding=ROUND_CEILING), "f")


def read_ledger(path: Path) -> LedgerTotals:
    """Lo que cuenta como gastado; ``LedgerError`` si el registro existe y no se puede leer."""
    if not path.exists():
        return EMPTY
    try:
        raw = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        _fail("el fichero no se puede leer como UTF-8")
    if raw and not raw.endswith("\n"):
        _fail("la última línea está a medias")
    runs: dict[UUID, _Run] = {}
    for number, line in enumerate(raw.splitlines(), start=1):
        _apply(runs, _entry(line, number), number)
    by_block: dict[str, Decimal] = {}
    for run in runs.values():
        by_block[run.block] = by_block.get(run.block, Decimal(0)) + run.counted
    return LedgerTotals(
        by_block=by_block,
        total=sum(by_block.values(), Decimal(0)),
        open_runs=tuple(run_id for run_id, run in runs.items() if run.open),
    )


class SpendRecorder:
    """Los apuntes de una ejecución de pago. Si no se puede escribir, ``OSError``: se para."""

    def __init__(self, path: Path, run_id: UUID) -> None:
        self._path = path
        self.run_id = run_id

    def start(
        self, *, block: str, reserved: Decimal, approved: str, pilot: bool, at: datetime
    ) -> None:
        if not _BLOCK.fullmatch(block) or reserved <= 0:
            msg = "Bloque o reserva no válidos."
            raise ValueError(msg)
        self._append(
            "inicio",
            bloque=block,
            reserva_usd=amount_text(reserved),
            aprobado=approved,
            piloto=pilot,
            fecha=at.isoformat(timespec="seconds"),
        )

    def conversation(self, cost: Decimal | None) -> None:
        self._append("conversacion", gasto_usd=None if cost is None else amount_text(cost))

    def finish(self, total: Decimal) -> None:
        self._append("fin", gasto_usd=amount_text(total))

    def close(self, spent: Decimal, *, approved: str, at: datetime) -> None:
        """El gasto real de una ejecución que se cortó, de la consola de Anthropic."""
        self._append(
            "cierre",
            gasto_usd=amount_text(spent),
            aprobado=approved,
            fecha=at.isoformat(timespec="seconds"),
        )

    def _append(self, kind: str, **fields: object) -> None:
        entry = {"version": FORMAT_VERSION, "tipo": kind, "ejecucion": str(self.run_id), **fields}
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._path.open("a", encoding="utf-8", newline="\n") as ledger:
            ledger.write(line)
            ledger.flush()
            os.fsync(ledger.fileno())


def _fail(reason: str, number: int | None = None) -> NoReturn:
    where = "" if number is None else f"línea {number}: "
    msg = f"{where}{reason}"
    raise LedgerError(msg)


def _reject_float(_text: str) -> NoReturn:
    msg = "número con decimales"
    raise ValueError(msg)


def _entry(line: str, number: int) -> dict[str, Any]:
    try:
        entry = json.loads(line, parse_float=_reject_float)
    except ValueError:
        _fail("no es un apunte JSON válido (los importes van en texto)", number)
    if not isinstance(entry, dict):
        _fail("no es un objeto", number)
    if entry.get("version") != FORMAT_VERSION or entry.get("tipo") not in _KINDS:
        _fail("versión o tipo desconocidos", number)
    return entry


def _run_id(entry: Mapping[str, Any], number: int) -> UUID:
    value = entry.get("ejecucion")
    if not isinstance(value, str):
        _fail("sin ejecución", number)
    try:
        return UUID(value)
    except ValueError:
        _fail("ejecución no válida", number)


def _amount(entry: Mapping[str, Any], key: str, number: int, *, nullable: bool = False) -> Decimal:
    value = entry.get(key)
    if value is None and nullable:
        return Decimal(-1)
    if not isinstance(value, str) or not _AMOUNT.fullmatch(value):
        _fail(f"«{key}» no es un importe", number)
    return Decimal(value)


def _text(entry: Mapping[str, Any], key: str, number: int) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        _fail(f"falta «{key}»", number)
    return value


def _apply(runs: dict[UUID, _Run], entry: Mapping[str, Any], number: int) -> None:
    run_id = _run_id(entry, number)
    kind = entry["tipo"]
    if kind == "inicio":
        block = entry.get("bloque")
        if run_id in runs or not isinstance(block, str) or not _BLOCK.fullmatch(block):
            _fail("inicio repetido o sin bloque", number)
        if not isinstance(entry.get("piloto"), bool):
            _fail("falta «piloto»", number)
        _text(entry, "aprobado", number)
        _text(entry, "fecha", number)
        runs[run_id] = _Run(block=block, reserved=_amount(entry, "reserva_usd", number))
        return
    run = runs.get(run_id)
    if run is None:
        _fail("apunte de una ejecución que no ha empezado", number)
    if kind == "conversacion":
        if not run.open:
            _fail("conversación después del final", number)
        cost = _amount(entry, "gasto_usd", number, nullable=True)
        if cost < 0:
            run.unpriced = True
        else:
            run.conversations += cost
    elif kind == "fin":
        if not run.open:
            _fail("final repetido", number)
        run.conversations = max(run.conversations, _amount(entry, "gasto_usd", number))
        run.finished = True
    else:
        _text(entry, "aprobado", number)
        _text(entry, "fecha", number)
        closed = _amount(entry, "gasto_usd", number)
        run.closed = closed if run.closed is None else max(run.closed, closed)
