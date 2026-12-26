"""SuspiciousSourcesPort: si un dato de una consulta viene de un documento sospechoso (ADR-019).

Un documento importado con contenido sospechoso (``source_documents.suspicious_content``,
RF-IN-05) que el autónomo aprobó sigue en el histórico: sus conceptos, su
número impreso y el nombre de su cliente llegan al modelo por las herramientas
de consulta sobre la facturación, no solo por la búsqueda (hallazgo S6-06,
relacionado con S4-08). El resultado de esas herramientas se marca como
sospechoso igual que el de ``buscar_trabajos_similares`` (S5-07), para que
la política de ADR-019 no permita escrituras en el resto de la conversación.

- **Documentos:** los del histórico que cita el resultado (``SourceRef.id``,
  que es ``source_documents.id``) y los de las compras (``PurchaseRef``).
- **Clientes:** un cliente que aparece en algún documento sospechoso del
  histórico. Su nombre pudo salir de ese PDF; y si no salió, marcarlo solo
  quita las escrituras, nunca las consultas.
- **Proveedores:** lo mismo, con sus compras (ADR-036).

La cuenta es siempre la de la sesión. La respuesta es un sí o un no: nada de
qué documento ni de su contenido.
"""

from collections.abc import Collection
from typing import Protocol
from uuid import UUID

from kapataz.domain.accounts.model import TenantId


class SuspiciousSourcesPort(Protocol):
    async def any_suspicious(
        self,
        tenant_id: TenantId,
        *,
        documents: Collection[UUID],
        customers: Collection[UUID],
        suppliers: Collection[UUID] = (),
    ) -> bool:
        """Si es sospechoso alguno de ``documents`` o de los de ``customers`` y ``suppliers``."""
        ...
