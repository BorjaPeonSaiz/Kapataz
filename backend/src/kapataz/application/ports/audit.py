"""Registro de eventos de negocio (``audit_events``, RF-FA-08, ADR-035).

Declarado en la fase 2.0 del Bloque 7; ``backend-fastapi`` lo pone en la
unidad de trabajo (``uow.audit_events``) con la migración 0019.

- **Misma transacción que el cambio.** El caso de uso añade el evento en la
  unidad de trabajo del cambio que registra: o se guardan los dos o ninguno.
  Un presupuesto enviado sin su evento, o un evento de un envío que no se
  guardó, serían un registro que miente.
- **Solo inserción.** No hay ``save`` ni ``delete``: la tabla rechaza UPDATE y
  DELETE con un trigger, como las facturas emitidas.
- **Cuenta fijada** (ADR-024): como el resto de repositorios de negocio.
"""

from typing import Protocol
from uuid import UUID

from kapataz.domain.audit.model import AuditEvent


class AuditEventRepository(Protocol):
    async def add(self, event: AuditEvent) -> None:
        """Añade un evento de la cuenta fijada a la transacción en curso."""
        ...

    async def list_for_subject(self, subject_id: UUID) -> tuple[AuditEvent, ...]:
        """Los eventos de un presupuesto o de una factura, del más antiguo al más reciente."""
        ...
