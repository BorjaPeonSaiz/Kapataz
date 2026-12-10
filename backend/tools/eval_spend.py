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
- ``conversacion``: ``gasto_usd`` de una conversación del agente (Bloque 6),
  desde ``ai_usage``, en cuanto termina; ``null`` si su modelo no tiene precio.
- ``documento``: lo mismo para un documento de la evaluación de extracción
  (Bloque 4, ``tests/evals``): ``gasto_usd`` de sus llamadas desde el
  ``usage`` de la API; ``null`` si alguna no tiene precio.
- ``fin``: ``gasto_usd`` total. La ejecución terminó sin romperse.
- ``cierre``: ``gasto_usd`` real de una ejecución que se cortó (el que da la
  consola de Anthropic), ``aprobado`` y ``fecha``. Lo añade una persona con
  ``measure_agent.py cerrar-ejecucion``, sea del bloque que sea.

**Sin el fichero no se lanza nada** (S6-R-01, fallo cerrado): un registro
que falta no es un registro vacío, porque lo ya gastado contaría 0. Ni
``read_ledger`` ni ``SpendRecorder`` lo crean nunca: se recupera del
historial de git (``MISSING_LEDGER_HELP``). El vacío inicial está versionado
desde el 09/12/2026, y ``.gitattributes`` lo une con ``merge=union`` para
que dos ramas con apuntes no choquen.

**Lo que cuenta cada ejecución** (fallo cerrado): terminada, la suma de sus
conversaciones o documentos; abierta (se cortó o está en marcha) o con uno
sin precio, su reserva entera, salvo que la suma ya pase de ella; cerrada a
mano, lo que diga el cierre o la suma, lo que sea mayor. Un registro que
falta o que no se puede leer (una línea a medias, un importe raro, un apunte
de una ejecución que no empezó) no deja lanzar nada.

**Quién lo usa:** ``measure_agent`` (Bloque 6) y la evaluación de extracción
(Bloque 4), con el mismo criterio (``ledger_refusal`` antes de empezar y
``reserve_run`` antes de la primera llamada): cada bloque con su presupuesto
aprobado y los dos contra el mismo tope duro (``HARD_CAP_USD``), que suma
todo el registro.

