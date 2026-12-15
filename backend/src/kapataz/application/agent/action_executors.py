"""Registro de ejecutores de las propuestas confirmadas (ADR-018, RN-04).

Cada herramienta de escritura (``proponer_*``) tendrá su ejecutor: lo que
hace la operación cuando el usuario pulsa Confirmar en la interfaz. En el
Bloque 6 el registro está **vacío** (Borja, 08/12/2026): confirmar una
propuesta sin ejecutor es un error tipado (``PendingActionNotExecutableError``)
y la propuesta sigue pendiente. Los primeros ejecutores llegan en los Bloques
7 y 8.

- **Solo escrituras.** El registro rechaza una herramienta de lectura: esas
  se ejecutan en el bucle (``ToolRegistry``), sin confirmación.
- **En la transacción de la confirmación.** El ejecutor recibe la unidad de
  trabajo de la confirmación, con la cuenta de la propuesta fijada: la
  operación, el paso a confirmada y el paso a ejecutada se confirman juntos o
  no se confirma nada. Así una propuesta se ejecuta una sola vez aunque haya
  un doble clic (la fila está bloqueada) y un fallo del ejecutor la deja
  pendiente.
- **Las mismas reglas que el formulario** (ADR-018): el ejecutor aplica el
  mismo dominio que el caso de uso del formulario, con ``action.arguments``,
  que es exactamente el contenido firmado.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Protocol

from kapataz.application.ports.persistence import UnitOfWork
from kapataz.domain.assistant.pending_action import ExecutionResult, PendingAction
from kapataz.domain.assistant.tools import TOOL_CATALOG, ToolKind, ToolName


class PendingActionExecutor(Protocol):
    async def execute(self, uow: UnitOfWork, action: PendingAction) -> ExecutionResult:
        """Hace la operación de ``action``, ya confirmada, dentro de ``uow`` (sin ``commit``).

        Devuelve lo que creó (clase e id), que se guarda en la propuesta
        (migración 0019) para devolverlo en un segundo Confirmar.

        Un error del dominio (por ejemplo, RN-F-10) deshace la confirmación
        entera y llega a la API con su problema.
        """
        ...


class PendingActionExecutors:
    """Los ejecutores de las herramientas de escritura que hay en esta versión."""

    def __init__(self, executors: Mapping[ToolName, PendingActionExecutor] | None = None) -> None:
        executors = executors or {}
        for name in executors:
            if TOOL_CATALOG[name].kind is not ToolKind.WRITE:
                msg = f"La herramienta {name.value} solo lee: no tiene ejecutor de propuestas."
                raise ValueError(msg)
        self._executors = MappingProxyType(dict(executors))

    def __repr__(self) -> str:
        return f"PendingActionExecutors(tools={len(self._executors)})"

    def get(self, tool: ToolName) -> PendingActionExecutor | None:
        return self._executors.get(tool)
