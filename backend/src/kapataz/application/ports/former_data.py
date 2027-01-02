"""Datos anteriores de la cuenta fijada: clientes, proveedores o el profesional (S10-54).

Genérico en el identificador de su dueño para que las ventas no conozcan las
compras (RN-15). Se van con su dueño. El del profesional es el de su cuenta.
"""

from collections.abc import Collection
from typing import Protocol

from kapataz.domain.former_data import FormerDatum


class FormerDataRepository[OwnerId](Protocol):
    async def remember(self, owner_id: OwnerId, data: Collection[FormerDatum]) -> None:
        """Los guarda. Uno que ya estaba no se repite."""
        ...

    async def of(self, owner_id: OwnerId) -> tuple[FormerDatum, ...]: ...

    async def recent(self, *, limit: int | None) -> tuple[FormerDatum, ...]:
        """Los de toda la cuenta, del más reciente al más antiguo; sin ``limit``, todos."""
        ...

    async def forget(self, data: Collection[FormerDatum]) -> tuple[OwnerId, ...]:
        """Los borra de quien los tenga en la cuenta. Devuelve el dueño de cada fila borrada."""
        ...