El registro no lleva datos de la demo, de los documentos ni de las
conversaciones: solo importes, fechas, quién aprobó y si era el piloto.
"""

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Final, NoReturn
from uuid import UUID, uuid4

FORMAT_VERSION: Final = 1
# El registro, el mismo para todos los bloques y sin opción para cambiarlo.
# Dentro de un contenedor, ``backend/runs`` tiene que estar montado con escritura.
LEDGER_PATH: Final = Path(__file__).resolve().parents[1] / "runs" / "gasto-evaluaciones.jsonl"
# Tope duro de todo el registro, sumando los bloques: el límite de gasto del
# espacio de trabajo de evaluación en la consola de Anthropic (Borja, 04/12/2026).
HARD_CAP_USD: Final = Decimal(70)
# La clave del espacio de trabajo de evaluación: solo por el entorno (S6-01).
EVAL_API_KEY_ENV: Final = "KAPATAZ_EVAL_ANTHROPIC_API_KEY"
# Cómo se recupera el registro si falta (S6-R-01): de git, nunca creándolo vacío.
MISSING_LEDGER_HELP: Final = (
    "recupéralo del historial de git (git restore --source=HEAD -- "
    "backend/runs/gasto-evaluaciones.jsonl; si se borró en un commit, "
    "git log --diff-filter=D -- backend/runs/gasto-evaluaciones.jsonl dice en cuál) "
    "y, en un contenedor, monta backend/runs del repositorio. No lo crees vacío: "
    "lo ya gastado volvería a contar 0"
)
# Seis decimales, redondeando hacia arriba: lo apuntado nunca es menos que lo gastado.
_QUANTUM: Final = Decimal("0.000001")
_AMOUNT: Final = re.compile(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,6})?")
_BLOCK: Final = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
# Lo gastado en una unidad de la ejecución: una conversación o un documento.
_UNITS: Final = frozenset({"conversacion", "documento"})
_KINDS: Final = frozenset({"inicio", "fin", "cierre"}) | _UNITS


class LedgerError(Exception):
    """El registro falta o no se puede leer. El mensaje dice la línea, nunca su contenido."""


class SpendRefusedError(Exception):
    """La ejecución no se lanza: el registro no se puede escribir o leer, o pasaría de un tope."""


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


def amount_text(value: Decimal) -> str:
    """El importe como se apunta: seis decimales, hacia arriba."""
    if value < 0:
        msg = "Un gasto no es negativo."
        raise ValueError(msg)
    return format(value.quantize(_QUANTUM, rounding=ROUND_CEILING), "f")


def missing_ledger_message(path: Path) -> str:
    """Qué hacer si falta el registro: el mismo texto para quien lee y para quien apunta."""
    return f"falta el registro de gasto ({path}): {MISSING_LEDGER_HELP}."


def read_ledger(path: Path) -> LedgerTotals:
    """Lo que cuenta como gastado; ``LedgerError`` si el registro falta o no se puede leer."""
    try:
        raw = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        _fail(missing_ledger_message(path))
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
    """Los apuntes de una ejecución de pago. Si no se puede escribir, ``OSError``: se para.

    Solo añade a un registro que ya existe: si falta, ``FileNotFoundError`` y
    nunca lo crea (S6-R-01), porque uno nuevo dejaría el gasto anterior en 0.
    """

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

    def document(self, cost: Decimal | None) -> None:
        """Lo que han costado las llamadas de un documento; ``None`` si alguna no tiene precio."""
        self._append("documento", gasto_usd=None if cost is None else amount_text(cost))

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
        # Sin O_CREAT: si falta, FileNotFoundError. O_BINARY (solo Windows) para que
        # el CRT no cambie los LF por CRLF.
        flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0)
        descriptor = os.open(self._path, flags)
        with os.fdopen(descriptor, "a", encoding="utf-8", newline="\n") as ledger:
            ledger.write(line)
            ledger.flush()
            os.fsync(ledger.fileno())


def key_refusal(env: Mapping[str, str]) -> str | None:
    """Por qué no vale la clave del entorno para una ejecución de pago; ``None`` si vale.

    Nunca en CI, y solo la clave del espacio de trabajo de evaluación
    (``EVAL_API_KEY_ENV``), distinta de la de la app.
    """
    if env.get("CI") or env.get("GITHUB_ACTIONS"):
        return "Una evaluación de pago nunca corre en CI."
    key = env.get(EVAL_API_KEY_ENV)
    if not key:
        return (
            f"Falta {EVAL_API_KEY_ENV} en el entorno (con -e al lanzar el contenedor): la "
            "clave nunca va como argumento ni en un fichero."
        )
    if key == env.get("ANTHROPIC_API_KEY"):
        return (
            "La clave de la evaluación es la de la app: tiene que ser la del espacio de "
            "trabajo de evaluación."
        )
    return None


def ledger_refusal(
    ledger: Path, *, block: str, block_budget: Decimal, reserve: Decimal
) -> str | None:
    """Por qué no se puede lanzar una ejecución que puede gastar ``reserve``; ``None`` si se puede.

    Lo ya gastado en el bloque más ``reserve`` no puede pasar de su presupuesto
    aprobado, ni lo ya gastado en todo el registro más ``reserve`` del tope
    duro. Una carpeta que no existe (en un contenedor, ``backend/runs`` sin
    montar), un registro que falta (S6-R-01) o uno que no se puede leer no
    dejan lanzar nada.
    """
    if reserve <= 0 or reserve > HARD_CAP_USD:
        return f"El presupuesto va de 0 a {HARD_CAP_USD} USD (tope duro)."
    if (missing := _missing_refusal(ledger)) is not None:
        return missing
    try:
        totals = read_ledger(ledger)
    except LedgerError as error:
        return f"El registro de gasto no se puede leer ({error}): no se lanza nada."
    spent = totals.block(block)
    if spent + reserve > block_budget:
        return (
            f"Lo ya gastado en {block} ({_usd(spent)} USD) más esta ejecución "
            f"({reserve} USD) pasa del presupuesto aprobado ({block_budget} USD)."
        )
    if totals.total + reserve > HARD_CAP_USD:
        return (
            f"Lo ya gastado ({_usd(totals.total)} USD) más esta ejecución ({reserve} USD) "
            f"pasa del tope duro ({HARD_CAP_USD} USD)."
        )
    return None


def reserve_run(
    ledger: Path,
    *,
    block: str,
    block_budget: Decimal,
    reserve: Decimal,
    approved: str,
    pilot: bool,
    at: datetime,
) -> SpendRecorder:
    """Apunta la reserva antes de la primera llamada y comprueba otra vez los topes.

    Entre la comprobación de ``ledger_refusal`` y este apunte puede haber
    empezado otra ejecución: con la reserva ya apuntada, se vuelve a leer, y
    si ahora pasa de algún tope, se cierra sin gasto y ``SpendRefusedError``.
    """
    recorder = SpendRecorder(ledger, uuid4())
    try:
        recorder.start(block=block, reserved=reserve, approved=approved, pilot=pilot, at=at)
    except OSError as error:
        if isinstance(error, FileNotFoundError) and ledger.parent.is_dir():
            msg = f"No se lanza nada: {missing_ledger_message(ledger)}"
        else:
            msg = "No se puede escribir el registro de gasto: no se lanza nada."
        raise SpendRefusedError(msg) from None
    try:
        totals = read_ledger(ledger)
    except LedgerError as error:
        msg = f"El registro de gasto no se puede leer ({error})."
        raise SpendRefusedError(msg) from None
    if totals.block(block) > block_budget or totals.total > HARD_CAP_USD:
        recorder.finish(Decimal(0))
        msg = "Otra ejecución ha reservado antes: esta pasaría de los topes."
        raise SpendRefusedError(msg)
    return recorder


def _missing_refusal(ledger: Path) -> str | None:
    """Sin carpeta (``backend/runs`` sin montar) o sin el fichero (S6-R-01), no se lanza."""
    if not ledger.parent.is_dir():
        return (
            f"No existe la carpeta del registro de gasto ({ledger.parent}): en local, "
            "recupérala de git con el registro; en un contenedor, móntala."
        )
    if not ledger.is_file():
        return f"No se lanza nada: {missing_ledger_message(ledger)}"
    return None


def _usd(value: Decimal) -> str:
    """Como ``estimate_eval_cost.usd``, sin importarlo: este módulo no depende de nada más."""
    return str(value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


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
    if kind in _UNITS:
        if not run.open:
            _fail("gasto apuntado después del final", number)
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
